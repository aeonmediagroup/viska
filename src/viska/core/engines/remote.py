"""Client for a Viska host: a machine with a strong GPU serving its Whisper engines.

This is a distinct engine kind, not a cloud provider. The host is the user's
own machine on a private network (Tailscale), so nothing is counted as cloud
use: no cloud badge and no usage or cost recording. The host picks its model
per language itself; the client always sends the language and never a model.

A host on the local network is reached over HTTPS and identified by a pin (the SHA-256
of its self-signed certificate, from the pairing link): see ``hostclient``. A changed
certificate is the error kind ``pin_mismatch``, a host that does not answer on the
local network ``lan_timeout``.

Protocol: docs of the voice project (PROTOCOL.md) — OpenAI-compatible
POST /v1/audio/transcriptions, unauthenticated GET /health, optional
authenticated GET /v1/models, Bearer token. The token is passed in by the
caller (read from the keyring); it is never logged. Neither is audio or text.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
import numpy as np
import websocket
from PySide6.QtCore import QCoreApplication

from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    SegmentCallback,
    STTEngine,
    TranscribeResult,
)
from viska.core.engines.cloud.base import to_wav_bytes
from viska.core.hostclient import (
    find_pin_mismatch,
    host_http_client,
    host_prompt_limit,
    host_ws_connect,
)
from viska.core.settings import ACTIVE_LANGUAGES

log = logging.getLogger("viska.remote")

REMOTE_HOST_ENGINE_ID = "remote-host"
PIN_MISMATCH = "pin_mismatch"  # RemoteHostError.kind: the host's certificate is not the pinned one
LAN_TIMEOUT = "lan_timeout"  # RemoteHostError.kind: a pinned host does not answer in time
MAX_AUDIO_SECONDS = 600  # the host's limit (10 minutes)
# Warning for a recording whose own prompt the host would not take.
PROMPT_NOT_SENT = "client_prompt_unsupported"
_RATE = 16_000
CONNECT_TIMEOUT_S = 3.0
# The progressive websocket needs a TLS handshake too (slower over Tailscale), so it gets
# a little more than a plain HTTP connect; the result timeout applies only once connected.
STREAM_CONNECT_TIMEOUT_S = 5.0
HEALTH_TIMEOUT = httpx.Timeout(5.0, connect=CONNECT_TIMEOUT_S)
# Ten minutes of audio may take ten minutes to transcribe, plus 120 s of proofreading.
RESULT_TIMEOUT_S = 750.0
REQUEST_TIMEOUT = httpx.Timeout(RESULT_TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
# Errors of a keep-alive connection the host closed while it sat in our pool.
_STALE_CONNECTION_ERRORS = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError)
# A stale pooled connection fails within moments; a later failure is a broken link.
STALE_RETRY_WINDOW_S = 2.0


def served_languages(payload: object) -> tuple[set[str], dict[str, str]] | None:
    """Parse languages and effective model ids advertised by a host."""
    if not isinstance(payload, dict) or not isinstance(payload.get("effective"), dict):
        return None
    rows = payload.get("models")
    models = {
        row["id"]: row for row in rows
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    } if isinstance(rows, list) else {}
    served: set[str] = set()
    mapping: dict[str, str] = {}
    for lang, model_id in payload["effective"].items():
        if not isinstance(lang, str) or not lang or not isinstance(model_id, str) or not model_id:
            continue
        if lang == "auto":
            languages = models.get(model_id, {}).get("languages", [])
            if isinstance(languages, list) and "multi" in languages:
                served.update(ACTIVE_LANGUAGES)
                served.add("auto")
                mapping["auto"] = model_id
        else:
            served.add(lang)
            mapping[lang] = model_id
    return served, mapping


class RemoteHostError(EngineUnavailable):
    """The host could not serve the request.

    ``kind`` is one of config, unreachable, auth, not_ready, too_long, pin_mismatch,
    lan_timeout, error.
    """

    def __init__(self, message: str, hint: str = "", kind: str = "error") -> None:
        super().__init__(message, hint)
        self.kind = kind


class RemoteHostEngine(STTEngine):
    id = REMOTE_HOST_ENGINE_ID
    name = "Viska host"

    def __init__(
        self,
        url: str,
        token: str,
        proofread: bool = False,
        transport: httpx.BaseTransport | None = None,
        prompt: str = "",
        progressive: bool = False,
        pin: str | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._pin = pin or None
        self.last_error_kind = ""  # kind of the failure behind the last False test_connection
        self._token = token
        self._proofread = proofread
        self._transport = transport
        self._prompt = prompt
        self._progressive = progressive
        self._client: httpx.Client | None = None
        self.health: dict[str, Any] = {}
        self.last_proofread_warning: str | None = None
        self._prompt_wanted = False
        self._prompt_sent = False

    @property
    def is_loaded(self) -> bool:
        return self._client is not None

    @property
    def pinned(self) -> bool:
        return self._pin is not None

    def _new_client(self) -> httpx.Client:
        try:
            return host_http_client(
                self._url, self._token, self._pin, REQUEST_TIMEOUT, transport=self._transport
            )
        except ValueError as exc:  # a pin without an https address, or a malformed pin
            raise RemoteHostError(
                "the pinned host address is not valid",
                hint=QCoreApplication.translate("RemoteHostEngine", "Check the host address."),
                kind="config",
            ) from exc

    def _pin_error(self) -> RemoteHostError:
        return RemoteHostError(
            "the host certificate does not match the pin",
            hint=QCoreApplication.translate(
                "RemoteHostEngine",
                "This host's certificate has changed. Scan its QR code again.",
            ),
            kind=PIN_MISMATCH,
        )

    def _lan_timeout_error(self) -> RemoteHostError:
        return RemoteHostError(
            "the host does not answer on the local network",
            hint=QCoreApplication.translate(
                "RemoteHostEngine",
                "The host does not answer on the local network. Check that both computers "
                "are on the same network and that the host's firewall allows port 8766.",
            ),
            kind=LAN_TIMEOUT,
        )

    def _transport_error(self, exc: BaseException) -> RemoteHostError | None:
        """The pin errors behind a transport failure (httpx or websocket), else None."""
        if find_pin_mismatch(exc) is not None:
            return self._pin_error()
        if self._pin and isinstance(
            exc, (httpx.TimeoutException, TimeoutError, websocket.WebSocketTimeoutException)
        ):
            return self._lan_timeout_error()
        return None

    def load(self) -> None:
        """Create the client and check /health (short timeout)."""
        if self._client is not None:
            return
        client = self._new_client()
        try:
            self.health = self._check_health(client)
        except BaseException:
            client.close()
            raise
        self._client = client

    def unload(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # -- requests ---------------------------------------------------------

    def _send(self, client: httpx.Client, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            started = time.monotonic()
            try:
                response = client.request(method, path, **kwargs)
            except _STALE_CONNECTION_ERRORS as exc:
                # A pooled keep-alive connection the host closed just as we reused it fails
                # like this at once, before any answer arrives. Retry exactly once on a fresh
                # connection. That is safe for the audio POST too: the host never answered,
                # so nothing was returned twice. A link that broke during a long request is
                # not retried (that would double the wait), nor are timeouts or HTTP answers.
                if time.monotonic() - started > STALE_RETRY_WINDOW_S:
                    raise
                log.info("remote_host_stale_connection type=%s", type(exc).__name__)
                response = client.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            log.info("remote_host_transport_error type=%s", type(exc).__name__)
            pin_error = self._transport_error(exc)
            if pin_error is not None:
                raise pin_error from exc
            raise RemoteHostError(
                "the Viska host is unreachable",
                hint=self._lan_timeout_error().hint if self._pin else QCoreApplication.translate(
                    "RemoteHostEngine",
                    "Is Tailscale connected? Check that the host is on and the address is right.",
                ),
                kind="unreachable",
            ) from exc
        return response

    def _raise_for_status(self, response: httpx.Response) -> None:
        code = response.status_code
        if code < 400:
            return
        log.info("remote_host_http_error status=%d", code)
        if code in (401, 403):
            raise RemoteHostError(
                "the host rejected the token",
                hint=QCoreApplication.translate(
                    "RemoteHostEngine", "Check the token under Remote GPU settings."
                ),
                kind="auth",
            )
        if code == 503:
            raise RemoteHostError(
                "the host is not ready",
                hint=QCoreApplication.translate(
                    "RemoteHostEngine",
                    "The host is still loading its model. Try again in a moment.",
                ),
                kind="not_ready",
            )
        if code == 413:
            raise RemoteHostError(
                "the recording is too long for the host",
                hint=QCoreApplication.translate(
                    "RemoteHostEngine", "The host accepts recordings up to 10 minutes."
                ),
                kind="too_long",
            )
        raise RemoteHostError(f"the host answered HTTP {code}", kind="error")

    def _check_health(self, client: httpx.Client) -> dict[str, Any]:
        response = self._send(client, "GET", "/health", timeout=HEALTH_TIMEOUT)
        self._raise_for_status(response)
        try:
            health = response.json()
        except ValueError:
            health = None
        if not isinstance(health, dict):
            raise RemoteHostError(
                "the address does not answer like a Viska host",
                hint=QCoreApplication.translate("RemoteHostEngine", "Check the host address."),
                kind="error",
            )
        if not health.get("ready", False):
            raise RemoteHostError(
                "the host is not ready",
                hint=QCoreApplication.translate(
                    "RemoteHostEngine",
                    "The host is still loading its model. Try again in a moment.",
                ),
                kind="not_ready",
            )
        return health

    def _record_proofread_result(self, payload: dict[str, Any], requested: bool) -> None:
        warning = payload.get("warning")
        # Only an explicit "not applied" counts: older hosts omit the field.
        if requested and payload.get("proofread_applied") is False:
            self.last_proofread_warning = (
                warning if isinstance(warning, str) and warning else "proofread_unavailable"
            )
        elif requested and self._prompt_wanted and (
            not self._prompt_sent
            # Hosts name the prompt they used; anything but "client" ignored ours.
            or payload.get("prompt_source") not in (None, "client")
        ):
            # The host proofread with its own prompt. Ordinary proofreading does
            # not care; a recording that needed this prompt (translation) does.
            self.last_proofread_warning = PROMPT_NOT_SENT

    def _note_prompt(self, requested: bool, custom_prompt: str) -> bool:
        """Whether the client prompt goes along; remembered for the result."""
        self._prompt_wanted = requested and bool(custom_prompt.strip())
        too_long = len(custom_prompt) > host_prompt_limit(self.health)
        if self._prompt_wanted and too_long:
            # A host answers bad_request to a prompt over its limit, which would lose the
            # whole dictation. Send none: the host proofreads with its own prompt instead.
            log.info(
                "client_prompt_too_long chars=%d limit=%d",
                len(custom_prompt), host_prompt_limit(self.health),
            )
        self._prompt_sent = (
            self._prompt_wanted
            and not too_long
            and "client_prompt" in self.health.get("features", ())
        )
        return self._prompt_sent

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
        *,
        proofread: bool | None = None,
        prompt: str | None = None,
    ) -> TranscribeResult:
        self.last_proofread_warning = None
        requested = self._proofread if proofread is None else proofread
        custom_prompt = self._prompt if prompt is None else prompt
        if self._client is None:
            raise EngineNotLoaded("call load() first")
        if audio.size > MAX_AUDIO_SECONDS * _RATE:
            raise RemoteHostError(
                "the recording is too long for the host",
                hint=QCoreApplication.translate(
                    "RemoteHostEngine", "The host accepts recordings up to 10 minutes."
                ),
                kind="too_long",
            )
        # The language is always sent so that the host picks its model for it.
        lang = "auto" if language in (None, "") else language
        data = {"language": lang, "response_format": "json"}
        send_prompt = self._note_prompt(requested, custom_prompt)
        if requested:
            data["proofread"] = "intuitive"
            if send_prompt:
                data["prompt"] = custom_prompt
        response = self._send(
            self._client,
            "POST",
            "/v1/audio/transcriptions",
            files={"file": ("audio.wav", to_wav_bytes(audio), "audio/wav")},
            data=data,
        )
        self._raise_for_status(response)
        try:
            payload = response.json()
            text = str(payload.get("text", ""))
            self._record_proofread_result(payload, requested)
        except (ValueError, AttributeError) as exc:
            raise RemoteHostError("the host sent an unreadable answer", kind="error") from exc
        segment = Segment(text.strip(), 0, int(audio.size / 16))
        if on_segment is not None and segment.text:
            on_segment(segment)
        return TranscribeResult(
            segments=[segment],
            language=None if lang == "auto" else lang,
            final_text=segment.text,
        )

    def open_stream(self, on_partial: Any = None, language: str = "auto", *,
                    proofread: bool | None = None, prompt: str | None = None) -> Any:
        """Open an opted-in progressive session; caller owns its lifecycle.

        ``language`` must be the language of the recording: the host throws its
        progressive results away when ``end`` names another language than ``start``.
        """
        self.last_proofread_warning = None
        requested = self._proofread if proofread is None else proofread
        custom_prompt = self._prompt if prompt is None else prompt
        if not self._progressive or "progressive" not in self.health.get("features", ()):
            return None
        address = self._url.replace("https://", "wss://", 1).replace(
            "http://", "ws://", 1) + "/v1/dictate"
        try:
            # Connect (and handshake) under a short timeout so a dropped link fails fast,
            # then allow the long result timeout on the open socket.
            socket = host_ws_connect(address, self._token, self._pin, STREAM_CONNECT_TIMEOUT_S)
            socket.settimeout(RESULT_TIMEOUT_S)
        except (OSError, websocket.WebSocketException) as exc:
            pin_error = self._transport_error(exc)
            if pin_error is not None:
                raise pin_error from exc
            raise
        start: dict[str, Any] = {"type": "start", "lang": language or "auto",
                                 "sample_rate": _RATE,
                                 "proofread": "intuitive" if requested else "off",
                                 "progressive": True}
        if self._note_prompt(requested, custom_prompt):
            start["prompt"] = custom_prompt
        socket.send(json.dumps(start))
        return RemoteStream(socket, on_partial, self, requested)

    def fetch_languages(self) -> tuple[set[str], dict[str, str]] | None:
        """Fetch the host's effective languages, or None for an older host."""
        client = self._client or self._new_client()
        try:
            response = self._send(client, "GET", "/v1/models", timeout=HEALTH_TIMEOUT)
            if response.status_code == 404:
                return None
            self._raise_for_status(response)
            return served_languages(response.json())
        finally:
            if client is not self._client:
                client.close()

    # -- connection test --------------------------------------------------

    def test_connection(self) -> tuple[bool, str]:
        """Reach the host and verify the token; (ok, human-readable message)."""
        client = self._client or self._new_client()
        try:
            started = time.perf_counter()
            response = self._send(client, "GET", "/health", timeout=HEALTH_TIMEOUT)
            rtt_ms = round((time.perf_counter() - started) * 1000)
            self._raise_for_status(response)
            try:
                health = response.json()
            except ValueError:
                health = None
            if isinstance(health, dict):
                self.health = health
            if not isinstance(health, dict):
                raise RemoteHostError(
                    "the address does not answer like a Viska host",
                    hint=QCoreApplication.translate("RemoteHostEngine", "Check the host address."),
                    kind="error",
                )
            loaded, effective = self._verify_token(client)
            message = QCoreApplication.translate("RemoteHostEngine", "Connected — %1 ms").replace(
                "%1", str(rtt_ms)
            )
            model, device = health.get("model"), health.get("device")
            if model:
                info = f"{model} ({device})" if device else str(model)
                message += "\n" + QCoreApplication.translate(
                    "RemoteHostEngine", "Host model: %1"
                ).replace("%1", info)
            if effective:
                message += "\n" + QCoreApplication.translate(
                    "RemoteHostEngine", "Models per language: %1"
                ).replace("%1", ", ".join(f"{lang}: {name}" for lang, name in effective.items()))
            if loaded:
                message += "\n" + QCoreApplication.translate(
                    "RemoteHostEngine", "Loaded: %1"
                ).replace("%1", ", ".join(loaded))
            if not health.get("ready", False):
                message += "\n" + QCoreApplication.translate(
                    "RemoteHostEngine", "the host is still loading its model"
                )
            return True, message
        except RemoteHostError as exc:
            self.last_error_kind = exc.kind
            if exc.kind in (PIN_MISMATCH, LAN_TIMEOUT):
                return False, exc.hint  # the hint is the whole message for these
            return False, f"{exc} — {exc.hint}" if exc.hint else str(exc)
        finally:
            if client is not self._client:
                client.close()

    def _verify_token(self, client: httpx.Client) -> tuple[list[str], dict[str, str]]:
        """Check the token; returns the loaded model names and the model per language
        (``effective``) when /v1/models exists.

        /health needs no token, so without /v1/models (404) a tiny silent
        transcription proves that the token is accepted.
        """
        response = self._send(client, "GET", "/v1/models", timeout=HEALTH_TIMEOUT)
        if response.status_code == 404:
            silence = to_wav_bytes(np.zeros(1600, np.float32))
            probe = self._send(
                client,
                "POST",
                "/v1/audio/transcriptions",
                files={"file": ("audio.wav", silence, "audio/wav")},
                data={"language": "auto", "response_format": "json"},
            )
            if probe.status_code in (401, 403):
                self._raise_for_status(probe)
            return [], {}
        self._raise_for_status(response)
        return _loaded_models(response), _effective_models(response)


