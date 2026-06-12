"""S3-1: cloud engines — request shapes, parsing, retries, errors, limits."""

import json

import httpx
import pytest

np = pytest.importorskip("numpy")

from viska.core.engines.cloud import CLOUD_ENGINES  # noqa: E402
from viska.core.engines.cloud.base import CloudError, to_wav_bytes  # noqa: E402
from viska.core.engines.cloud.compat import GroqEngine, OpenRouterEngine  # noqa: E402
from viska.core.engines.cloud.deepgram import DeepgramEngine  # noqa: E402
from viska.core.engines.cloud.gemini import GeminiEngine  # noqa: E402


def audio_1s() -> "np.ndarray":
    return np.zeros(16_000, dtype=np.float32)


def make_engine(cls, handler, **kwargs):
    engine = cls("test-key", transport=httpx.MockTransport(handler), **kwargs)
    engine.load()
    return engine


class TestWavEncoding:
    def test_pcm16_wav_header_and_size(self) -> None:
        wav = to_wav_bytes(audio_1s())
        assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
        assert len(wav) == 44 + 16_000 * 2  # header + 1 s of PCM16 @ 16 kHz


class TestOpenAICompatible:
    def test_request_shape_and_parse(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("Authorization")
            seen["body"] = request.read()
            return httpx.Response(200, json={"text": "hej världen"})

        engine = make_engine(GroqEngine, handler)
        result = engine.transcribe(audio_1s(), language="sv")
        assert result.text == "hej världen"
        assert seen["url"].endswith("/openai/v1/audio/transcriptions")
        assert seen["auth"] == "Bearer test-key"
        assert b"whisper-large-v3-turbo" in seen["body"]
        assert b'name="language"' in seen["body"]
        assert engine.last_usage is not None
        assert engine.last_usage.audio_ms == 1000
        assert engine.last_usage.provider == "groq"

    def test_auto_language_omitted(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = request.read()
            return httpx.Response(200, json={"text": "x"})

        make_engine(GroqEngine, handler).transcribe(audio_1s(), language="auto")
        assert b'name="language"' not in seen["body"]

    def test_openrouter_exact_cost_to_uusd(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"text": "hej", "usage": {"cost": 0.000123}}
            )

        engine = make_engine(OpenRouterEngine, handler)
        engine.transcribe(audio_1s())
        assert engine.last_usage.cost_uusd == 123

    def test_auth_error_has_key_hint(self) -> None:
        engine = make_engine(GroqEngine, lambda req: httpx.Response(401, json={}))
        with pytest.raises(CloudError) as excinfo:
            engine.transcribe(audio_1s())
        assert "API key" in excinfo.value.hint

    def test_retry_on_500_then_success(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(500)
            return httpx.Response(200, json={"text": "andra försöket"})

        engine = make_engine(GroqEngine, handler)
        assert engine.transcribe(audio_1s()).text == "andra försöket"
        assert calls["n"] == 2

    def test_upload_limit(self, monkeypatch) -> None:
        engine = make_engine(GroqEngine, lambda req: httpx.Response(200, json={}))
        monkeypatch.setattr(GroqEngine, "max_upload_bytes", 1000)
        with pytest.raises(CloudError) as excinfo:
            engine.transcribe(audio_1s())
        assert "limit" in str(excinfo.value)

    def test_connection_test(self) -> None:
        engine = make_engine(GroqEngine, lambda req: httpx.Response(200, json={"data": []}))
        ok, message = engine.test_connection()
        assert ok and "OK" in message


class TestDeepgram:
    def test_parse_and_auth_header(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json={
                "results": {"channels": [{"alternatives": [{"transcript": "hej"}]}]}
            })

        engine = make_engine(DeepgramEngine, handler)
        assert engine.transcribe(audio_1s(), language="sv").text == "hej"
        assert seen["auth"] == "Token test-key"
        assert seen["params"]["language"] == "sv"

    def test_auto_language_detects(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json={"results": {"channels": []}})

        make_engine(DeepgramEngine, handler).transcribe(audio_1s())
        assert seen["params"]["detect_language"] == "true"


class TestGemini:
    def test_inline_audio_and_token_usage(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["json"] = json.loads(request.read())
            seen["key"] = request.url.params.get("key")
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": "hej "}, {"text": "du"}]}}],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 5},
            })

        engine = make_engine(GeminiEngine, handler)
        result = engine.transcribe(audio_1s())
        assert result.text == "hej du"
        assert seen["key"] == "test-key"
        parts = seen["json"]["contents"][0]["parts"]
        assert parts[1]["inline_data"]["mime_type"] == "audio/wav"
        assert engine.last_usage.tokens_in == 50
        assert engine.last_usage.tokens_out == 5


def test_registry_covers_all_providers() -> None:
    assert set(CLOUD_ENGINES) == {
        "groq", "openai", "openrouter", "deepgram", "elevenlabs",
        "mistral", "xai", "gemini",
    }
