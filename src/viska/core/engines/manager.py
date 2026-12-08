"""A Qt-free cache of loaded speech engines, shared by every consumer.

One engine is loaded per key. Consumers (the GUI dictation service today, a
network server later) take an ``EngineLease`` on an engine; the manager keeps
it loaded while leased, serialises inference per engine with a priority queue
(lower ``Priority`` value first), and unloads engines that nobody wants any
more or that have been idle for too long.

Each priority tracks its own *interest* in engines and in-flight loads.
``withdraw(priority)`` drops only that priority's interest, so a GUI settings
change reloads the GUI's model without evicting an engine a remote client
still wants.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any

from viska.core.models.catalog import CatalogModel
from viska.core.models.registry import model_path

log = logging.getLogger("viska.engines")

EngineKey = tuple[str, ...]
EngineFactory = Callable[[], Any]

_POLL_SECONDS = 0.1


class Priority(IntEnum):
    """Who is asking. Lower values are served first."""

    LOCAL = 0
    REMOTE = 1


class EngineCancelled(Exception):
    """The request was cancelled, or the manager was shut down."""


def local_engine_key(
    model: CatalogModel, threads: int, device: str, directory: Path
) -> EngineKey:
    return ("local", model.id, str(threads), device, str(directory.resolve()))


def create_local_engine(
    model: CatalogModel, threads: int, device: str, directory: Path
) -> Any:
    """Construct and load a local engine from one settings snapshot."""
    path = model_path(model, directory)
    engine: Any
    if model.engine == "parakeet":
        from viska.core.engines.nvidia import ParakeetEngine

        engine = ParakeetEngine(model)
    elif model.engine == "canary":
        from viska.core.engines.nvidia import CanaryEngine

        engine = CanaryEngine(model)
    elif model.engine == "nemotron":
        from viska.core.engines.nemotron import NemotronAsrEngine

        engine = NemotronAsrEngine(path, threads=threads)
    elif model.engine == "fasterwhisper":
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        engine = FasterWhisperEngine(path, threads=threads, device=device)
    elif model.engine == "cohere":
        from viska.core.engines.cohere import CohereEngine

        engine = CohereEngine(
            path, model, models_directory=directory, threads=threads, device=device
        )
    else:
        from viska.core.engines.whispercpp import WhisperCppEngine

        engine = WhisperCppEngine(path, threads=threads, device=device)
    engine.load()
    return engine


@dataclass
class LoadHandle:
    """One asynchronous engine load, shared by everyone who wants that key."""

    key: EngineKey
    started_at: float
    wanted_by: set[Priority] = field(default_factory=set)
    done: threading.Event = field(default_factory=threading.Event)
    load_seconds: float = 0.0
    error: Exception | None = None
    discarded: bool = False


@dataclass(frozen=True)
class EngineInfo:
    key: EngineKey
    refs: int
    busy: bool
    idle_seconds: float
    load_seconds: float
    wanted_by: tuple[Priority, ...]


@dataclass
class _Loaded:
    engine: Any
    key: EngineKey
    load_seconds: float
    last_used: float
    wanted_by: set[Priority]
    refs: int = 0
    busy: bool = False
    retired: bool = False
    waiters: list[tuple[int, int]] = field(default_factory=list)


class EngineLease:
    """A reference to a loaded engine. Release it when done (idempotent)."""

    def __init__(
        self,
        manager: EngineManager,
        entry: _Loaded,
        priority: Priority,
        wait_seconds: float,
        load_seconds: float,
    ) -> None:
        self._manager = manager
        self._entry = entry
        self._released = False
        self.priority = priority
        self.wait_seconds = wait_seconds
        self.load_seconds = load_seconds

    @property
    def engine(self) -> Any:
        return self._entry.engine

    @property
    def key(self) -> EngineKey:
        return self._entry.key

    @contextmanager
    def inference(self, cancelled: Callable[[], bool] | None = None) -> Iterator[None]:
        """Hold the engine's inference lock; higher priority waiters go first."""
        self._manager._begin_inference(self._entry, self.priority, cancelled)
        try:
            yield
        finally:
            self._manager._end_inference(self._entry)

    def transcribe(
        self,
        audio: Any,
        language: str | None = None,
        on_segment: Any = None,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> Any:
        with self.inference(cancelled):
            return self._entry.engine.transcribe(audio, language=language, on_segment=on_segment)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self._manager._release(self._entry)

    def __enter__(self) -> EngineLease:
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class EngineManager:
    def __init__(
        self,
        idle_unload_seconds: float = 0,
        *,
        clock: Callable[[], float] = time.monotonic,
        reap_interval: float = 15.0,
    ) -> None:
        self._clock = clock
        self._reap_interval = reap_interval
        self._idle_unload_seconds = float(idle_unload_seconds)
        self._cond = threading.Condition()
        self._loads: dict[EngineKey, LoadHandle] = {}
        self._engines: dict[EngineKey, _Loaded] = {}
        self._retired: list[_Loaded] = []
        self._seq = itertools.count()
        self._closed = False
        self._reaper: threading.Thread | None = None
        self._reaper_stop = threading.Event()

    # -- acquiring -----------------------------------------------------------

    def acquire(
        self,
        model: CatalogModel,
        *,
        threads: int,
        device: str,
        models_dir: Path,
        priority: Priority,
        cancelled: Callable[[], bool] | None = None,
        prewarm: LoadHandle | None = None,
    ) -> EngineLease:
        return self.acquire_engine(
            local_engine_key(model, threads, device, models_dir),
            lambda: create_local_engine(model, threads, device, models_dir),
            priority=priority,
            cancelled=cancelled,
            prewarm=prewarm,
        )

    def prewarm(
        self,
        model: CatalogModel,
        *,
        threads: int,
        device: str,
        models_dir: Path,
        priority: Priority,
    ) -> LoadHandle | None:
        return self.prewarm_engine(
            local_engine_key(model, threads, device, models_dir),
            lambda: create_local_engine(model, threads, device, models_dir),
            priority,
        )

    def acquire_engine(
        self,
        key: EngineKey,
        factory: EngineFactory,
        *,
        priority: Priority,
        cancelled: Callable[[], bool] | None = None,
        prewarm: LoadHandle | None = None,
    ) -> EngineLease:
        """Lease the engine for ``key``, loading it with ``factory`` if needed.

        ``factory`` must return a ready (loaded) engine. Raises the load error
        if the load fails, and ``EngineCancelled`` if ``cancelled()`` turns true
        or the manager shuts down.
        """
        wait_seconds = 0.0
        load_seconds = 0.0
        while True:
            if cancelled is not None and cancelled():
                raise EngineCancelled
            with self._cond:
                if self._closed:
                    raise EngineCancelled
                entry = self._engines.get(key)
                if entry is not None:
                    # Re-check under the lock: the refcount must not rise for a
                    # request that was cancelled while we were deciding.
                    if cancelled is not None and cancelled():
                        raise EngineCancelled
                    entry.wanted_by.add(priority)
                    entry.refs += 1
                    entry.last_used = self._clock()
                    return EngineLease(self, entry, priority, wait_seconds, load_seconds)
                if (
                    prewarm is not None
                    and prewarm.key == key
                    and not prewarm.discarded
                    and self._loads.get(key) is prewarm
                ):
                    load = prewarm
                    load.wanted_by.add(priority)
                elif prewarm is not None and prewarm.key == key and prewarm.error is not None:
                    raise prewarm.error
                else:
                    load = self._start_load_locked(key, factory, priority)
            waited = time.perf_counter()
            while not load.done.wait(timeout=_POLL_SECONDS):
                if cancelled is not None and cancelled():
                    raise EngineCancelled
            wait_seconds += time.perf_counter() - waited
            if cancelled is not None and cancelled():
                raise EngineCancelled
            if load.error is not None:
                raise load.error
            load_seconds = load.load_seconds
            # A finished (or discarded) handle is not reusable: look the engine
            # up again, or start a fresh load if it was withdrawn meanwhile.
            prewarm = None

    def prewarm_engine(
        self, key: EngineKey, factory: EngineFactory, priority: Priority
    ) -> LoadHandle | None:
        """Start loading ``key`` in the background. None if already loaded."""
        with self._cond:
            if self._closed:
                raise EngineCancelled
            entry = self._engines.get(key)
            if entry is not None:
                entry.wanted_by.add(priority)
                return None
            existing = self._loads.get(key)
            if existing is not None:
                existing.wanted_by.add(priority)
                return existing
            return self._start_load_locked(key, factory, priority)

    def _start_load_locked(
        self, key: EngineKey, factory: EngineFactory, priority: Priority
    ) -> LoadHandle:
        existing = self._loads.get(key)
        if existing is not None:
            existing.wanted_by.add(priority)
            return existing
        load = LoadHandle(key=key, started_at=time.perf_counter(), wanted_by={priority})
        self._loads[key] = load
        threading.Thread(target=self._run_load, args=(load, factory), daemon=True).start()
        return load

    def _run_load(self, load: LoadHandle, factory: EngineFactory) -> None:
        engine: Any = None
        try:
            engine = factory()
        except Exception as exc:
            load.error = exc
            log.info("model_prewarm_failed key=%s error=%s", load.key, exc)
        finally:
            load.load_seconds = time.perf_counter() - load.started_at

        unload_now: Any = None
        with self._cond:
            if self._loads.get(load.key) is load:
                del self._loads[load.key]
            if load.error is None:
                if not self._closed and not load.discarded and load.key not in self._engines:
                    self._engines[load.key] = _Loaded(
                        engine=engine,
                        key=load.key,
                        load_seconds=load.load_seconds,
                        last_used=self._clock(),
                        wanted_by=set(load.wanted_by),
                    )
                    self._start_reaper_locked()
                else:
                    unload_now = engine
            load.done.set()
            self._cond.notify_all()
        if unload_now is not None:
            self._unload([unload_now])

    # -- inference lock ------------------------------------------------------

    def _begin_inference(
        self,
        entry: _Loaded,
        priority: Priority,
        cancelled: Callable[[], bool] | None,
    ) -> None:
        ticket = (int(priority), next(self._seq))
        with self._cond:
            entry.waiters.append(ticket)
            try:
                while True:
                    if self._closed or (cancelled is not None and cancelled()):
                        raise EngineCancelled
                    if not entry.busy and min(entry.waiters) == ticket:
                        entry.busy = True
                        return
                    self._cond.wait(timeout=_POLL_SECONDS)
            finally:
                entry.waiters.remove(ticket)
                self._cond.notify_all()

    def _end_inference(self, entry: _Loaded) -> None:
        with self._cond:
            entry.busy = False
            entry.last_used = self._clock()
            self._cond.notify_all()

    def _release(self, entry: _Loaded) -> None:
        unload_now = False
        with self._cond:
            entry.refs -= 1
            entry.last_used = self._clock()
            if entry.retired and entry.refs <= 0:
                entry.retired = False
                if entry in self._retired:
                    self._retired.remove(entry)
                unload_now = True
            self._cond.notify_all()
        if unload_now:
            self._unload([entry.engine])

    # -- interest and eviction -----------------------------------------------

    def withdraw(self, priority: Priority, keep: Collection[EngineKey] = ()) -> None:
        """Drop ``priority``'s interest in every engine and in-flight load.

        Engines and loads that nobody else wants are retired (unloaded now, or
        when the last lease is released). Keys in ``keep`` are left untouched.
        """
        unload_now: list[Any] = []
        with self._cond:
            for key, load in tuple(self._loads.items()):
                if key in keep:
                    continue
                load.wanted_by.discard(priority)
                if not load.wanted_by:
                    load.discarded = True
                    del self._loads[key]
            for key, entry in tuple(self._engines.items()):
                if key in keep:
                    continue
                entry.wanted_by.discard(priority)
                if not entry.wanted_by:
                    unload_now.extend(self._retire_locked(entry))
            self._cond.notify_all()
        self._unload(unload_now)

    def invalidate(self, key_or_predicate: EngineKey | Callable[[EngineKey], bool]) -> None:
        """Hard-evict matching engines and loads regardless of who wants them."""
        if callable(key_or_predicate):
            matches = key_or_predicate
        else:
            target = key_or_predicate

            def matches(key: EngineKey) -> bool:
                return key == target

        unload_now: list[Any] = []
        with self._cond:
            for key, load in tuple(self._loads.items()):
                if matches(key):
                    load.discarded = True
                    del self._loads[key]
            for key, entry in tuple(self._engines.items()):
                if matches(key):
                    unload_now.extend(self._retire_locked(entry))
            self._cond.notify_all()
        self._unload(unload_now)

    def _retire_locked(self, entry: _Loaded) -> list[Any]:
        """Remove ``entry`` from the cache; returns engines to unload now."""
        if self._engines.get(entry.key) is entry:
            del self._engines[entry.key]
        if entry.refs > 0:
            entry.retired = True
            self._retired.append(entry)
            return []
        return [entry.engine]

    # -- idle unload -----------------------------------------------------------

    def set_idle_unload_seconds(self, seconds: float) -> None:
        with self._cond:
            self._idle_unload_seconds = float(seconds)
            if self._engines:
                self._start_reaper_locked()

    def unload_idle(self) -> int:
        """Unload engines idle for the configured time. Returns how many."""
        victims: list[Any] = []
        with self._cond:
            idle = self._idle_unload_seconds
            if idle <= 0:
                return 0
            now = self._clock()
            for key, entry in tuple(self._engines.items()):
                if (
                    entry.refs == 0
                    and not entry.busy
                    and not entry.waiters
                    and now - entry.last_used >= idle
                ):
                    del self._engines[key]
                    victims.append(entry.engine)
        self._unload(victims)
        return len(victims)

    def _start_reaper_locked(self) -> None:
        if self._idle_unload_seconds <= 0 or self._reaper is not None or self._closed:
            return
        self._reaper = threading.Thread(target=self._reap_loop, daemon=True)
        self._reaper.start()

    def _reap_loop(self) -> None:
        while not self._reaper_stop.wait(self._reap_interval):
            try:
                self.unload_idle()
            except Exception:
                log.exception("engine_idle_unload_failed")

    # -- introspection ---------------------------------------------------------

    def loaded(self) -> list[EngineInfo]:
        with self._cond:
            now = self._clock()
            return [
                EngineInfo(
                    key=entry.key,
                    refs=entry.refs,
                    busy=entry.busy,
                    idle_seconds=max(0.0, now - entry.last_used),
                    load_seconds=entry.load_seconds,
                    wanted_by=tuple(sorted(entry.wanted_by)),
                )
                for entry in self._engines.values()
            ]

    def is_loading(self) -> bool:
        with self._cond:
            return bool(self._loads)

    def peek(self, key: EngineKey | None) -> Any:
        """The loaded engine for ``key`` without leasing it, or None."""
        if key is None:
            return None
        with self._cond:
            entry = self._engines.get(key)
            return entry.engine if entry is not None else None

    # -- shutdown ----------------------------------------------------------------

    def shutdown(self) -> None:
        """Unload everything; leased engines are unloaded on their last release."""
        unload_now: list[Any] = []
        with self._cond:
            self._closed = True
            for load in self._loads.values():
                load.discarded = True
            self._loads.clear()
            for entry in tuple(self._engines.values()):
                unload_now.extend(self._retire_locked(entry))
            self._cond.notify_all()
        self._reaper_stop.set()
        self._unload(unload_now)

    @staticmethod
    def _unload(engines: list[Any]) -> None:
        for engine in engines:
            try:
                engine.unload()
            except Exception:
                log.exception("engine_unload_failed engine=%s", getattr(engine, "id", "unknown"))