def _loaded_models(response: httpx.Response) -> list[str]:
    """Names of the loaded models from a tolerant read of GET /v1/models."""
    try:
        payload = response.json()
    except ValueError:
        return []
    entries = payload.get("data") or payload.get("models") if isinstance(payload, dict) else payload
    names: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("loaded"):
            name = entry.get("id") or entry.get("name")
            if name:
                names.append(str(name))
    return names


def _effective_models(response: httpx.Response) -> dict[str, str]:
    """Language to model id from the host's ``effective`` mapping (``auto`` left out)."""
    try:
        payload = response.json()
    except ValueError:
        return {}
    effective = payload.get("effective") if isinstance(payload, dict) else None
    if not isinstance(effective, dict):
        return {}
    return {
        str(lang): str(name)
        for lang, name in effective.items()
        if lang != "auto" and isinstance(name, str) and name
    }


class RemoteStream:
    """Single-owner websocket stream; receive on the worker only."""

    def __init__(self, socket: Any, on_partial: Any,
                 engine: RemoteHostEngine | None = None, proofread: bool = False) -> None:
        self.socket = socket
        self.on_partial = on_partial
        self.engine = engine
        self.proofread = proofread

    def feed(self, audio: np.ndarray) -> None:
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
        self.socket.send(pcm, opcode=websocket.ABNF.OPCODE_BINARY)

    def finish(self, language: str) -> str:
        self.socket.settimeout(RESULT_TIMEOUT_S)
        self.socket.send(json.dumps({"type": "end", "lang": language or "auto"}))
        try:
            while True:
                message = self._receive()
                if message.get("type") == "partial":
                    if self.on_partial is not None:
                        self.on_partial(str(message.get("text", "")))
                elif message.get("type") == "result":
                    if self.engine is not None:
                        self.engine._record_proofread_result(message, self.proofread)
                    return str(message.get("text", ""))
                elif message.get("type") == "error":
                    raise RemoteHostError("the host could not transcribe", kind="error")
        finally:
            self.socket.close()

    def poll(self, timeout: float = .01) -> None:
        self.socket.settimeout(timeout)
        try:
            message = self._receive()
        except TimeoutError:
            return
        if message.get("type") == "partial" and self.on_partial is not None:
            self.on_partial(str(message.get("text", "")))
        elif message.get("type") == "error":
            raise RemoteHostError("the host could not transcribe", kind="error")

    def _receive(self) -> dict[str, Any]:
        try:
            raw = self.socket.recv()
        except websocket.WebSocketTimeoutException as exc:
            raise TimeoutError from exc
        if not raw:
            raise RemoteHostError("the host disconnected", kind="unreachable")
        message = json.loads(raw)
        return message if isinstance(message, dict) else {}

    def cancel(self) -> None:
        try:
            self.socket.send('{"type":"cancel"}')
        finally:
            self.socket.close()
