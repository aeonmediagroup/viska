"""Anthropic Claude proofreader (claude-haiku-4-5), SSE streaming."""

from __future__ import annotations

import json

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadProvider,
    ProofreadResult,
)

API_VERSION = "2023-06-01"


class AnthropicProofreader(ProofreadProvider):
    id = "anthropic"
    name = "Anthropic"
    base_url = "https://api.anthropic.com"
    default_model = "claude-haiku-4-5"

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._key, "anthropic-version": API_VERSION}

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        body = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": 0,
            "stream": True,
            "system": system,
            "messages": [{"role": "user", "content": text}],
        }
        pieces: list[str] = []
        tokens_in = tokens_out = 0
        with self.client.stream(
            "POST", f"{self.base_url}/v1/messages", headers=self._headers(), json=body
        ) as response:
            if response.status_code >= 400:
                response.read()
                self._raise_for_status(response)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    payload = json.loads(line[len("data:"):].strip())
                except json.JSONDecodeError:
                    continue
                kind = payload.get("type", "")
                if kind == "content_block_delta":
                    piece = (payload.get("delta") or {}).get("text") or ""
                    if piece:
                        pieces.append(piece)
                        if on_chunk is not None:
                            on_chunk("".join(pieces))
                elif kind == "message_start":
                    usage = (payload.get("message") or {}).get("usage") or {}
                    tokens_in = int(usage.get("input_tokens") or 0)
                elif kind == "message_delta":
                    usage = payload.get("usage") or {}
                    tokens_out = int(usage.get("output_tokens") or 0)
        return ProofreadResult("".join(pieces).strip(), tokens_in, tokens_out)

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(
                f"{self.base_url}/v1/models", headers=self._headers()
            )
            self._raise_for_status(response)
            return True, f"{self.name}: OK"
        except Exception as exc:
            return False, str(exc)
