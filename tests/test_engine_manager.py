"""EngineManager: multi-model cache, leases, priority inference, idle unload."""

import threading
import time

import pytest

from viska.core.engines.manager import (
    EngineCancelled,
    EngineManager,
    Priority,
)


class FakeEngine:
    def __init__(self, name: str = "e") -> None:
        self.name = name
        self.loaded = True
        self.unload_calls = 0

    def unload(self) -> None:
        self.unload_calls += 1
        self.loaded = False

    def transcribe(self, audio, language=None, on_segment=None):
        return f"{self.name}:{audio}"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def key(name: str) -> tuple[str, ...]:
    return ("test", name)


def factory(name: str, made: list[FakeEngine] | None = None):
    def make() -> FakeEngine:
        engine = FakeEngine(name)
        if made is not None:
            made.append(engine)
        return engine

    return make


@pytest.fixture
def manager():
    mgr = EngineManager()
    yield mgr
    mgr.shutdown()


def test_two_models_are_loaded_at_once(manager) -> None:
    a = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    b = manager.acquire_engine(key("b"), factory("b"), priority=Priority.REMOTE)
    assert a.engine is not b.engine
    assert {info.key for info in manager.loaded()} == {key("a"), key("b")}
    assert a.engine.loaded and b.engine.loaded
    a.release()
    b.release()


def test_refcount_blocks_unload_until_release(manager) -> None:
    lease = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    engine = lease.engine
    manager.withdraw(Priority.LOCAL)
    assert manager.peek(key("a")) is None
    assert engine.loaded  # still leased
    lease.release()
    lease.release()  # idempotent
    assert not engine.loaded
    assert engine.unload_calls == 1


def test_withdraw_keeps_engine_that_remote_wants(manager) -> None:
    manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL).release()
    manager.acquire_engine(key("a"), factory("a"), priority=Priority.REMOTE).release()
    manager.acquire_engine(key("b"), factory("b"), priority=Priority.LOCAL).release()
    engine_a = manager.peek(key("a"))
    engine_b = manager.peek(key("b"))

    manager.withdraw(Priority.LOCAL)

    assert manager.peek(key("a")) is engine_a and engine_a.loaded
    assert manager.peek(key("b")) is None and not engine_b.loaded
    assert [info.wanted_by for info in manager.loaded()] == [(Priority.REMOTE,)]


def test_withdraw_keep_spares_the_named_key(manager) -> None:
    manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL).release()
    manager.acquire_engine(key("b"), factory("b"), priority=Priority.LOCAL).release()
    manager.withdraw(Priority.LOCAL, keep={key("b")})
    assert manager.peek(key("a")) is None
    assert manager.peek(key("b")) is not None


def test_idle_unload_uses_the_clock() -> None:
    clock = FakeClock()
    mgr = EngineManager(idle_unload_seconds=60, clock=clock, reap_interval=3600)
    try:
        lease = mgr.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
        engine = lease.engine
        clock.now += 120
        assert mgr.unload_idle() == 0  # leased
        lease.release()
        clock.now += 59
        assert mgr.unload_idle() == 0
        clock.now += 1
        assert mgr.unload_idle() == 1
        assert not engine.loaded
        assert mgr.loaded() == []
    finally:
        mgr.shutdown()


def test_idle_unload_zero_disables_it() -> None:
    clock = FakeClock()
    mgr = EngineManager(idle_unload_seconds=0, clock=clock, reap_interval=3600)
    try:
        mgr.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL).release()
        clock.now += 10**6
        assert mgr.unload_idle() == 0
        assert len(mgr.loaded()) == 1
        mgr.set_idle_unload_seconds(10)
        assert mgr.unload_idle() == 1
    finally:
        mgr.shutdown()


def test_local_beats_remote_in_the_inference_queue(manager) -> None:
    holder = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    remote = manager.acquire_engine(key("a"), factory("a"), priority=Priority.REMOTE)
    local = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    order: list[str] = []

    def run(name: str, lease) -> None:
        with lease.inference():
            order.append(name)

    with holder.inference():
        # The remote waiter queues first; the local one arrives later.
        threads = [
            threading.Thread(target=run, args=("remote", remote)),
            threading.Thread(target=run, args=("local", local)),
        ]
        threads[0].start()
        time.sleep(0.2)
        threads[1].start()
        time.sleep(0.2)
    for thread in threads:
        thread.join(timeout=5)
    assert order == ["local", "remote"]
    holder.release()
    remote.release()
    local.release()


