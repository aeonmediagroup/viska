"""Ollama — the local, free proofreading default (gemma3).

Streams JSONL from /api/chat; the final chunk carries token counts.
No API key, no network beyond localhost.
"""

from __future__ import annotations

import json

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadError,
    ProofreadProvider,
    ProofreadResult,
)

DEFAULT_BASE_URL = "http://localhost:11434"


class OllamaProofreader(ProofreadProvider):
    id = "ollama"
    name = "Ollama (local)"
    default_model = "gemma3"
    requires_key = False

    def __init__(self, api_key: str = "", model: str | None = None, transport=None,
                 base_url: str = DEFAULT_BASE_URL) -> None:
        super().__init__(api_key, model, transport)
        self.base_url = base_url

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            "stream": True,
            "options": {"temperature": 0},
        }
        pieces: list[str] = []
        tokens_in = tokens_out = 0
        try:
            with self.client.stream(
                "POST", f"{self.base_url}/api/chat", json=body
            ) as response:
                self._raise_for_status(response)
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    piece = (chunk.get("message") or {}).get("content", "")
                    if piece:
                        pieces.append(piece)
                        if on_chunk is not None:
                            on_chunk("".join(pieces))
                    if chunk.get("done"):
                        tokens_in = int(chunk.get("prompt_eval_count") or 0)
                        tokens_out = int(chunk.get("eval_count") or 0)
        except ProofreadError:
            raise
        except Exception as exc:
            raise ProofreadError(
                f"Ollama unreachable: {exc}",
                hint="Is Ollama running? Install from ollama.com and run "
                f"`ollama pull {self.model}`.",
            ) from exc
        result_text = "".join(pieces).strip()
        if not result_text:
            raise ProofreadError(f"{self.name}: empty response")
        return ProofreadResult(
            result_text, tokens_in=tokens_in, tokens_out=tokens_out
        )

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(f"{self.base_url}/api/tags")
            self._raise_for_status(response)
            models = [m.get("name", "") for m in response.json().get("models", [])]
            if any(name.startswith(self.model) for name in models):
                return True, f"{self.name}: OK ({self.model} available)"
            return True, (
                f"{self.name}: running, but {self.model} is not pulled — "
                f"run `ollama pull {self.model}`"
            )
        except Exception as exc:
            return False, str(exc)
