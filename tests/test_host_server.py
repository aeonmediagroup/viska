"""Host server: docs/HOST_PROTOCOL.md v1 over Starlette, with a fake backend.

Ported from the Viska Voice reference server tests (voice/server/tests).
"""

from __future__ import annotations

import io
import json
import logging
import shutil
import socket
import warnings
import wave
from dataclasses import replace
from typing import Any

import httpx
import numpy as np
import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")
# Starlette's TestClient prefers httpx2 and warns when it falls back to httpx.
warnings.filterwarnings("ignore", message=".*httpx2.*")

from starlette.testclient import TestClient, WebSocketDenialResponse  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from viska.host.backend import HostUnavailable, ModelNotInstalled  # noqa: E402
from viska.host.proofread import (  # noqa: E402
    ProofreadFailed,
    ProofreadTimeout,
    ProviderProofreader,
)
from viska.host.server import (  # noqa: E402
    HostServer,
    HostSettings,
    HostStats,
    RedactToken,
    create_app,
)

TOKEN = "test-token-0123456789abcdef"


class FakeBackend:
    def __init__(self, text: str = "hej världen eh det här är ett test") -> None:
        self.text = text
        self.ready_flag = True
        self.installed = {"kb-whisper-large-ct2", "whisper-large-v3-turbo-ct2"}
        self.by_lang = {"sv": "kb-whisper-large-ct2", "en": "whisper-large-v3-turbo-ct2",
                        "auto": "kb-whisper-large-ct2"}
        self.calls: list[tuple[int, str | None, str]] = []
        self.prewarmed: list[str] = []
        self.unavailable = False

    async def ready(self) -> bool:
        return self.ready_flag

    async def health_info(self) -> dict[str, Any]:
        return {"model": "kb-whisper-large-ct2", "device": "cpu", "compute_type": "ct2-fp16",
                "ready": self.ready_flag}

    async def models_info(self) -> dict[str, Any]:
        return {
            "models": [{"id": m, "loaded": m == "kb-whisper-large-ct2"} for m in
                       sorted(self.installed)],
            "loaded": ["kb-whisper-large-ct2"],
            "host_models": {},
            "effective": dict(self.by_lang),
        }

    async def resolve(self, language: str | None, model: str | None) -> str:
        if model:
            if model not in self.installed:
                raise ModelNotInstalled(model, language)
            return model
        chosen = self.by_lang.get(language or "auto") or self.by_lang["auto"]
        if chosen not in self.installed:
            raise ModelNotInstalled(chosen, language)
        return chosen

    async def prewarm(self, model_id: str) -> None:
        self.prewarmed.append(model_id)

    async def transcribe(self, audio: np.ndarray, language: str | None, model_id: str) -> str:
        assert audio.dtype == np.float32
        if self.unavailable:
            raise HostUnavailable("host is shutting down")
        self.calls.append((len(audio), language, model_id))
        return self.text


class FakeProofreader:
    def __init__(self, available: bool = True, mode: str = "ok") -> None:
        self.available = available
        self.mode = mode  # ok | timeout | fail
        self.calls: list[tuple[str, str, float]] = []

    async def proofread(self, text: str, language: str, timeout: float) -> str:
        self.calls.append((text, language, timeout))
        if self.mode == "timeout":
            raise ProofreadTimeout
        if self.mode == "fail":
            raise ProofreadFailed("boom")
        return "Hej världen, det här är ett test."


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def proof() -> FakeProofreader:
    return FakeProofreader()


@pytest.fixture
def cfg() -> HostSettings:
    return HostSettings(idle_timeout=2.0)


@pytest.fixture
def token() -> list[str | None]:
    return [TOKEN]


def make_app(backend, cfg, token, proof, stats=None):
    return create_app(backend, lambda: cfg, lambda: token[0], proof, stats)


@pytest.fixture
def client(backend, cfg, token, proof):
    with TestClient(make_app(backend, cfg, token, proof)) as c:
        yield c


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


def pcm(seconds: float, freq: float = 440.0) -> bytes:
    n = int(16000 * seconds)
    t = np.arange(n) / 16000
    return (np.sin(2 * np.pi * freq * t) * 8000).astype("<i2").tobytes()


def start(ws, lang="sv", proofread="off", **extra):
    ws.send_text(json.dumps({"type": "start", "lang": lang, "proofread": proofread,
                             "sample_rate": 16000, **extra}))


def recv_result(ws):
    msg = json.loads(ws.receive_text())
    if msg["type"] == "ready":
        msg = json.loads(ws.receive_text())
    return msg


