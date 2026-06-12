"""Shared cloud STT plumbing: WAV encoding, retries, limits, usage capture.

Engines receive their API key from the framework (which reads the
keyring) — keys never touch config files or logs. Requests retry on
transport errors and 5xx with exponential backoff; 4xx fail immediately
with a user-facing hint.
"""

from __future__ import annotations

import io
import time
import wave
from dataclasses import dataclass

import httpx
import numpy as np

from viska.core.engines.base import (
    EngineNotLoaded,
    Segment,
    SegmentCallback,
    STTEngine,
    TranscribeResult,
)

DEFAULT_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
MAX_RETRIES = 2
BACKOFF_BASE_S = 0.5


class CloudError(RuntimeError):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class _Retryable(Exception):
    pass


@dataclass(frozen=True)
class CloudUsage:
    provider: str
    model: str
    audio_ms: int
    tokens_in: int = 0
    tokens_out: int = 0
    cost_uusd: int | None = None  # exact cost when the provider reports it (OpenRouter)


@dataclass(frozen=True)
class RequestOutcome:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_uusd: int | None = None


def to_wav_bytes(audio: np.ndarray, rate: int = 16_000) -> bytes:
    """16 kHz mono float32 → PCM16 WAV bytes."""
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())
    return buf.getvalue()


class CloudSTTEngine(STTEngine):
    provider: str = "cloud"
    default_model: str = ""
    max_upload_bytes: int = 25 * 1024 * 1024  # the common provider ceiling

    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._key = api_key
        self.model = model or self.default_model
        self._transport = transport
        self._client: httpx.Client | None = None
        self.last_usage: CloudUsage | None = None

    @property
    def is_loaded(self) -> bool:
        return self._client is not None

    def load(self) -> None:
        if self._client is None:
            self._client = httpx.Client(timeout=DEFAULT_TIMEOUT, transport=self._transport)

    def unload(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            raise EngineNotLoaded("call load() first")
        return self._client

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        if self._client is None:
            raise EngineNotLoaded("call load() first")
        wav = to_wav_bytes(audio)
        if len(wav) > self.max_upload_bytes:
            raise CloudError(
                f"recording is {len(wav) // (1024 * 1024)} MB — over the "
                f"{self.max_upload_bytes // (1024 * 1024)} MB upload limit",
                hint="Dictate shorter takes, or use a local model.",
            )
        lang = None if language in (None, "", "auto") else language
        outcome = self._with_retries(wav, lang)
        audio_ms = int(audio.size / 16)
        segment = Segment(outcome.text.strip(), 0, audio_ms)
        if on_segment is not None and segment.text:
            on_segment(segment)
        self.last_usage = CloudUsage(
            provider=self.provider,
            model=self.model,
            audio_ms=audio_ms,
            tokens_in=outcome.tokens_in,
            tokens_out=outcome.tokens_out,
            cost_uusd=outcome.cost_uusd,
        )
        return TranscribeResult(segments=[segment], language=lang)

    def _with_retries(self, wav: bytes, language: str | None) -> RequestOutcome:
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                return self._request(wav, language)
            except (_Retryable, httpx.TransportError) as exc:
                last_error = exc
                if attempt < MAX_RETRIES:
                    time.sleep(BACKOFF_BASE_S * 2**attempt)
        raise CloudError(
            f"{self.name}: request kept failing ({last_error})",
            hint="Check your network connection and the provider status page.",
        )

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        if response.status_code in (401, 403):
            raise CloudError(
                f"{self.name}: authentication failed (HTTP {response.status_code})",
                hint="Check the API key under Cloud providers.",
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise _Retryable(f"HTTP {response.status_code}")
        raise CloudError(
            f"{self.name}: HTTP {response.status_code}: {response.text[:200]}"
        )

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        raise NotImplementedError

    def test_connection(self) -> tuple[bool, str]:
        """Cheap authenticated call; (ok, human-readable message)."""
        raise NotImplementedError
