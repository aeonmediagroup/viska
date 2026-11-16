"""Host mode B5: detecting the host service of this machine, and routing local
dictation through it instead of loading a second model copy."""

from __future__ import annotations

import hashlib
import hmac
import threading

import httpx
import pytest

np = pytest.importorskip("numpy")

from test_dictation import FAKE_MODEL, FakeEngine  # noqa: E402
from test_remote_engine import (  # noqa: E402,F401
    URL,
    dictate,
    fake_keyring,
    host,
    remote_service,
)

import viska.host.local_service as ls  # noqa: E402
from viska import __version__  # noqa: E402
from viska.host.local_service import LocalHostDetector  # noqa: E402


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def detector(healthy=True, token="tok", in_app=False, clock=None):
    calls: list[tuple[int, str | None]] = []
    probes: list[int] = []
    state = {"healthy": healthy, "in_app": in_app, "token": token}

    def check(port: int, get_token) -> bool:
        probes.append(port)
        if not state["healthy"]:
            return False  # nothing answers: the token is never fetched
        tok = get_token()
        calls.append((port, tok))
        return bool(tok)

    det = LocalHostDetector(
        lambda: 8765, lambda: state["token"], lambda: bool(state["in_app"]), check,
        clock or Clock(),
    )
    det.probes = probes  # type: ignore[attr-defined]
    return det, calls, state


class TestDetector:
    def test_healthy_service_gives_a_loopback_target(self) -> None:
        det, calls, _ = detector()
        assert det.target() == ("http://127.0.0.1:8765", "tok")
        assert calls == [(8765, "tok")]

    def test_unhealthy_service_gives_none(self) -> None:
        det, _, _ = detector(healthy=False)
        assert det.target() is None

    def test_detection_is_cached_for_thirty_seconds(self) -> None:
        clock = Clock()
        det, calls, state = detector(clock=clock)
        assert det.target() is not None and det.target() is not None
        assert len(det.probes) == 1
        state["healthy"] = False
        clock.now += 29
        assert det.target() is not None and len(det.probes) == 1  # still the cached answer
        clock.now += 2
        assert det.target() is None and len(det.probes) == 2  # expired, probed again

    def test_the_in_app_server_is_not_a_service(self) -> None:
        det, _, _ = detector(in_app=True)
        assert det.target() is None and det.probes == []
        assert det.cached() is False

    def test_no_token_means_no_target(self) -> None:
        det, _, _ = detector(token=None)
        assert det.target() is None

    def test_the_keyring_is_not_asked_while_no_host_answers(self) -> None:
        asked: list[int] = []
        det = LocalHostDetector(
            lambda: 8765, lambda: asked.append(1) or "tok",
            check=lambda port, get_token: False,
        )
        assert det.target() is None and asked == []

    def test_a_failed_request_marks_it_down_until_the_next_probe(self) -> None:
        clock = Clock()
        det, calls, _ = detector(clock=clock)
        assert det.target() is not None
        det.mark_failed()
        assert det.target() is None and len(det.probes) == 1
        clock.now += 31
        assert det.target() is not None and len(det.probes) == 2

    def test_cached_is_non_blocking_and_refreshes_in_the_background(self) -> None:
        gate = threading.Event()
        det = LocalHostDetector(
            lambda: 8765, lambda: "tok", check=lambda port, get_token: gate.wait(2) or True
        )
        assert det.cached() is None  # first look: unknown, and a probe starts
        gate.set()
        for _ in range(200):
            if det.cached() is True:
                break
            threading.Event().wait(0.01)
        assert det.cached() is True