def dictate(client, auth, audio, proofread="off", lang="sv", **extra):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, lang, proofread, **extra)
        for i in range(0, len(audio), 3200):  # frames sent before ready is read
            ws.send_bytes(audio[i:i + 3200])
        ws.send_text('{"type":"end"}')
        return recv_result(ws)


# -- health -----------------------------------------------------------------
def test_health_no_token_needed(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"status", "app", "model", "device", "compute_type", "ready",
                         "proofread", "version", "features", "max_audio_seconds",
                         "max_prompt_chars"}
    assert body["app"] == "viska"
    assert body["max_audio_seconds"] == 600
    assert body["max_prompt_chars"] == 16_000
    assert body["status"] == "ok" and body["ready"] is True and body["proofread"] is True
    assert body["model"] == "kb-whisper-large-ct2"


def test_health_not_ready_and_no_proofread(backend, cfg, token):
    backend.ready_flag = False
    app = make_app(backend, cfg, token, FakeProofreader(available=False))
    with TestClient(app) as c:
        body = c.get("/health").json()
    assert body["ready"] is False and body["proofread"] is False


def test_health_proofread_false_when_host_disallows(backend, cfg, token, proof):
    with TestClient(make_app(backend, replace(cfg, allow_proofread=False), token, proof)) as c:
        assert c.get("/health").json()["proofread"] is False


