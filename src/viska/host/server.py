"""The host HTTP/WebSocket server: docs/HOST_PROTOCOL.md v1 on Starlette + uvicorn.

``create_app`` is the pure ASGI app (fake backend and proofreader in tests);
``HostServer`` runs it under uvicorn in a background thread with its own event
loop, bound to 127.0.0.1 only (``tailscale serve`` adds TLS, D14). When the user
enables the local network, a second uvicorn server on the same loop listens on
0.0.0.0 with TLS (a self-signed certificate, pinned by clients) for private
peers only; its failure never stops the loopback listener.

Privacy: neither audio nor text is ever logged, only durations, byte counts and
status. ``?token=`` is masked in every uvicorn log line.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from viska import __version__
from viska.core import secrets
from viska.core.engines.manager import EngineManager, Priority
from viska.core.hostclient import MAX_PROMPT_CHARS
from viska.core.progressive import ProgressiveSegmenter, initial_prompt
from viska.core.settings import SettingsService
from viska.host import lan as lan_mod
from viska.host import tls
from viska.host.audio import SAMPLE_RATE, FfmpegMissing, decode_audio, pcm16_to_float32
from viska.host.backend import (
    EngineManagerBackend,
    HostBackend,
    HostUnavailable,
    ModelNotInstalled,
)
from viska.host.executors import IO, run
from viska.host.executors import shutdown as shutdown_executors
from viska.host.notify import sd_notify
from viska.host.proofread import (
    Proofreader,
    ProofreadFailed,
    ProofreadTimeout,
    ProviderProofreader,
    prompt_language,
    proofread_deadline,
)

log = logging.getLogger("viska.host")

BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LAN_BIND_HOST = "0.0.0.0"  # noqa: S104 - the local-network listener, TLS and private peers only
LAN_STATUSES = ("off", "running", "port_busy", "cert_error", "error")
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
_LANG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
_MODEL_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_MODES = ("off", "intuitive")

_HTTP_STATUS = {
    "bad_request": 400,
    "empty_audio": 400,
    "too_long": 413,
    "not_ready": 503,
    "model_not_installed": 409,
    "internal": 500,
}


@dataclass(frozen=True)
class HostSettings:
    """A snapshot of the settings the HTTP layer needs, read per request."""

    allow_proofread: bool = True
    allow_client_prompt: bool = True
    progressive: bool = False
    max_audio_seconds: float = 600.0
    idle_timeout: float = 30.0
    min_audio_ms: int = 300


class HostStats:
    """Thread-safe request counters for the UI (never any content)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests = 0
        self._errors = 0

    def record(self, ok: bool) -> None:
        with self._lock:
            self._requests += 1
            if not ok:
                self._errors += 1

    @property
    def requests(self) -> int:
        with self._lock:
            return self._requests

    @property
    def errors(self) -> int:
        with self._lock:
            return self._errors