class TestProbes:
    def reply(self, monkeypatch, health=None, models_status=200, status=200,
              proof_status=200, bad_proof=False):
        seen: list[tuple[str, dict]] = []

        def fake_get(url, timeout, headers=None, params=None):
            seen.append((url, headers or {}))
            if url.endswith("/health"):
                return httpx.Response(status, json=health)
            if url.endswith("/v1/local/proof"):
                nonce = params["nonce"]
                proof = hmac.new(b"tok", nonce.encode(), hashlib.sha256).hexdigest()
                return httpx.Response(proof_status, json={"proof": "bad" if bad_proof else proof})
            return httpx.Response(models_status, json={})

        monkeypatch.setattr(ls.httpx, "get", fake_get)
        return seen

    def ok_health(self, **extra):
        return {"status": "ok", "ready": True, "version": __version__, **extra}

    def test_a_host_of_this_version_answers(self, monkeypatch) -> None:
        self.reply(monkeypatch, self.ok_health())
        assert ls.probe_host_service(8765)["status"] == "ok"

    def test_other_version_or_garbage_is_not_ours(self, monkeypatch) -> None:
        self.reply(monkeypatch, self.ok_health(version="0.0.1"))
        assert ls.probe_host_service(8765) is None
        self.reply(monkeypatch, {"hello": "world"})
        assert ls.probe_host_service(8765) is None
        self.reply(monkeypatch, self.ok_health(), status=500)
        assert ls.probe_host_service(8765) is None

    def test_nothing_listening(self, monkeypatch) -> None:
        def refuse(url, timeout, headers=None):
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(ls.httpx, "get", refuse)
        assert ls.probe_host_service(8765) is None

    def test_check_needs_ready_and_an_accepted_token(self, monkeypatch) -> None:
        seen = self.reply(monkeypatch, self.ok_health())
        assert ls.check_local_host(8765, lambda: "tok") is True
        assert seen[-1][1] == {"Authorization": "Bearer tok"}
        seen = self.reply(monkeypatch, self.ok_health(), bad_proof=True)
        assert ls.check_local_host(8765, lambda: "tok") is False
        assert not any(headers for _, headers in seen)
        seen = self.reply(monkeypatch, self.ok_health(), proof_status=404)
        assert ls.check_local_host(8765, lambda: "tok") is False
        assert not any(headers for _, headers in seen)
        self.reply(monkeypatch, self.ok_health(), models_status=401)
        assert ls.check_local_host(8765, lambda: "tok") is False
        self.reply(monkeypatch, self.ok_health(ready=False))
        assert ls.check_local_host(8765, lambda: "tok") is False
        self.reply(monkeypatch, self.ok_health())
        assert ls.check_local_host(8765, lambda: None) is False


# -- DictationService: an automatic, internal routing decision ----------------------------------


class FakeDetector:
    def __init__(self, target=(URL, "secret"), cached=True) -> None:
        self._target = target
        self._cached = cached
        self.target_calls = 0
        self.failed = 0

    def target(self):
        self.target_calls += 1
        return self._target

    def cached(self):
        return self._cached

    def mark_failed(self) -> None:
        self.failed += 1


@pytest.fixture
def routed(remote_service):  # noqa: F811
    svc, controller, settings, tracker = remote_service
    settings.engine = "local"
    svc.local_host = FakeDetector()
    return svc, settings, tracker


class TestRouting:
    def test_healthy_local_host_serves_local_dictation(self, routed, host, qtbot) -> None:  # noqa: F811
        svc, settings, tracker = routed
        notices: list[str] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append(message))
        assert dictate(svc, qtbot) == "hej från värden"
        assert FakeEngine.instances == []  # no second model copy in this process
        assert notices == [] and tracker.calls == []
        assert host.requests[-1].headers["authorization"] == "Bearer secret"
        assert not svc.isRemoteHost  # the engine setting itself is untouched

    def test_no_healthy_host_means_the_local_model(self, routed, qtbot) -> None:
        svc, _, _ = routed
        svc.local_host = FakeDetector(target=None, cached=False)
        assert dictate(svc, qtbot) == "Hej världen"
        assert len(FakeEngine.instances) == 1

    def test_no_detector_means_the_local_model(self, routed, qtbot) -> None:
        svc, _, _ = routed
        svc.local_host = None
        assert dictate(svc, qtbot) == "Hej världen"

    def test_opt_out_setting_is_respected(self, routed, qtbot) -> None:
        svc, settings, _ = routed
        settings.useLocalHostService = False
        assert dictate(svc, qtbot) == "Hej världen"
        assert svc.local_host.target_calls == 0

    def test_the_host_failing_falls_back_quietly_and_marks_it_down(
        self, routed, host, qtbot  # noqa: F811
    ) -> None:
        svc, _, _ = routed
        notices: list[str] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append(message))
        host.transcribe_status = 503
        assert dictate(svc, qtbot) == "Hej världen"
        assert notices == []  # an automatic route never nags
        assert svc.local_host.failed == 1
        assert not svc._remote_host_backed_off()  # the user's own remote host is unaffected

    def test_an_unreachable_host_falls_back_quietly(self, routed, host, qtbot) -> None:  # noqa: F811
        svc, _, _ = routed
        host.down = True
        assert dictate(svc, qtbot) == "Hej världen"
        # The transcribe-while-speaking stream and the upload may both find it down.
        assert svc.local_host.failed >= 1

    def test_only_whisper_models_are_routed(self, routed) -> None:
        svc, _, _ = routed
        assert svc._loopback_allowed(FAKE_MODEL)
        parakeet = type(FAKE_MODEL)(**{**FAKE_MODEL.__dict__, "engine": "parakeet"})
        assert not svc._loopback_allowed(parakeet)
        assert not svc._loopback_allowed(None)

    def test_the_prewarm_is_skipped_while_a_host_is_healthy(self, routed, qtbot) -> None:
        svc, _, _ = routed
        svc.startListening()
        assert svc._recording_prewarm is None and FakeEngine.instances == []
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()

    def test_the_prewarm_still_happens_without_a_host(self, routed, qtbot) -> None:
        svc, _, _ = routed
        svc.local_host = FakeDetector(target=None, cached=False)
        svc.startListening()
        assert svc._recording_prewarm is not None