# -- auth -------------------------------------------------------------------
def test_post_requires_token(client):
    files = {"file": ("a.wav", b"x", "audio/wav")}
    assert client.post("/v1/audio/transcriptions", files=files).status_code == 401
    r = client.post("/v1/audio/transcriptions", files=files,
                    headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_models_requires_token(client, auth):
    assert client.get("/v1/models").status_code == 401
    assert client.get("/v1/models", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get(f"/v1/models?token={TOKEN}").status_code == 401  # WS-only fallback
    assert client.get("/v1/models", headers=auth).status_code == 200


def test_no_token_configured_denies_everything(backend, cfg, proof, auth):
    with TestClient(make_app(backend, cfg, [None], proof)) as c:
        assert c.get("/v1/models", headers=auth).status_code == 401
        with pytest.raises(WebSocketDenialResponse), c.websocket_connect(
            "/v1/dictate", headers=auth
        ):
            pass


def test_rotated_token_applies_immediately(backend, cfg, token, proof, auth):
    with TestClient(make_app(backend, cfg, token, proof)) as c:
        assert c.get("/v1/models", headers=auth).status_code == 200
        token[0] = "rotated-token-0123456789abcdef"
        assert c.get("/v1/models", headers=auth).status_code == 401


@pytest.mark.parametrize("headers,url", [
    ({}, "/v1/dictate"),
    ({"Authorization": "Bearer wrong"}, "/v1/dictate"),
    ({}, "/v1/dictate?token=wrong"),
])
def test_ws_rejects_bad_token(client, headers, url):
    with pytest.raises(WebSocketDenialResponse) as exc, client.websocket_connect(
        url, headers=headers
    ):
        pass
    assert exc.value.status_code == 401  # upgrade refused with HTTP 401


def test_ws_query_token_fallback(client):
    with client.websocket_connect(f"/v1/dictate?token={TOKEN}") as ws:
        start(ws)
        ws.send_bytes(pcm(1.0))
        ws.send_text('{"type":"end"}')
        assert recv_result(ws)["type"] == "result"


# -- websocket --------------------------------------------------------------
def test_ws_happy_path(client, auth, backend):
    audio = pcm(2.0)
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        for i in range(0, len(audio), 3200):
            ws.send_bytes(audio[i:i + 3200])
        ws.send_text('{"type":"end"}')
        assert json.loads(ws.receive_text()) == {"type": "ready", "progressive": False,
                                                "max_audio_seconds": 600}
        r = json.loads(ws.receive_text())
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 1000
    assert r["type"] == "result"
    assert r["raw"] == r["text"] == backend.text
    assert r["proofread_applied"] is False and r["warning"] is None
    assert r["audio_ms"] == 2000
    assert set(r["timings"]) == {"asr_ms", "proof_ms", "total_ms"}
    assert backend.calls == [(32000, "sv", "kb-whisper-large-ct2")]
    assert backend.prewarmed == ["kb-whisper-large-ct2"]  # loaded while the user speaks


def test_ws_frames_before_start(client, auth):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        ws.send_bytes(pcm(1.0))
        start(ws)
        ws.send_bytes(pcm(1.0))
        ws.send_text('{"type":"end"}')
        assert recv_result(ws)["audio_ms"] == 2000


def test_ws_proofread_intuitive(client, auth, proof):
    r = dictate(client, auth, pcm(1.0), proofread="intuitive")
    assert r["proofread_applied"] is True and r["warning"] is None
    assert r["text"] == "Hej världen, det här är ett test."
    assert r["raw"] != r["text"]
    assert proof.calls[0][1] == "sv"
    assert proof.calls[0][2] == 8.0 + len(proof.calls[0][0]) / 60.0


def test_ws_proofread_timeout(client, auth, proof):
    proof.mode = "timeout"
    r = dictate(client, auth, pcm(1.0), proofread="intuitive")
    assert r["proofread_applied"] is False
    assert r["warning"] == "proofread_timeout" and r["text"] == r["raw"] != ""


def test_ws_proofread_failed(client, auth, proof):
    proof.mode = "fail"
    r = dictate(client, auth, pcm(1.0), proofread="intuitive")
    assert r["warning"] == "proofread_failed" and r["text"] == r["raw"]


def test_ws_proofread_unavailable(backend, cfg, token, auth):
    with TestClient(make_app(backend, cfg, token, FakeProofreader(available=False))) as c:
        r = dictate(c, auth, pcm(1.0), proofread="intuitive")
    assert r["warning"] == "proofread_unavailable" and r["text"] == r["raw"]


def test_ws_proofread_disallowed_by_host(backend, cfg, token, proof, auth):
    with TestClient(make_app(backend, replace(cfg, allow_proofread=False), token, proof)) as c:
        r = dictate(c, auth, pcm(1.0), proofread="intuitive")
    assert r["warning"] == "proofread_unavailable" and r["text"] == r["raw"]
    assert proof.calls == []


def test_ws_cancel(client, auth, backend):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        ws.send_bytes(pcm(1.0))
        ws.send_text('{"type":"cancel"}')
        with pytest.raises(WebSocketDisconnect) as exc:
            while True:
                ws.receive_text()  # only the informational "ready" may arrive
        assert exc.value.code == 1000
    assert backend.calls == []


@pytest.mark.parametrize("seconds", [0.0, 0.1, 0.29])
def test_ws_short_audio_is_empty_result(client, auth, backend, seconds):
    r = dictate(client, auth, pcm(seconds))
    assert r["type"] == "result" and r["raw"] == "" and r["text"] == ""
    assert backend.calls == []


def test_ws_short_audio_skips_proofread(client, auth, proof):
    r = dictate(client, auth, pcm(0.1), proofread="intuitive")
    assert r["text"] == "" and proof.calls == []


def test_ws_odd_byte_count(client, auth, backend):
    audio = pcm(1.0) + b"\x01"
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        ws.send_bytes(audio[:1001])  # splits a sample across frames
        ws.send_bytes(audio[1001:])
        ws.send_text('{"type":"end"}')
        r = recv_result(ws)
    assert r["type"] == "result" and r["audio_ms"] == 1000
    assert backend.calls == [(16000, "sv", "kb-whisper-large-ct2")]


def test_ws_host_unavailable_is_not_ready(client, auth, backend):
    backend.unavailable = True
    r = dictate(client, auth, pcm(1.0))
    assert r["type"] == "error" and r["code"] == "not_ready"


def test_ws_bad_start(client, auth):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, proofread="bogus")
        assert json.loads(ws.receive_text())["code"] == "bad_request"


@pytest.mark.parametrize("bad_model", [5, "../etc/passwd", "a b", ""])
def test_ws_bad_model_value(client, auth, bad_model):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, model=bad_model)
        assert json.loads(ws.receive_text())["code"] == "bad_request"


def test_ws_end_before_start(client, auth):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        ws.send_text('{"type":"end"}')
        assert json.loads(ws.receive_text())["code"] == "bad_request"


def test_ws_too_long(backend, cfg, proof, token, auth):
    app = make_app(backend, replace(cfg, max_audio_seconds=1.0), token, proof)
    with TestClient(app) as c, c.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        ws.send_bytes(pcm(2.0))
        msgs = []
        with pytest.raises(WebSocketDisconnect):
            while True:
                msgs.append(json.loads(ws.receive_text()))
    assert msgs[-1]["code"] == "too_long"
    assert msgs[-1]["max_audio_seconds"] == 1


def test_ws_idle_timeout(backend, cfg, proof, token, auth):
    app = make_app(backend, replace(cfg, idle_timeout=0.3), token, proof)
    with TestClient(app) as c, c.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        assert json.loads(ws.receive_text())["type"] == "ready"
        assert json.loads(ws.receive_text())["type"] == "error"


