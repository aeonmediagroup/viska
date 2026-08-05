"""ProofreadProvider base: levels, prompt assembly, shared HTTP plumbing.

Three levels (S4-2), temperature 0, minimal-edit instruction, output
language = input language. Prompts are bundled per UI language (en is
the source, sv complete) under prompts/.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

LEVELS = ("light", "standard", "rewrite")

PROMPTS_DIR = Path(__file__).parent / "prompts"

DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

ChunkCallback = Callable[[str], None]


class ProofreadError(RuntimeError):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


@dataclass(frozen=True)
class ProofreadResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_uusd: int | None = None


def load_prompt(level: str, language: str) -> str:
    """The system prompt for a level; unknown languages fall back to English."""
    if level not in LEVELS:
        raise ValueError(f"unknown level: {level}")
    lang = language if language in ("en", "sv") else "en"
    path = PROMPTS_DIR / f"{lang}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        prompt = data[level]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ProofreadError(
            "Bundled proofreading prompts are unavailable.",
            hint="Reinstall Viska and try again.",
        ) from exc
    if not isinstance(prompt, str) or not prompt.strip():
        raise ProofreadError(
            "Bundled proofreading prompts are invalid.",
            hint="Reinstall Viska and try again.",
        )
    return prompt


class ProofreadProvider:
    """Subclasses implement _request(); everything else is shared."""

    id: str = "base"
    name: str = "Base"
    default_model: str = ""
    requires_key = True

    def __init__(
        self,
        api_key: str = "",
        model: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._key = api_key
        self.model = model or self.default_model
        self._transport = transport
        self._client: httpx.Client | None = None

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=DEFAULT_TIMEOUT, transport=self._transport)
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def proofread(
        self,
        text: str,
        level: str,
        prompt_language: str = "en",
        on_chunk: ChunkCallback | None = None,
        system_override: str = "",
    ) -> ProofreadResult:
        """system_override replaces the bundled level prompt when non-empty
        (the user's custom prompt from Settings)."""
        if not text.strip():
            return ProofreadResult(text="")
        system = system_override.strip() or load_prompt(level, prompt_language)
        return self._request(system, text, on_chunk)

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        raise NotImplementedError

    def _max_output_tokens(self, text: str) -> int:
        """Proofreading output should stay close to input length."""
        estimated_input_tokens = max(64, len(text) // 3)
        return min(8192, estimated_input_tokens + 256)

    def test_connection(self) -> tuple[bool, str]:
        raise NotImplementedError

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        if response.status_code in (401, 403):
            raise ProofreadError(
                f"{self.name}: authentication failed (HTTP {response.status_code})",
                hint="Check the API key under Cloud providers.",
            )
        raise ProofreadError(
            f"{self.name}: HTTP {response.status_code}: {response.text[:200]}"
        )
