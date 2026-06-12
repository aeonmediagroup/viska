"""OpenAI-compatible engines: one code path, base-URL swap (S3-1).

OpenRouter is special: it returns `usage.cost` in USD on every response,
which we convert to integer µUSD for exact accounting (D5).
"""

from __future__ import annotations

from viska.core.engines.cloud.base import CloudSTTEngine, RequestOutcome


class OpenAICompatibleEngine(CloudSTTEngine):
    base_url = "https://api.openai.com/v1"

    def _request(self, wav: bytes, language: str | None) -> RequestOutcome:
        data = {"model": self.model, "response_format": "json"}
        if language:
            data["language"] = language
        response = self.client.post(
            f"{self.base_url}/audio/transcriptions",
            headers={"Authorization": f"Bearer {self._key}"},
            files={"file": ("audio.wav", wav, "audio/wav")},
            data=data,
        )
        self._raise_for_status(response)
        payload = response.json()
        usage = payload.get("usage") or {}
        cost = usage.get("cost")
        return RequestOutcome(
            text=str(payload.get("text", "")),
            tokens_in=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            tokens_out=int(
                usage.get("output_tokens") or usage.get("completion_tokens") or 0
            ),
            cost_uusd=round(float(cost) * 1_000_000) if cost is not None else None,
        )

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/models",
                headers={"Authorization": f"Bearer {self._key}"},
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)


class OpenAIEngine(OpenAICompatibleEngine):
    id = "openai"
    provider = "openai"
    name = "OpenAI"
    base_url = "https://api.openai.com/v1"
    default_model = "gpt-4o-mini-transcribe"


class GroqEngine(OpenAICompatibleEngine):
    id = "groq"
    provider = "groq"
    name = "Groq"
    base_url = "https://api.groq.com/openai/v1"
    default_model = "whisper-large-v3-turbo"


class OpenRouterEngine(OpenAICompatibleEngine):
    id = "openrouter"
    provider = "openrouter"
    name = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1"
    default_model = "openai/gpt-4o-mini-transcribe"