# -- POST -------------------------------------------------------------------
def wav_bytes(seconds=1.0, rate=44100):
    n = int(rate * seconds)
    data = (np.sin(2 * np.pi * 300 * np.arange(n) / rate) * 8000).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return buf.getvalue()


needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg")


@needs_ffmpeg
def test_post_transcription(client, auth, backend):
    r = client.post("/v1/audio/transcriptions", headers=auth,
                    files={"file": ("a.wav", wav_bytes(1.0), "audio/wav")},
                    data={"model": "whisper-1", "language": "sv"})
    assert r.status_code == 200
    assert r.json() == {"text": backend.text}
    assert backend.calls == [(16000, "sv", "kb-whisper-large-ct2")]  # resampled 44.1k -> 16k


@needs_ffmpeg
def test_post_proofread_and_text_format(client, auth, backend):
    files = {"file": ("a.wav", wav_bytes(1.0), "audio/wav")}
    r = client.post("/v1/audio/transcriptions", headers=auth, files=files,
                    data={"proofread": "intuitive"})
    assert r.json() == {"text": "Hej världen, det här är ett test.", "raw": backend.text,
                        "prompt_source": "default"}
    r = client.post("/v1/audio/transcriptions", headers=auth, files=files,
                    data={"response_format": "text"})
    assert r.text == backend.text


@needs_ffmpeg
def test_post_garbage(client, auth):
    r = client.post("/v1/audio/transcriptions", headers=auth,
                    files={"file": ("a.wav", b"not audio at all", "audio/wav")})
    assert r.status_code == 400


@needs_ffmpeg
def test_post_language_auto(client, auth, backend):
    client.post("/v1/audio/transcriptions", headers=auth,
                files={"file": ("a.wav", wav_bytes(1.0), "audio/wav")},
                data={"language": "auto"})
    assert backend.calls[-1][1] is None


@needs_ffmpeg
def test_post_model_not_installed(client, auth, backend):
    backend.by_lang["sv"] = "kb-whisper-medium-ct2"  # not installed
    r = client.post("/v1/audio/transcriptions", headers=auth,
                    files={"file": ("a.wav", wav_bytes(1.0), "audio/wav")})
    assert r.status_code == 409 and r.json()["error"] == "model_not_installed"


def test_post_without_file_is_bad_request(client, auth):
    r = client.post("/v1/audio/transcriptions", headers=auth, data={"language": "sv"})
    assert r.status_code == 400


# -- protocol additions: end-override and lang auto ---------------------------
def _end_with(client, auth, start_mode, end_msg, lang="sv", **start_kw):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, lang, start_mode, **start_kw)
        ws.send_bytes(pcm(1.0))
        ws.send_text(json.dumps(end_msg))
        return recv_result(ws)


def test_end_overrides_start_to_intuitive(client, auth, proof):
    r = _end_with(client, auth, "off", {"type": "end", "proofread": "intuitive"})
    assert r["proofread_applied"] is True and len(proof.calls) == 1


def test_end_overrides_start_to_off(client, auth, proof):
    r = _end_with(client, auth, "intuitive", {"type": "end", "proofread": "off"})
    assert r["proofread_applied"] is False and r["text"] == r["raw"] and proof.calls == []


def test_end_without_override_keeps_start(client, auth):
    r = _end_with(client, auth, "intuitive", {"type": "end"})
    assert r["proofread_applied"] is True


def test_end_invalid_override(client, auth):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        ws.send_text('{"type":"end","proofread":"wild"}')
        msgs = [json.loads(ws.receive_text()) for _ in range(2)]
    assert msgs[-1]["code"] == "bad_request"


def test_end_overrides_lang(client, auth, backend):
    _end_with(client, auth, "off", {"type": "end", "lang": "en"}, lang="sv")
    # the override also picks the English model
    assert backend.calls[-1] == (16000, "en", "whisper-large-v3-turbo-ct2")


def test_end_without_lang_keeps_start_lang(client, auth, backend):
    _end_with(client, auth, "off", {"type": "end"}, lang="sv")
    assert backend.calls[-1][1] == "sv"


def test_end_invalid_lang(client, auth):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws)
        ws.send_text('{"type":"end","lang":"not a lang!"}')
        msgs = [json.loads(ws.receive_text()) for _ in range(2)]
    assert msgs[-1]["code"] == "bad_request"


@pytest.mark.parametrize("lang", ["auto", None, "__omit__"])
def test_lang_auto_means_detect(client, auth, backend, lang):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        msg = {"type": "start", "proofread": "off", "sample_rate": 16000}
        if lang != "__omit__":
            msg["lang"] = lang
        ws.send_text(json.dumps(msg))
        ws.send_bytes(pcm(1.0))
        ws.send_text('{"type":"end"}')
        assert recv_result(ws)["type"] == "result"
    assert backend.calls == [(16000, None, "kb-whisper-large-ct2")]


