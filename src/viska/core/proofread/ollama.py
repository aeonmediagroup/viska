"""Ollama — the local, free proofreading default (gemma3) plus Ollama Cloud.

Streams JSONL from /api/chat; the final chunk carries token counts.
The local provider talks to localhost only, no API key, no network.
Ollama Cloud (DeepSeek V4.1 Flash by default) is the recommended
zero-retention cloud path — same wire protocol, an Authorization header
and ``think: false`` to skip reasoning latency.
"""

from __future__ import annotations

import json

import httpx

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadError,
    ProofreadProvider,
    ProofreadResult,
)

DEFAULT_BASE_URL = "http://localhost:11434"
OLLAMA_CLOUD_BASE_URL = "https://ollama.com"


class OllamaProofreader(ProofreadProvider):
    id = "ollama"
    name = "Ollama (local)"
    default_model = "gemma3"
    requires_key = False

    def __init__(self, api_key: str = "", model: str | None = None, transport=None,
                 base_url: str = DEFAULT_BASE_URL) -> None:
        super().__init__(api_key, model, transport)
        self.base_url = base_url

    def _headers(self) -> dict[str, str]:
        return {}

    def _extra_body(self) -> dict[str, object]:
        return {}

    def _unreachable_error(self, exc: Exception) -> ProofreadError:
        return ProofreadError(
            f"Ollama unreachable: {exc}",
            hint="Is Ollama running? Install from ollama.com and run "
            f"`ollama pull {self.model}`.",
        )

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        body: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            "stream": True,
            "options": {"temperature": 0},
            **self._extra_body(),
        }
        pieces: list[str] = []
        tokens_in = tokens_out = 0
        try:
            with self.client.stream(
                "POST", f"{self.base_url}/api/chat", json=body, headers=self._headers()
            ) as response:
                if response.status_code >= 400:
                    response.read()
                self._raise_for_status(response)
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise ProofreadError(str(chunk["error"]))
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
            raise self._unreachable_error(exc) from exc
        result_text = "".join(pieces).strip()
        if not result_text:
            raise ProofreadError(f"{self.name}: empty response")
        return ProofreadResult(
            result_text, tokens_in=tokens_in, tokens_out=tokens_out
        )

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(f"{self.base_url}/api/tags", headers=self._headers())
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


class OllamaCloudProofreader(OllamaProofreader):
    """The recommended zero-data-retention cloud provider (docs/RESEARCH.md)."""

    id = "ollama-cloud"
    name = "Ollama Cloud"
    default_model = "deepseek-v4.1-flash:1017"
    requires_key = True

    def __init__(self, api_key: str = "", model: str | None = None, transport=None,
                 base_url: str = OLLAMA_CLOUD_BASE_URL) -> None:
        super().__init__(api_key, model, transport, base_url=base_url)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"}

    def _extra_body(self) -> dict[str, object]:
        # Disables reasoning: proofreading needs speed, not a chain of thought.
        return {"think": False}

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code == 404:
            raise ProofreadError(
                f"{self.name}: HTTP 404: {response.text[:200]}",
                hint="Check the model name; the list is at ollama.com/search?c=cloud.",
            )
        super()._raise_for_status(response)

    def _unreachable_error(self, exc: Exception) -> ProofreadError:
        return ProofreadError(
            f"Ollama Cloud unreachable: {exc}",
            hint="Check your internet connection and your API key and "
            "subscription at ollama.com.",
        )

    def test_connection(self) -> tuple[bool, str]:
        try:
            response = self.client.get(f"{self.base_url}/api/tags", headers=self._headers())
            self._raise_for_status(response)
            names = {m.get("name", "").split(":")[0] for m in response.json().get("models", [])}
            target = self.model.split(":")[0]
            if target in names:
                return True, f"{self.name}: OK ({self.model} available)"
            return True, (
                f"{self.name}: the key works, but {self.model} was not listed — "
                "check the model name at ollama.com/search?c=cloud."
            )
        except Exception as exc:
            return False, str(exc)