def test_inference_wait_is_cancellable(manager) -> None:
    holder = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    other = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    cancel = threading.Event()
    errors: list[Exception] = []

    def run() -> None:
        try:
            with other.inference(cancelled=cancel.is_set):
                pass
        except EngineCancelled as exc:
            errors.append(exc)

    with holder.inference():
        thread = threading.Thread(target=run)
        thread.start()
        cancel.set()
        thread.join(timeout=5)
    assert len(errors) == 1
    holder.release()
    other.release()


def test_concurrent_acquire_of_same_key_loads_once(manager) -> None:
    made: list[FakeEngine] = []
    gate = threading.Event()

    def slow() -> FakeEngine:
        gate.wait(timeout=5)
        return factory("a", made)()

    leases = []

    def run() -> None:
        leases.append(manager.acquire_engine(key("a"), slow, priority=Priority.LOCAL))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    time.sleep(0.2)
    assert manager.is_loading()
    gate.set()
    for thread in threads:
        thread.join(timeout=5)
    assert len(made) == 1
    assert len(leases) == 4
    assert manager.loaded()[0].refs == 4
    for lease in leases:
        lease.release()


def test_load_failure_propagates_and_a_retry_works(manager) -> None:
    calls = {"n": 0}

    def flaky() -> FakeEngine:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return FakeEngine("a")

    with pytest.raises(RuntimeError, match="boom"):
        manager.acquire_engine(key("a"), flaky, priority=Priority.LOCAL)
    assert not manager.is_loading()
    lease = manager.acquire_engine(key("a"), flaky, priority=Priority.LOCAL)
    assert lease.engine.loaded
    lease.release()


def test_prewarm_returns_handle_then_none_when_loaded(manager) -> None:
    gate = threading.Event()

    def slow() -> FakeEngine:
        gate.wait(timeout=5)
        return FakeEngine("a")

    handle = manager.prewarm_engine(key("a"), slow, Priority.LOCAL)
    assert handle is not None
    assert manager.prewarm_engine(key("a"), slow, Priority.LOCAL) is handle
    gate.set()
    lease = manager.acquire_engine(key("a"), slow, priority=Priority.LOCAL, prewarm=handle)
    assert lease.load_seconds > 0 or handle.done.is_set()
    assert manager.prewarm_engine(key("a"), slow, Priority.LOCAL) is None
    lease.release()


def test_withdraw_discards_a_load_nobody_else_wants(manager) -> None:
    gate = threading.Event()
    made: list[FakeEngine] = []

    def slow() -> FakeEngine:
        gate.wait(timeout=5)
        return factory("a", made)()

    handle = manager.prewarm_engine(key("a"), slow, Priority.LOCAL)
    manager.withdraw(Priority.LOCAL)
    assert handle.discarded
    gate.set()
    assert handle.done.wait(timeout=5)
    assert manager.loaded() == []
    assert not made[0].loaded


def test_shutdown_unloads_everything_and_refuses_new_work(manager) -> None:
    a = manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL)
    b = manager.acquire_engine(key("b"), factory("b"), priority=Priority.LOCAL)
    b.release()
    engine_b = b.engine
    manager.shutdown()
    assert not engine_b.loaded
    assert a.engine.loaded  # leased: unloaded on release
    a.release()
    assert not a.engine.loaded
    with pytest.raises(EngineCancelled):
        manager.acquire_engine(key("c"), factory("c"), priority=Priority.LOCAL)


def test_lease_transcribe_and_context_manager(manager) -> None:
    with manager.acquire_engine(key("a"), factory("a"), priority=Priority.LOCAL) as lease:
        assert lease.transcribe("x") == "a:x"
        assert lease.priority is Priority.LOCAL
        assert lease.key == key("a")
    assert manager.loaded()[0].refs == 0