def test_lang_explicit_and_regional(client, auth, backend):
    _end_with(client, auth, "off", {"type": "end"}, lang="en-US")
    assert backend.calls[-1][1] == "en"


# -- models: /v1/models, `model` in start, model_not_installed -------------------
def test_models_endpoint(client, auth):
    body = client.get("/v1/models", headers=auth).json()
    assert body["loaded"] == ["kb-whisper-large-ct2"]
    assert {m["id"] for m in body["models"]} == {"kb-whisper-large-ct2",
                                                  "whisper-large-v3-turbo-ct2"}
    assert body["effective"]["sv"] == "kb-whisper-large-ct2"
    assert "host_models" in body


def test_start_with_installed_model(client, auth, backend):
    r = dictate(client, auth, pcm(1.0), model="whisper-large-v3-turbo-ct2")
    assert r["type"] == "result"
    assert backend.calls == [(16000, "sv", "whisper-large-v3-turbo-ct2")]


def test_start_with_uninstalled_model(client, auth, backend):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, model="kb-whisper-tiny-ct2")
        m = json.loads(ws.receive_text())
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert m["type"] == "error" and m["code"] == "model_not_installed"
    assert exc.value.code == 1000 and backend.calls == []


def test_language_without_installed_model(client, auth, backend):
    backend.by_lang["en"] = "whisper-medium-en-ct2"  # chosen but not installed
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, lang="en")
        assert json.loads(ws.receive_text())["code"] == "model_not_installed"
    # sv keeps working
    assert dictate(client, auth, pcm(1.0), lang="sv")["type"] == "result"


def test_end_override_to_language_without_model(client, auth, backend):
    backend.by_lang["en"] = "whisper-medium-en-ct2"
    r = _end_with(client, auth, "off", {"type": "end", "lang": "en"}, lang="sv")
    assert r["type"] == "error" and r["code"] == "model_not_installed"


# -- stats, redaction and logging -------------------------------------------------
def test_stats_count_requests_and_errors(backend, cfg, token, proof, auth):
    stats = HostStats()
    with TestClient(make_app(backend, cfg, token, proof, stats)) as c:
        dictate(c, auth, pcm(1.0))
        with c.websocket_connect("/v1/dictate", headers=auth) as ws:
            start(ws, model="nope-model")
            ws.receive_text()
    assert (stats.requests, stats.errors) == (2, 1)


def test_token_redaction_filter():
    rec = logging.LogRecord("uvicorn.error", logging.INFO, "", 0,
                            '%s - "WebSocket %s" [accepted]',
                            ("1.2.3.4:5", "/v1/dictate?token=SECRET123&x=1"), None)
    assert RedactToken().filter(rec)
    assert "SECRET123" not in rec.getMessage() and "token=***&x=1" in rec.getMessage()


def test_request_logs_carry_no_audio_or_text(client, auth, backend, caplog):
    with caplog.at_level(logging.DEBUG):
        dictate(client, auth, pcm(1.0), proofread="intuitive")
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "audio_ms=1000" in logged and "bytes=32000" in logged
    assert backend.text not in logged and "Hej världen" not in logged
    assert TOKEN not in logged


