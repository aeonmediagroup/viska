"""Ollama — the local, free proofreading default (gemma3) plus Ollama Cloud.

Streams JSONL from /api/chat; the final chunk carries token counts.
The local provider talks to localhost only, no API key, no network.
Ollama Cloud (DeepSeek V4.1 Flash by default) is the recommended
zero-retention cloud path — same wire protocol, an Authorization header
and ``think: false`` to skip reasoning latency.
"""

from __future__ import annotations

import json
import threading
import time

import httpx

from viska.core.proofread.base import (
    ChunkCallback,
    ProofreadError,
    ProofreadProvider,
    ProofreadResult,
    incomplete_answer_error,
)

DEFAULT_BASE_URL = "http://localhost:11434"
OLLAMA_CLOUD_BASE_URL = "https://ollama.com"
_TAG_CACHE: dict[str, tuple[float, list[str]]] = {}
_TAG_LOCK = threading.Lock()

# Ollama Cloud answers in about a second; 30 s of silence means the request is lost.
CLOUD_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
# Failures that say nothing about the key or the text: worth one more try.
_RETRYABLE = (
    httpx.ReadTimeout,
    httpx.ConnectTimeout,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
)


def pick_local_model(installed: list[str]) -> str:
    """Select the best installed local model without choosing the small e2b variant."""
    names = set(installed)
    for name in ("gemma4:e4b", "gemma4:12b"):
        if name in names:
            return name
    other = sorted(name for name in names if name.startswith("gemma4:")
                   and name != "gemma4:e2b")
    if other:
        return other[0]
    for name in ("gemma3:12b", "gemma3:4b", "gemma3", "gemma3:latest"):
        if name in names:
            return name
    return "gemma4:e4b"


class OllamaProofreader(ProofreadProvider):
    id = "ollama"
    name = "Ollama (local)"
    default_model = "gemma4:e4b"
    requires_key = False
    # Extra attempts after a transient failure before any text has streamed.
    max_retries = 0
    # Apply ``timeout`` per request, so a client whose default was changed (the
    # host shares one client) cannot loosen it.
    _pin_timeout = False

    def __init__(self, api_key: str = "", model: str | None = None, transport=None,
                 base_url: str = DEFAULT_BASE_URL) -> None:
        super().__init__(api_key, model, transport)
        self.base_url = base_url
        self._auto_model = not model

    def _select_model(self) -> None:
        if not self._auto_model:
            return
        now = time.monotonic()
        with _TAG_LOCK:
            cached = _TAG_CACHE.get(self.base_url)
        if cached is None or now >= cached[0]:
            try:
                response = self.client.get(f"{self.base_url}/api/tags", timeout=2.0)
                response.raise_for_status()
                names = [entry["name"] for entry in response.json()["models"]
                         if isinstance(entry, dict) and isinstance(entry.get("name"), str)]
                lifetime = 600.0
            except Exception:
                # Ollama may simply not be up yet: ask again soon.
                names, lifetime = [], 30.0
            with _TAG_LOCK:
                _TAG_CACHE[self.base_url] = (now + lifetime, names)
        else:
            names = cached[1]
        self.model = pick_local_model(names)

    def _headers(self) -> dict[str, str]:
        return {}

    def _extra_body(self) -> dict[str, object]:
        return {"think": False}

    def _unreachable_error(self, exc: Exception) -> ProofreadError:
        return ProofreadError(
            f"Ollama unreachable: {exc}",
            hint="Is Ollama running? Install from ollama.com and run "
            f"`ollama pull {self.model}`.",
        )

    def _no_answer_hint(self) -> str:
        return "Check that Ollama is running and the model is loaded."

    def _classify_error(self, exc: Exception) -> ProofreadError:
        """Say what actually went wrong: silence is not the same as unreachable."""
        if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
            return ProofreadError(
                f"{self.name} did not answer in time", hint=self._no_answer_hint()
            )
        return self._unreachable_error(exc)

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code == 404:
            raise ProofreadError(
                f"{self.name}: HTTP 404: {response.text[:200]}",
                hint=f"Run `ollama pull {self.model}`.",
            )
        super()._raise_for_status(response)

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        if self.id == "ollama":
            self._select_model()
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
        for attempt in range(self.max_retries + 1):
            pieces: list[str] = []
            try:
                return self._stream_once(body, pieces, on_chunk)
            except ProofreadError:
                raise
            except Exception as exc:
                # Retry only while nothing has streamed, so text is never duplicated.
                if (attempt < self.max_retries and not pieces
                        and isinstance(exc, _RETRYABLE)):
                    continue
                raise self._classify_error(exc) from exc
        raise AssertionError("unreachable")  # pragma: no cover

    def _stream_once(
        self, body: dict[str, object], pieces: list[str], on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        tokens_in = tokens_out = 0
        done = False
        done_reason = ""
        timeout = self.timeout if self._pin_timeout else httpx.USE_CLIENT_DEFAULT
        with self.client.stream(
            "POST", f"{self.base_url}/api/chat", json=body, headers=self._headers(),
            timeout=timeout,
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
                    done = True
                    done_reason = str(chunk.get("done_reason") or "")
                    tokens_in = int(chunk.get("prompt_eval_count") or 0)
                    tokens_out = int(chunk.get("eval_count") or 0)
        if not done or done_reason == "length":
            raise incomplete_answer_error(self.name, cut_off=done_reason == "length")
        result_text = "".join(pieces).strip()
        if not result_text:
            raise ProofreadError(f"{self.name}: empty response")
        return ProofreadResult(
            result_text, tokens_in=tokens_in, tokens_out=tokens_out
        )

    def test_connection(self) -> tuple[bool, str]:
        self._select_model()
        try:
            response = self.client.get(f"{self.base_url}/api/tags", headers=self._headers(),
                                       timeout=2.0)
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
    timeout = CLOUD_TIMEOUT
    max_retries = 1
    _pin_timeout = True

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
        if isinstance(exc, (httpx.ConnectTimeout, httpx.ConnectError)):
            return ProofreadError(
                f"Ollama Cloud unreachable: {exc}",
                hint="Check your internet connection.",
            )
        # Authentication failures (401/403) are reported before this point, so a
        # key or subscription tip does not belong here.
        return ProofreadError(f"Ollama Cloud unreachable: {exc}")

    def _no_answer_hint(self) -> str:
        return "Try again. If it keeps happening, check https://status.ollama.com."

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
