"""OpenAI-compatible chat proofreaders (OpenAI + OpenRouter), SSE streaming."""

from __future__ import annotations

import json

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadError,
    ProofreadProvider,
    ProofreadResult,
)


class OpenAICompatProofreader(ProofreadProvider):
    base_url = "https://api.openai.com/v1"

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": self._max_output_tokens(text),
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
        }
        pieces: list[str] = []
        tokens_in = tokens_out = 0
        cost_uusd: int | None = None
        with self.client.stream(
            "POST",
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._key}"},
            json=body,
        ) as response:
            if response.status_code >= 400:
                response.read()
                self._raise_for_status(response)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload_text = line[len("data:"):].strip()
                if payload_text == "[DONE]":
                    break
                try:
                    payload = json.loads(payload_text)
                except json.JSONDecodeError:
                    continue
                choices = payload.get("choices") or []
                if choices:
                    piece = (choices[0].get("delta") or {}).get("content") or ""
                    if piece:
                        pieces.append(piece)
                        if on_chunk is not None:
                            on_chunk("".join(pieces))
                usage = payload.get("usage")
                if usage:
                    tokens_in = int(usage.get("prompt_tokens") or 0)
                    tokens_out = int(usage.get("completion_tokens") or 0)
                    if usage.get("cost") is not None:  # OpenRouter exact cost
                        cost_uusd = round(float(usage["cost"]) * 1_000_000)
        result_text = "".join(pieces).strip()
        if not result_text:
            raise ProofreadError(f"{self.name}: empty response")
        return ProofreadResult(result_text, tokens_in, tokens_out, cost_uusd)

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


class OpenAIProofreader(OpenAICompatProofreader):
    id = "openai"
    name = "OpenAI"
    base_url = "https://api.openai.com/v1"
    default_model = "gpt-5.4-nano"


class OpenRouterProofreader(OpenAICompatProofreader):
    id = "openrouter"
    name = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1"
    default_model = "google/gemma-3-12b-it"