# -- ProviderProofreader ---------------------------------------------------------
def test_local_proof_requires_valid_nonce_and_matches_token(client):
    import hashlib
    import hmac

    nonce = "ab" * 32
    response = client.get("/v1/local/proof", params={"nonce": nonce})
    assert response.status_code == 200
    assert response.json() == {
        "proof": hmac.new(TOKEN.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    }
    for invalid in ("", "ab" * 31, "ab" * 33, "z" * 64):
        assert client.get("/v1/local/proof", params={"nonce": invalid}).status_code == 400


class _Result:
    def __init__(self, text: str) -> None:
        self.text = text


class _Provider:
    def __init__(self, behaviour: Any) -> None:
        self.behaviour = behaviour
        self.closed = False
        self.client = httpx.Client()
        self.seen: list[tuple[str, str, str]] = []

    def proofread(self, text: str, level: str, prompt_language: str = "en",
                  on_chunk=None, system_override: str = "") -> _Result:
        self.seen.append((text, level, prompt_language))
        if callable(self.behaviour):
            return self.behaviour()
        return _Result(self.behaviour)

    def close(self) -> None:
        self.closed = True
        self.client.close()


def _proofreader(tmp_path, monkeypatch, behaviour, keys=None, **settings_kw):
    from viska.core.settings import SettingsService

    settings = SettingsService(tmp_path / "config.json")
    for name, value in settings_kw.items():
        setattr(settings, name, value)
    made: list[_Provider] = []
    ids: list[tuple[str, str, str | None]] = []

    def factory(provider_id: str, key: str, model: str | None) -> _Provider:
        ids.append((provider_id, key, model))
        made.append(_Provider(behaviour))
        return made[-1]

    keys = {"ollama-cloud": "k"} if keys is None else keys
    proofreader = ProviderProofreader(
        settings, key_getter=keys.get, provider_factory=factory, local_reachable=lambda: True
    )
    return proofreader, made, ids


def test_provider_proofreader_cloud_uses_configured_provider_and_key(tmp_path, monkeypatch):
    p, made, ids = _proofreader(tmp_path, monkeypatch, "Hej.", proofreadTarget="cloud")
    import asyncio

    assert p.available is True
    assert asyncio.run(p.proofread("hej eh", "sv", 2.0)) == "Hej."
    assert ids == [("ollama-cloud", "k", None)]  # provider default = deepseek-v4.1-flash:1017
    assert made[0].seen == [("hej eh", "intuitive", "sv")]


def test_provider_proofreader_local_needs_no_key(tmp_path, monkeypatch):
    p, _made, ids = _proofreader(tmp_path, monkeypatch, "Hej.", keys={})
    import asyncio

    assert p.available is True  # default target = local Ollama
    asyncio.run(p.proofread("x", "sv", 2.0))
    assert ids[0][0] == "ollama"


def test_provider_proofreader_unavailable_without_key(tmp_path, monkeypatch):
    p, _made, _ids = _proofreader(tmp_path, monkeypatch, "Hej.", keys={}, proofreadTarget="cloud")
    import asyncio

    assert p.available is False
    with pytest.raises(ProofreadFailed):
        asyncio.run(p.proofread("x", "sv", 2.0))


def test_provider_proofreader_timeout_and_failure(tmp_path, monkeypatch):
    import asyncio
    import time

    def slow():
        time.sleep(0.5)
        return _Result("late")

    p, made, _ids = _proofreader(tmp_path, monkeypatch, slow, proofreadTarget="cloud")
    with pytest.raises(ProofreadTimeout):
        asyncio.run(p.proofread("x", "sv", 0.1))

    def boom():
        raise RuntimeError("secret dictated text")

    p, _made, _ids = _proofreader(tmp_path, monkeypatch, boom, proofreadTarget="cloud")
    with pytest.raises(ProofreadFailed) as exc:
        asyncio.run(p.proofread("x", "sv", 1.0))
    assert "secret" not in str(exc.value)

    p, _made, _ids = _proofreader(tmp_path, monkeypatch, "  ", proofreadTarget="cloud")
    with pytest.raises(ProofreadFailed):
        asyncio.run(p.proofread("x", "sv", 1.0))


def test_provider_proofreader_httpx_timeout_cause_is_timeout(tmp_path, monkeypatch):
    import asyncio

    from viska.core.proofread.base import ProofreadError

    def provider_timeout():
        try:
            raise httpx.ReadTimeout("slow")
        except httpx.ReadTimeout as exc:
            raise ProofreadError("Ollama unreachable") from exc

    p, _made, _ids = _proofreader(tmp_path, monkeypatch, provider_timeout,
                                  proofreadTarget="cloud")
    with pytest.raises(ProofreadTimeout):
        asyncio.run(p.proofread("x", "sv", 2.0))


# -- HostServer under real uvicorn ------------------------------------------------
@pytest.fixture
def host_env(tmp_path, monkeypatch):
    from viska.core.engines.manager import EngineManager
    from viska.core.settings import SettingsService

    monkeypatch.setenv("VISKA_HOST_TOKEN", TOKEN)
    settings = SettingsService(tmp_path / "config.json")
    engines = EngineManager()
    yield engines, settings
    engines.shutdown()


def test_host_server_start_stop(host_env):
    engines, settings = host_env
    server = HostServer(engines, settings, port=0, proofreader=FakeProofreader())
    assert server.is_running is False
    server.start()
    try:
        assert server.is_running and server.port > 0
        r = httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=5)
        assert r.status_code == 200 and r.json()["status"] == "ok"
        # /v1/models needs the bearer token
        base = f"http://127.0.0.1:{server.port}/v1/models"
        assert httpx.get(base, timeout=5).status_code == 401
        ok = httpx.get(base, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=5)
        assert ok.status_code == 200 and ok.json()["loaded"] == []
    finally:
        server.stop()
    assert server.is_running is False
    with pytest.raises(httpx.TransportError):
        httpx.get(f"http://127.0.0.1:{server.port}/health", timeout=1)