class RedactToken(logging.Filter):
    """uvicorn logs WS request paths including ``?token=``; blank the value."""

    _pattern = re.compile(r"([?&]token=)[^&\s\"]*", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "token=" in message.lower():
            record.msg, record.args = self._pattern.sub(r"\1***", message), ()
        return True


def install_log_redaction() -> None:
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        target = logging.getLogger(name)
        if not any(isinstance(f, RedactToken) for f in target.filters):
            target.addFilter(RedactToken())
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no request URLs in logs


def _language(value: Any) -> tuple[bool, str | None]:
    """(valid, whisper language). Omitted/null/"auto" means detect (None)."""
    if value is None or value == "" or value == "auto":
        return True, None
    if not isinstance(value, str) or not _LANG.match(value):
        return False, None
    return True, value.split("-")[0].lower()


def _valid_prompt(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= MAX_PROMPT_CHARS


def _bearer(header: str | None) -> str | None:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip()
    return None


class _PipelineError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def create_app(
    backend: HostBackend,
    settings_snapshot: Callable[[], HostSettings],
    token_provider: Callable[[], str | None],
    proofreader: Proofreader,
    stats: HostStats | None = None,
    proofread_cache: Callable[[], tuple[bool, str | None]] | None = None,
    lan: bool = False,
) -> Starlette:
    """The host ASGI app. ``lan=True`` is the local-network variant: no
    ``/v1/local/proof`` route and a middleware that refuses non-private peers."""
    counters = stats or HostStats()

    def token_ok(candidate: str | None) -> bool:
        expected = token_provider()
        if not candidate or not expected:
            return False
        return hmac.compare_digest(candidate.encode(), expected.encode())

    def log_request(kind: str, status: str, audio_ms: int, nbytes: int,
                    asr_ms: int = 0, proof_ms: int = 0) -> None:
        counters.record(status == "ok")
        log.info("%s status=%s audio_ms=%d asr_ms=%d proof_ms=%d bytes=%d",
                 kind, status, audio_ms, asr_ms, proof_ms, nbytes)

    async def _proofread_usable() -> bool:
        if proofread_cache is not None:
            return proofread_cache()[0]
        return bool(await run(IO, lambda: proofreader.available))

    async def run_pipeline(
        audio: np.ndarray, lang: str | None, mode: str, model: str | None,
        prompt: str = "", raw_override: str | None = None,
    ) -> dict[str, Any]:
        """Resolve the model, transcribe, then optionally proofread."""
        cfg = settings_snapshot()
        t0 = time.monotonic()
        audio_ms = int(len(audio) * 1000 / SAMPLE_RATE)
        raw, asr_ms, proof_ms = "", 0, 0
        text, applied, warning = "", False, None
        if audio_ms >= cfg.min_audio_ms:
            try:
                model_id = await backend.resolve(lang, model)
            except ModelNotInstalled as exc:
                raise _PipelineError("model_not_installed", "model is not installed") from exc
            t1 = time.monotonic()
            try:
                raw = (await backend.transcribe(audio, lang, model_id)
                       if raw_override is None else raw_override)
            except HostUnavailable as exc:
                raise _PipelineError("not_ready", str(exc)) from exc
            except ModelNotInstalled as exc:
                raise _PipelineError("model_not_installed", "model is not installed") from exc
            asr_ms = int((time.monotonic() - t1) * 1000)
            text = raw
            if mode == "intuitive" and raw:
                if not cfg.allow_proofread or not await _proofread_usable():
                    warning = "proofread_unavailable"
                else:
                    t2 = time.monotonic()
                    try:
                        host_prompt = getattr(proofreader, "_settings", None)
                        server_prompt = (host_prompt.proofread_custom_prompt_value()
                                         if host_prompt is not None else "")
                        selected = (prompt if cfg.allow_client_prompt and prompt.strip()
                                    else server_prompt)
                        deadline = proofread_deadline(len(raw))
                        if selected:
                            text = await proofreader.proofread(
                                raw, prompt_language(lang), deadline, selected
                            )
                        else:
                            text = await proofreader.proofread(
                                raw, prompt_language(lang), deadline
                            )
                        prompt_source = ("client" if selected == prompt and prompt.strip()
                                         and cfg.allow_client_prompt else
                                         "server" if selected else "default")
                        applied = True
                    except ProofreadTimeout:
                        warning = "proofread_timeout"
                    except ProofreadFailed:
                        warning = "proofread_failed"
                    except Exception:
                        warning = "proofread_failed"
                    proof_ms = int((time.monotonic() - t2) * 1000)
                    if not applied:
                        text = raw
        result = {
            "raw": raw, "text": text, "proofread_applied": applied, "warning": warning,
            "audio_ms": audio_ms,
            "timings": {"asr_ms": asr_ms, "proof_ms": proof_ms,
                        "total_ms": int((time.monotonic() - t0) * 1000)},
        }
        if applied:
            result["prompt_source"] = prompt_source
        return result

    # -- GET /health (no auth: it leaks nothing but the model name) -----------
    async def health(_request: Request) -> Response:
        info = await backend.health_info()
        cfg = settings_snapshot()
        available, reason = (proofread_cache() if proofread_cache is not None else
                             (await _proofread_usable(), None))
        result = {
            "status": "ok",
            "app": "viska",
            "model": info.get("model", ""),
            "device": info.get("device", ""),
            "compute_type": info.get("compute_type", ""),
            "ready": bool(info.get("ready", False)),
            "proofread": bool(cfg.allow_proofread and available),
            "version": __version__,
            "max_audio_seconds": int(cfg.max_audio_seconds),
            "max_prompt_chars": MAX_PROMPT_CHARS,
            # Advertised only when honoured, so a client knows its prompt will be used.
            "features": (["client_prompt"] if cfg.allow_client_prompt else [])
                        + (["progressive"] if cfg.progressive else []),
        }
        if not cfg.allow_proofread:
            result["proofread_reason"] = "disabled"
        elif not available and reason:
            result["proofread_reason"] = reason
        return JSONResponse(result)

    async def local_proof(request: Request) -> Response:
        nonce = request.query_params.get("nonce", "")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", nonce):
            return JSONResponse({"error": "bad_request"}, status_code=400)
        token = token_provider()
        if not token:
            return JSONResponse({"error": "not_ready"}, status_code=503)
        proof = hmac.new(token.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        return JSONResponse({"proof": proof})

    # -- GET /v1/models ---------------------------------------------------------
    async def models(request: Request) -> Response:
        if not token_ok(_bearer(request.headers.get("authorization"))):
            return _unauthorized()
        info = await backend.models_info()
        return JSONResponse(info)

    # -- WS /v1/dictate -----------------------------------------------------------
    async def dictate(ws: WebSocket) -> None:
        candidate = _bearer(ws.headers.get("authorization")) or ws.query_params.get("token")
        if not token_ok(candidate):
            try:
                await ws.send_denial_response(Response("unauthorized", status_code=401))
            except RuntimeError:
                await ws.close(code=4401)
            return
        await ws.accept()

        async def send_error(code: str, message: str) -> None:
            payload: dict[str, object] = {"type": "error", "code": code, "message": message}
            if code == "too_long":
                payload["max_audio_seconds"] = int(settings_snapshot().max_audio_seconds)
            await ws.send_text(json.dumps(payload))
            await ws.close(code=1000)

        buf = bytearray()
        active = True
        started = False
        lang: str | None = None
        mode = "off"
        model: str | None = None
        model_id = ""
        prompt = ""
        start_lang: str | None = None
        progressive = False
        segmenter: ProgressiveSegmenter | None = None
        pending: asyncio.Task[str] | None = None
        parts: list[str] = []
        seq = 0
        pending_cuts: list[tuple[np.ndarray, bool]] = []
        prompt_reset = False
        next_reset = False

        async def segment_transcribe(audio: np.ndarray) -> str:
            segment_method = getattr(backend, "transcribe_segment", None)
            if segment_method is not None:
                return await segment_method(audio, start_lang, model_id,
                                            initial_prompt(" ".join(parts), prompt_reset))
            return await backend.transcribe(audio, start_lang, model_id)

        async def flush() -> None:
            nonlocal pending, seq, prompt_reset, next_reset
            if pending is None:
                return
            text = await pending
            if not active:
                return
            pending = None
            parts.append(text.strip())
            prompt_reset = next_reset
            seq += 1
            await ws.send_text(json.dumps({"type": "partial", "seq": seq,
                                           "text": " ".join(p for p in parts if p)},
                                          ensure_ascii=False))

        try:
            while True:
                cfg = settings_snapshot()
                max_bytes = int(cfg.max_audio_seconds * SAMPLE_RATE * 2)
                try:
                    msg = await asyncio.wait_for(ws.receive(), cfg.idle_timeout)
                except TimeoutError:
                    await send_error("bad_request", "idle timeout")
                    log_request("dictate", "idle", 0, len(buf))
                    return
                if msg["type"] == "websocket.disconnect":
                    active = False
                    pending_cuts.clear()
                    if pending is not None:
                        pending.cancel()
                    log_request("dictate", "disconnected", 0, len(buf))
                    return
                if msg.get("bytes") is not None:
                    buf += msg["bytes"]
                    if progressive and segmenter is not None:
                        pending_cuts.extend(
                            (cut.audio, cut.reset_prompt)
                            for cut in segmenter.feed(pcm16_to_float32(msg["bytes"]))
                        )
                        if pending is not None and pending.done():
                            await flush()
                        if pending is None and pending_cuts:
                            cut_audio, next_reset = pending_cuts.pop(0)
                            pending = asyncio.create_task(segment_transcribe(cut_audio))
                    if len(buf) > max_bytes:
                        active = False
                        pending_cuts.clear()
                        if pending is not None:
                            pending.cancel()
                        await send_error("too_long", "audio too long")
                        log_request("dictate", "too_long", 0, len(buf))
                        return
                    continue
                try:
                    data = json.loads(msg.get("text") or "")
                    kind = data.get("type")
                except (ValueError, AttributeError):
                    await send_error("bad_request", "invalid message")
                    return
                if kind == "start":
                    if started:
                        await send_error("bad_request", "duplicate start")
                        return
                    ok, lang = _language(data.get("lang"))
                    mode = data.get("proofread") or "off"
                    model = data.get("model")
                    prompt = data.get("prompt", "")
                    requested = data.get("progressive", False)
                    if (not _valid_prompt(prompt) or type(requested) is not bool
                            or not ok or mode not in _MODES
                            or data.get("sample_rate", SAMPLE_RATE) != SAMPLE_RATE
                            or not (model is None
                                    or (isinstance(model, str) and _MODEL_ID.match(model)))):
                        await send_error("bad_request", "invalid start message")
                        return
                    try:
                        model_id = await backend.resolve(lang, model)
                    except ModelNotInstalled:
                        await send_error("model_not_installed", "model is not installed")
                        log_request("dictate", "model_not_installed", 0, len(buf))
                        return
                    started = True
                    start_lang = lang
                    progressive = bool(requested and cfg.progressive)
                    segmenter = ProgressiveSegmenter() if progressive else None
                    await ws.send_text(json.dumps({
                        "type": "ready", "progressive": progressive,
                        "max_audio_seconds": int(cfg.max_audio_seconds),
                    }))
                    await backend.prewarm(model_id)  # load while the user speaks
                elif kind == "cancel":
                    active = False
                    pending_cuts.clear()
                    if pending is not None:
                        pending.cancel()
                    log_request("dictate", "cancelled", 0, len(buf))
                    await ws.close(code=1000)
                    return
                elif kind == "end":
                    if not started:
                        await send_error("bad_request", "end before start")
                        return
                    if "prompt" in data:
                        if not _valid_prompt(data["prompt"]):
                            await send_error("bad_request", "invalid prompt")
                            return
                        prompt = data["prompt"]
                    override = data.get("proofread")
                    if override is not None:  # `end` may override the mode from `start`
                        if override not in _MODES:
                            await send_error("bad_request", "invalid proofread value")
                            return
                        mode = override
                    if "lang" in data:  # `end` may override the language from `start`
                        ok, end_lang = _language(data.get("lang"))
                        if not ok:
                            await send_error("bad_request", "invalid lang value")
                            return
                        lang = end_lang
                    nbytes = len(buf)
                    audio = pcm16_to_float32(buf)  # odd trailing byte dropped
                    del buf[:]
                    try:
                        if prompt.strip() and not cfg.allow_client_prompt:
                            log.info("client_prompt_ignored")
                        joined = None
                        if (progressive and segmenter is not None
                                and lang == start_lang and len(audio) >= cfg.min_audio_ms
                                * SAMPLE_RATE / 1000):
                            while pending is not None or pending_cuts:
                                await flush()
                                if pending_cuts:
                                    cut_audio, next_reset = pending_cuts.pop(0)
                                    pending = asyncio.create_task(segment_transcribe(cut_audio))
                            tail = segmenter.tail()
                            if len(tail):
                                tail_model = await backend.resolve(lang, model)
                                segment_method = getattr(backend, "transcribe_segment", None)
                                if segment_method is not None:
                                    tail_text = await segment_method(
                                        tail, lang, tail_model,
                                        initial_prompt(" ".join(parts), prompt_reset),
                                    )
                                else:
                                    tail_text = await backend.transcribe(tail, lang, tail_model)
                                parts.append(tail_text.strip())
                            joined = " ".join(p for p in parts if p)
                        elif pending is not None:
                            pending_cuts.clear()
                            pending.cancel()
                        result = await run_pipeline(audio, lang, mode, model, prompt, joined)
                    except (HostUnavailable, ModelNotInstalled) as exc:
                        code = ("model_not_installed" if isinstance(exc, ModelNotInstalled)
                                else "not_ready")
                        await send_error(code, "model is not installed" if code ==
                                         "model_not_installed" else "not ready")
                        return
                    except _PipelineError as exc:
                        await send_error(exc.code, str(exc))
                        log_request("dictate", exc.code, 0, nbytes)
                        return
                    await ws.send_text(json.dumps({"type": "result", **result},
                                                  ensure_ascii=False))
                    t = result["timings"]
                    log_request("dictate", "ok", result["audio_ms"], nbytes,
                                t["asr_ms"], t["proof_ms"])
                    await ws.close(code=1000)
                    return
                else:
                    await send_error("bad_request", "unknown message type")
                    return
        except WebSocketDisconnect:
            active = False
            pending_cuts.clear()
            if pending is not None:
                pending.cancel()
            log_request("dictate", "disconnected", 0, len(buf))
        except Exception as exc:
            active = False
            pending_cuts.clear()
            if pending is not None:
                pending.cancel()
            log.error("dictate failed: %s", type(exc).__name__)
            with contextlib.suppress(Exception):
                await send_error("internal", "internal error")

    # -- POST /v1/audio/transcriptions -----------------------------------------------
    async def transcriptions(request: Request) -> Response:
        if not token_ok(_bearer(request.headers.get("authorization"))):
            return _unauthorized()
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            declared = 0
        if declared > MAX_UPLOAD_BYTES:
            return JSONResponse({"error": "too_long"}, status_code=413)
        received = 0
        chunks = []
        try:
            async for chunk in request.stream():
                received += len(chunk)
                if received > MAX_UPLOAD_BYTES:
                    return JSONResponse({"error": "too_long"}, status_code=413)
                chunks.append(chunk)
            from starlette.formparsers import MultiPartParser

            async def body_stream():
                for chunk in chunks:
                    yield chunk

            form = await MultiPartParser(request.headers, body_stream(),
                                         max_files=1, max_fields=10).parse()
        except Exception:
            return JSONResponse({"error": "bad_request"}, status_code=400)
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            return JSONResponse({"error": "bad_request"}, status_code=400)
        language = str(form.get("language") or "sv")
        response_format = str(form.get("response_format") or "json")
        mode = str(form.get("proofread") or "off")
        prompt = form.get("prompt", "")
        if not isinstance(prompt, str):
            return JSONResponse({"error": "bad_request"}, status_code=400)
        ok, lang = _language(language)
        if (not ok or mode not in _MODES or not _valid_prompt(prompt)
                or response_format not in ("json", "text")):
            return JSONResponse({"error": "bad_request"}, status_code=400)
        data = await upload.read()
        try:
            audio = await run(IO, decode_audio, data)
        except ValueError:
            return JSONResponse({"error": "bad_request", "message": "undecodable audio"},
                                status_code=400)
        except FfmpegMissing:
            return JSONResponse({"error": "internal", "message": "ffmpeg missing"},
                                status_code=500)
        if len(audio) > settings_snapshot().max_audio_seconds * SAMPLE_RATE:
            return JSONResponse({"error": "too_long"}, status_code=413)
        try:
            if prompt.strip() and not settings_snapshot().allow_client_prompt:
                log.info("client_prompt_ignored")
            result = await run_pipeline(audio, lang, mode, None, prompt)
        except _PipelineError as exc:
            log_request("transcribe", exc.code, 0, len(data))
            return JSONResponse({"error": exc.code, "message": str(exc)},
                                status_code=_HTTP_STATUS.get(exc.code, 500))
        t = result["timings"]
        log_request("transcribe", "ok", result["audio_ms"], len(data),
                    t["asr_ms"], t["proof_ms"])
        if response_format == "text":
            return PlainTextResponse(result["text"])
        body: dict[str, Any] = {"text": result["text"]}
        if result["proofread_applied"]:
            body["raw"] = result["raw"]
            body["prompt_source"] = result["prompt_source"]
        return JSONResponse(body)

    def _unauthorized() -> Response:
        return JSONResponse({"error": "unauthorized"}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})

    routes = [
        Route("/health", health, methods=["GET"]),
        Route("/v1/models", models, methods=["GET"]),
        Route("/v1/audio/transcriptions", transcriptions, methods=["POST"]),
        WebSocketRoute("/v1/dictate", dictate),
    ]
    if not lan:  # the proof of local ownership is for loopback clients only
        routes.insert(1, Route("/v1/local/proof", local_proof, methods=["GET"]))
    return Starlette(
        routes=routes,
        middleware=[Middleware(lan_mod.LanSourceFilter)] if lan else [],
    )


class HostTokenUnavailable(RuntimeError):
    """No bearer token could be read or stored (no keyring, no VISKA_HOST_TOKEN)."""


class HostServer:
    """uvicorn in a background thread with its own asyncio loop, loopback only.

    Shares ``engines`` and ``settings`` with the caller; requests lease engines
    with ``Priority.REMOTE``. ``start()`` raises ``OSError`` if the port is busy
    and ``HostTokenUnavailable`` if no token exists. ``port`` is the port the
    server is bound to (a requested port of 0 picks a free one).
    """

    def __init__(
        self,
        engines: EngineManager,
        settings: SettingsService,
        *,
        port: int | None = None,
        proofreader: Proofreader | None = None,
        tls_directory: Path | None = None,
    ) -> None:
        self._engines = engines
        self._settings = settings
        self._requested_port = port
        self._proofreader = proofreader
        self._thread: threading.Thread | None = None
        self._server: Any = None
        self._sock: socket.socket | None = None
        self._backend: EngineManagerBackend | None = None
        self._token: str | None = None
        self._bound_port = 0
        self.stats = HostStats()
        self._availability: tuple[bool, str | None] = (False, None)
        self._refresh_task: asyncio.Task[None] | None = None
        self._refresh_event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._active_proofreader: Proofreader | None = None
        self._tls_directory = tls_directory
        self._lan_lock = threading.RLock()
        self._lan_server: Any = None
        self._lan_sock: socket.socket | None = None
        self._lan_future: Any = None
        self._lan_port = 0
        self._lan_status = "off"
        self._app_parts: tuple[Any, ...] | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        return self._bound_port or self._requested_port or self._settings.host_port_value()

    @property
    def lan_status(self) -> str:
        """One of ``LAN_STATUSES``: the state of the local-network listener."""
        return self._lan_status

    @property
    def lan_port(self) -> int:
        """The port the local-network listener is bound to (0 when it is not running)."""
        return self._lan_port if self._lan_status == "running" else 0

    def lan_certificate(self) -> tuple[Path, Path]:
        """(certificate, key) paths of the local-network certificate (may not exist yet)."""
        directory = self._tls_directory or tls.tls_directory()
        return directory / tls.CERT_NAME, directory / tls.KEY_NAME

    def lan_pin(self) -> str:
        """The pin of the local-network certificate; "" while none has been created."""
        return tls.cert_pin(self.lan_certificate()[0]) or ""

    def snapshot(self) -> HostSettings:
        return HostSettings(
            allow_proofread=self._settings.host_allow_proofread_value(),
            allow_client_prompt=self._settings.host_allow_client_prompt_value(),
            progressive=self._settings.host_progressive_value(),
        )

    def rotate_token(self) -> str | None:
        """Replace the stored token; running clients must be re-paired (B4/B5)."""
        token = secrets.rotate_host_token()
        if token is not None:
            self._token = token
        return token

    def start(self) -> None:
        import uvicorn

        if self.is_running:
            return
        token = secrets.ensure_host_token()
        if token is None:
            raise HostTokenUnavailable(
                "no host token: the keyring is unusable and VISKA_HOST_TOKEN is not set"
            )
        self._token = token
        port = self._requested_port if self._requested_port is not None else (
            self._settings.host_port_value()
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # POSIX: allow quick restarts
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((BIND_HOST, port))
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._bound_port = sock.getsockname()[1]
        backend = EngineManagerBackend(self._engines, self._settings)
        self._backend = backend
        self._active_proofreader = self._proofreader or ProviderProofreader(self._settings)
        self._app_parts = (backend, self._active_proofreader)
        app = self._build_app(lan=False)
        install_log_redaction()
        config = uvicorn.Config(
            app, log_config=None, access_log=False, ws="wsproto", lifespan="off",
            server_header=False, date_header=False, timeout_graceful_shutdown=2,
            limit_concurrency=64, timeout_keep_alive=30,
        )
        server = uvicorn.Server(config)
        self._server = server
        self._thread = threading.Thread(
            target=lambda: asyncio.run(self._serve(server, sock)),
            name="viska-host",
            daemon=True,
        )
        self._thread.start()
        deadline = time.monotonic() + 10
        while not server.started and self._thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not server.started:
            log.error("host_bind_failed")
            self.stop()
            raise RuntimeError("host server failed to start")
        sd_notify("READY=1")
        log.info("host_started port=%d", self._bound_port)
        self.sync_lan(force=True)

    def _build_app(self, lan: bool) -> Starlette:
        assert self._app_parts is not None
        backend, proofreader = self._app_parts
        return create_app(
            backend,
            self.snapshot,
            lambda: self._token,
            proofreader,
            self.stats,
            lambda: self._availability,
            lan=lan,
        )

    # -- the local-network listener -----------------------------------------------

    def sync_lan(self, force: bool = False) -> str:
        """Make the LAN listener match the settings; returns ``lan_status``.

        Starts, stops or restarts only that listener (the loopback one is untouched).
        Without a change in ``host_lan_enabled`` or ``host_lan_port`` a running listener
        is left alone, unless ``force`` asks for a fresh attempt.
        """
        with self._lan_lock:
            if self._loop is None or not self.is_running:
                return self._lan_status
            wanted = self._settings.host_lan_enabled_value()
            port = self._settings.host_lan_port_value()
            running = self._lan_server is not None
            if running and wanted and port == self._lan_port and not force:
                return self._lan_status
            if not running and not wanted:
                self._set_lan_status("off")
                return self._lan_status
            if running:
                self._stop_lan()
            if wanted:
                try:
                    self._start_lan(port)
                except Exception as exc:  # the loopback listener must never be affected
                    log.error("lan_error type=%s", type(exc).__name__)
                    self._set_lan_status("error")
            else:
                self._set_lan_status("off")
            return self._lan_status

    def renew_certificate(self) -> bool:
        """Replace the local-network certificate and key; the listener restarts with them.

        Every client paired over the local network must pair again. False on failure.
        """
        with self._lan_lock:
            directory = self._tls_directory
            had_listener = self._lan_server is not None
            if had_listener:
                self._stop_lan()
            try:
                tls.renew(directory)
            except (OSError, ImportError):
                log.error("lan_cert_error")
                self._set_lan_status("cert_error")
                return False
            if had_listener or self._settings.host_lan_enabled_value():
                self.sync_lan(force=True)
            return True

    def _set_lan_status(self, status: str) -> None:
        if status != self._lan_status:
            self._lan_status = status

    def _start_lan(self, port: int) -> None:
        import uvicorn

        class LanConfig(uvicorn.Config):
            """TLS 1.2 and 1.3 only, whatever the interpreter's default is."""

            def load(self) -> None:
                super().load()
                if self.ssl is not None:
                    self.ssl.minimum_version = ssl.TLSVersion.TLSv1_2

        directory = self._tls_directory
        try:
            cert_path, key_path = tls.ensure(directory)
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert_path, key_path)
        except (OSError, ImportError, ssl.SSLError, ValueError):
            log.error("lan_cert_error")
            self._set_lan_status("cert_error")
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if port == self._bound_port:
                raise OSError("same port as the loopback listener")
            if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((LAN_BIND_HOST, port))
        except OSError:
            sock.close()
            log.warning("lan_port_busy port=%d", port)
            self._set_lan_status("port_busy")
            return
        try:
            config = LanConfig(
                self._build_app(lan=True), log_config=None, access_log=False, ws="wsproto",
                lifespan="off", server_header=False, date_header=False,
                timeout_graceful_shutdown=2, limit_concurrency=64, timeout_keep_alive=30,
                ssl_certfile=str(cert_path), ssl_keyfile=str(key_path),
            )
            server = uvicorn.Server(config)
            assert self._loop is not None
            future = asyncio.run_coroutine_threadsafe(self._serve_lan(server, sock), self._loop)
        except Exception as exc:
            sock.close()
            log.error("lan_error type=%s", type(exc).__name__)
            self._set_lan_status("error")
            return
        deadline = time.monotonic() + 10
        while not server.started and not future.done() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not server.started:
            server.should_exit = True
            server.force_exit = True
            try:
                future.result(timeout=2)
            except Exception as exc:
                log.error("lan_error type=%s", type(exc).__name__)
            else:
                log.error("lan_error type=NotStarted")
            sock.close()
            self._set_lan_status("error")
            return
        self._lan_server, self._lan_sock, self._lan_future = server, sock, future
        self._lan_port = sock.getsockname()[1]
        self._set_lan_status("running")
        log.info("lan_started port=%d", self._lan_port)

    @staticmethod
    async def _serve_lan(server: Any, sock: socket.socket) -> None:
        await server.serve(sockets=[sock])

    def _stop_lan(self) -> None:
        server, sock, future = self._lan_server, self._lan_sock, self._lan_future
        self._lan_server = self._lan_sock = self._lan_future = None
        self._lan_port = 0
        if server is not None:
            server.should_exit = True
            if future is not None:
                try:
                    future.result(timeout=5)
                except Exception:
                    server.force_exit = True
                    with contextlib.suppress(Exception):
                        future.result(timeout=2)
        if sock is not None:
            sock.close()
        if server is not None:
            log.info("lan_stopped")
        self._set_lan_status("off")

    async def _serve(self, server: Any, sock: socket.socket) -> None:
        self._loop = asyncio.get_running_loop()
        async def heartbeat() -> None:
            while True:
                try:
                    reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(BIND_HOST, self.port), 2)
                    writer.write(
                        b"GET /health HTTP/1.1\r\nHost: localhost\r\n"
                        b"Connection: close\r\n\r\n"
                    )
                    await writer.drain()
                    response = await asyncio.wait_for(reader.read(64), 2)
                    writer.close()
                    await writer.wait_closed()
                    if b" 200 " in response:
                        sd_notify("WATCHDOG=1")
                except (OSError, TimeoutError):
                    pass
                await asyncio.sleep(20)

        refresh_event = asyncio.Event()
        self._refresh_event = refresh_event

        async def refresh() -> None:
            while True:
                reader = self._active_proofreader
                if reader is not None:
                    try:
                        self._availability = await run(IO, lambda reader=reader: (
                            reader.availability if hasattr(reader, "availability") else
                            (reader.available, None)))
                    except Exception:
                        self._availability = (False, "disabled")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(refresh_event.wait(), 30)
                refresh_event.clear()

        self._refresh_task = asyncio.create_task(refresh())
        beat = asyncio.create_task(heartbeat())
        try:
            await server.serve(sockets=[sock])
        finally:
            beat.cancel()
            self._refresh_task.cancel()
            await asyncio.gather(beat, self._refresh_task, return_exceptions=True)
            self._loop = None

    def refresh_proofread(self) -> None:
        if self._loop is not None and self._refresh_event is not None:
            self._loop.call_soon_threadsafe(self._refresh_event.set)

    def stop(self) -> None:
        with self._lan_lock:
            self._stop_lan()
        server, thread, sock, backend = self._server, self._thread, self._sock, self._backend
        self._server = self._thread = self._sock = self._backend = None
        if backend is not None:
            backend.close()  # cancels waiting requests so shutdown is prompt
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=5)
            if thread.is_alive() and server is not None:
                server.force_exit = True
                thread.join(timeout=2)
        if sock is not None:
            sock.close()
        if self._active_proofreader is not None:
            closer = getattr(self._active_proofreader, "close", None)
            if closer is not None:
                threading.Thread(target=closer, daemon=True).start()
        shutdown_executors()
        self._engines.withdraw(Priority.REMOTE)
        if thread is not None:
            log.info("host_stopped")