def _serve_health(monkeypatch, payload=None, exc=None):
    def fake_get(url, timeout):
        if exc is not None:
            raise exc
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(ls.httpx, "get", fake_get)


def test_port_owner_recognises_the_old_standalone_server(monkeypatch):
    _serve_health(monkeypatch, {"status": "ok", "model": "kb-whisper-large", "version": "0.1.0"})
    assert ls.probe_port_owner(8765) == "legacy_remote"


def test_port_owner_is_other_for_our_host_and_unknown_programs(monkeypatch):
    _serve_health(monkeypatch, {"status": "ok", "app": "viska", "model": "m", "version": "0.7.0"})
    assert ls.probe_port_owner(8765) == "other"
    _serve_health(monkeypatch, {"hello": "world"})
    assert ls.probe_port_owner(8765) == "other"
    _serve_health(monkeypatch, ["model"])
    assert ls.probe_port_owner(8765) == "other"
    _serve_health(monkeypatch, exc=httpx.ConnectError("refused"))
    assert ls.probe_port_owner(8765) == "other"


class TestLoopbackStreaming:
    def test_transcribe_while_speaking_goes_through_the_host_service(
        self, routed, qtbot, monkeypatch
    ) -> None:
        svc, settings, _ = routed
        settings.progressiveTranscription = True
        calls: list[tuple] = []

        def start(epoch=None, loopback=False):
            calls.append((epoch, loopback))
            svc._remote_ready.set()  # no stream: stop falls back to the POST path

        monkeypatch.setattr(svc, "_start_remote_stream", start)
        svc.startListening()
        assert svc._progressive_job is None  # the host does the work, not a local copy
        with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
            svc.stopListening()
        assert calls and calls[0][1] is True
        assert blocker.args == ["hej från värden"]

    def test_without_progressive_there_is_no_stream(self, routed, qtbot, monkeypatch) -> None:
        svc, settings, _ = routed
        settings.progressiveTranscription = False
        calls: list[tuple] = []
        monkeypatch.setattr(svc, "_start_remote_stream", lambda *a: calls.append(a))
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert calls == []

    def test_a_failed_loopback_stream_marks_the_host_down_and_still_delivers(
        self, routed, qtbot, monkeypatch
    ) -> None:
        svc, settings, _ = routed
        settings.progressiveTranscription = True

        class BrokenStream:
            def feed(self, frame):
                pass

            def poll(self):
                pass

            def finish(self, language):
                raise RuntimeError("stream broke")

            def cancel(self):
                pass

        def start(epoch=None, loopback=False):
            with svc._remote_lock:
                svc._remote_stream = BrokenStream()
            svc._remote_ready.set()

        monkeypatch.setattr(svc, "_start_remote_stream", start)
        svc.startListening()
        with qtbot.waitSignal(svc.finalText, timeout=5000):
            svc.stopListening()
        assert svc.local_host.failed == 1
        assert not svc._remote_host_backed_off()  # the Remote GPU backoff is not touched