def test_host_server_binds_loopback_only(host_env):
    engines, settings = host_env
    server = HostServer(engines, settings, port=0, proofreader=FakeProofreader())
    server.start()
    try:
        assert server._sock is not None
        assert server._sock.getsockname()[0] == "127.0.0.1"
    finally:
        server.stop()


def test_host_server_port_busy_raises_oserror(host_env):
    engines, settings = host_env
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    try:
        server = HostServer(engines, settings, port=blocker.getsockname()[1])
        with pytest.raises(OSError):
            server.start()
        assert server.is_running is False
    finally:
        blocker.close()


def test_host_server_port_comes_from_settings(host_env):
    engines, settings = host_env
    settings.hostPort = 45871
    assert HostServer(engines, settings).port == 45871


def test_host_server_without_token_refuses_to_start(host_env, monkeypatch):
    from viska.host.server import HostTokenUnavailable

    engines, settings = host_env
    monkeypatch.delenv("VISKA_HOST_TOKEN")  # null keyring backend in tests
    with pytest.raises(HostTokenUnavailable):
        HostServer(engines, settings, port=0).start()


def test_host_server_ws_denial_is_http_401(host_env):
    """Under real uvicorn (wsproto) a bad token must be refused with HTTP 401."""
    engines, settings = host_env
    server = HostServer(engines, settings, port=0, proofreader=FakeProofreader())
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as conn:
            conn.sendall(
                b"GET /v1/dictate?token=wrong HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                b"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            status_line = conn.recv(256).split(b"\r\n", 1)[0]
        assert b" 401 " in status_line
    finally:
        server.stop()

# -- v0.7.2 extensions ----------------------------------------------------
def test_prompt_start_and_end_priority(client, auth, proof):
    async def override(text, language, timeout, system_override=""):
        assert system_override == "last"
        return "checked"
    proof.proofread = override
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        start(ws, proofread="intuitive", prompt="first")
        ws.send_bytes(pcm(1))
        ws.send_text(json.dumps({"type": "end", "prompt": "last"}))
        result = recv_result(ws)
    assert result["prompt_source"] == "client"
    assert result["proofread_applied"]


@pytest.mark.parametrize("position", ["start", "end"])
def test_prompt_limit(client, auth, position):
    with client.websocket_connect("/v1/dictate", headers=auth) as ws:
        if position == "start":
            start(ws, prompt="x" * 16_001)
        else:
            start(ws)
            assert json.loads(ws.receive_text())["type"] == "ready"
            ws.send_text(json.dumps({"type": "end", "prompt": "x" * 16_001}))
        assert json.loads(ws.receive_text())["code"] == "bad_request"


def test_prompt_longer_than_legacy_limit_is_used(client, auth, proof):
    """The bundled intuitive prompt is longer than the old 4,000-character limit."""
    async def override(text, language, timeout, system_override=""):
        assert system_override == "x" * 7_500
        return "checked"
    proof.proofread = override
    result = dictate(client, auth, pcm(1), proofread="intuitive", prompt="x" * 7_500)
    assert result["prompt_source"] == "client"


def test_disallowed_prompt_is_ignored(backend, cfg, token, proof, auth, caplog):
    with (TestClient(make_app(backend, replace(cfg, allow_client_prompt=False),
                              token, proof)) as c, caplog.at_level(logging.INFO)):
        result = dictate(c, auth, pcm(1), proofread="intuitive", prompt="ignored")
    assert result["prompt_source"] == "default"
    assert "client_prompt_ignored" in caplog.text
    assert "ignored" not in caplog.text.replace("client_prompt_ignored", "")


def test_prompt_multipart(client, auth, proof):
    async def override(text, language, timeout, system_override=""):
        assert system_override == "custom"
        return "checked"
    proof.proofread = override
    r = client.post("/v1/audio/transcriptions", headers=auth,
                    files={"file": ("audio.wav", wav_bytes(1), "audio/wav")},
                    data={"proofread": "intuitive", "prompt": "custom"})
    assert r.status_code == 200 and r.json()["prompt_source"] == "client"


def test_progressive_grant_and_partial_order(backend, cfg, token, proof, auth, monkeypatch):
    import viska.host.server as host_server
    from viska.core.progressive import ProgressiveSegmenter
    from viska.core.vad import AmplitudeVad

    monkeypatch.setattr(host_server, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(AmplitudeVad()))
    with TestClient(make_app(backend, replace(cfg, progressive=True), token, proof)) as c:
        assert "progressive" in c.get("/health").json()["features"]
        with c.websocket_connect("/v1/dictate", headers=auth) as ws:
            start(ws, progressive=True)
            assert json.loads(ws.receive_text())["progressive"] is True
            ws.send_bytes(pcm(16))
            ws.send_bytes(bytes(2 * 16000 * 2))
            ws.send_text('{"type":"end"}')
            seen = [json.loads(ws.receive_text()), json.loads(ws.receive_text())]
            assert [item["type"] for item in seen] == ["partial", "result"]
            assert seen[0]["seq"] == 1
            assert len(backend.calls) == 2  # first cut, then tail


def test_progressive_proofreads_once_with_the_whole_transcript(backend, cfg, token, proof, auth,
                                                                monkeypatch):
    # Segments are transcribed while the user speaks, but proofreading must see the
    # whole dictation at once: the intuitive prompt relies on the larger context.
    import viska.host.server as host_server
    from viska.core.progressive import ProgressiveSegmenter
    from viska.core.vad import AmplitudeVad

    monkeypatch.setattr(host_server, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(AmplitudeVad()))
    with (
        TestClient(make_app(backend, replace(cfg, progressive=True), token, proof)) as c,
        c.websocket_connect("/v1/dictate", headers=auth) as ws,
    ):
        start(ws, proofread="intuitive", progressive=True)
        assert json.loads(ws.receive_text())["progressive"] is True
        ws.send_bytes(pcm(16))
        ws.send_bytes(bytes(2 * 16000 * 2))
        ws.send_text('{"type":"end"}')
        messages = [json.loads(ws.receive_text())]
        while messages[-1]["type"] != "result":
            messages.append(json.loads(ws.receive_text()))
    assert len(backend.calls) == 2
    assert [text for text, _, _ in proof.calls] == [f"{backend.text} {backend.text}"]
    assert messages[-1]["raw"] == f"{backend.text} {backend.text}"
    assert messages[-1]["proofread_applied"] is True


def test_progressive_denied(backend, cfg, token, proof, auth):
    with TestClient(make_app(backend, cfg, token, proof)) as c:
        assert c.get("/health").json()["features"] == ["client_prompt"]
        with c.websocket_connect("/v1/dictate", headers=auth) as ws:
            start(ws, progressive=True)
            assert json.loads(ws.receive_text())["progressive"] is False
            ws.send_bytes(pcm(16))
            ws.send_text('{"type":"end"}')
            assert json.loads(ws.receive_text())["type"] == "result"
            assert len(backend.calls) == 1


def test_progressive_lang_change_falls_back_to_whole(backend, cfg, token, proof, auth,
                                                       monkeypatch):
    import viska.host.server as host_server
    from viska.core.progressive import ProgressiveSegmenter
    from viska.core.vad import AmplitudeVad

    monkeypatch.setattr(host_server, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(AmplitudeVad()))
    with TestClient(make_app(backend, replace(cfg, progressive=True), token, proof)) as c:
        with c.websocket_connect("/v1/dictate", headers=auth) as ws:
            start(ws, progressive=True)
            ws.send_bytes(pcm(16))
            ws.send_bytes(bytes(2 * 16000 * 2))
            ws.send_text('{"type":"end","lang":"en"}')
            messages = []
            while True:
                msg = json.loads(ws.receive_text())
                messages.append(msg)
                if msg["type"] == "result":
                    break
        assert backend.calls[-1] == (18 * 16000, "en", "whisper-large-v3-turbo-ct2")
        assert messages[-1]["type"] == "result"


def test_progressive_cancel_drops_segment_job(backend, cfg, token, proof, auth, monkeypatch):
    import viska.host.server as host_server
    from viska.core.progressive import ProgressiveSegmenter
    from viska.core.vad import AmplitudeVad

    monkeypatch.setattr(host_server, "ProgressiveSegmenter",
                        lambda: ProgressiveSegmenter(AmplitudeVad()))
    with TestClient(make_app(backend, replace(cfg, progressive=True), token, proof)) as c, (
        c.websocket_connect("/v1/dictate", headers=auth)
    ) as ws:
        start(ws, progressive=True)
        ws.send_bytes(pcm(16))
        ws.send_bytes(bytes(2 * 16000 * 2))
        ws.send_text('{"type":"cancel"}')
        assert json.loads(ws.receive_text())["type"] == "ready"
        with pytest.raises(WebSocketDisconnect):
            while True:
                assert json.loads(ws.receive_text())["type"] != "result"
