"""ProofreadProvider base: levels, prompt assembly, shared HTTP plumbing.

Two levels: Grammar makes minimal corrections (spelling, punctuation,
capitalisation, grammar and obvious mis-hearings); Intuitive is context-aware
cleanup that also removes filler words, false starts, repetitions and
self-corrections. Temperature 0, output language = input language. Prompts
are bundled per UI language (en is the source, sv complete) under prompts/.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

LEVELS = ("grammar", "intuitive")

# Old level names, kept so stale callers (persisted settings, QML) still work.
LEGACY_LEVELS = {"light": "grammar", "standard": "grammar", "rewrite": "intuitive"}

PROMPTS_DIR = Path(__file__).parent / "prompts"

DICTATION_OPEN = "<dictation>"
DICTATION_CLOSE = "</dictation>"
_ECHOED_TAGS = re.compile(r"</?dictation>", re.IGNORECASE)

DEFAULT_TIMEOUT = httpx.Timeout(120.0, connect=10.0)

ChunkCallback = Callable[[str], None]


class ProofreadError(RuntimeError):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


def incomplete_answer_error(name: str, cut_off: bool) -> ProofreadError:
    """A streamed answer that did not end properly must never replace the dictated text."""
    if cut_off:
        return ProofreadError(
            f"{name}: the answer was cut off by the length limit",
            hint="Try a shorter text or a model with a larger output limit.",
        )
    return ProofreadError(
        f"{name}: the answer ended before it was complete",
        hint="The connection was cut or the model stopped early. Try again.",
    )


@dataclass(frozen=True)
class ProofreadResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_uusd: int | None = None


def _prompt_data(language: str) -> dict[str, object]:
    lang = language if language in ("en", "sv") else "en"
    path = PROMPTS_DIR / f"{lang}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProofreadError(
            "Bundled proofreading prompts are unavailable.",
            hint="Reinstall Viska and try again.",
        ) from exc
    if not isinstance(data, dict):
        raise ProofreadError(
            "Bundled proofreading prompts are invalid.",
            hint="Reinstall Viska and try again.",
        )
    return data


def load_prompt(level: str, language: str) -> str:
    """The system prompt for a level; unknown languages fall back to English."""
    level = LEGACY_LEVELS.get(level, level)
    if level not in LEVELS:
        raise ValueError(f"unknown level: {level}")
    prompt = _prompt_data(language).get(level)
    if not isinstance(prompt, str) or not prompt.strip():
        raise ProofreadError(
            "Bundled proofreading prompts are invalid.",
            hint="Reinstall Viska and try again.",
        )
    return prompt


def command_prompt(instruction: str, language: str) -> str:
    """Build the selected-text editing prompt without formatting spoken braces."""
    prompt = _prompt_data(language).get("command")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ProofreadError("Bundled proofreading prompts are invalid.")
    return prompt.replace("{instruction}", instruction)


def load_frame(language: str) -> str:
    """The instruction that explains the <dictation> delimiters to the model."""
    frame = _prompt_data(language).get("frame")
    return frame if isinstance(frame, str) else ""


def load_style_hint(style: str, language: str) -> str:
    """Return a bundled optional style instruction."""
    hint = _prompt_data(language).get(f"style_{style}")
    return hint if isinstance(hint, str) else ""


def vocabulary_prompt(language: str, terms: list[str]) -> str:
    """Append locally configured spellings after all other prompt instructions."""
    if not terms:
        return ""
    fragment = _prompt_data(language).get("vocabulary")
    return fragment.format(terms=", ".join(terms)) if isinstance(fragment, str) else ""


def wrap_dictation(text: str) -> str:
    """Mark the dictated text as data, so a spoken request is not obeyed.

    Without the delimiters, models asked to "clean up" dictation such as
    "Explain quantum computing" tended to answer it instead of correcting it.
    """
    return f"{DICTATION_OPEN}\n{text}\n{DICTATION_CLOSE}"


def unwrap_dictation(text: str) -> str:
    """Remove delimiters a model may echo back around its answer."""
    return _ECHOED_TAGS.sub("", text).strip()


# Three dots after a word (not after "/" as in a path) and before a space or the end.
_ELLIPSIS = re.compile(r"(?<=[\w\"”’)])[ \t]*(?:\.{3,}|…)(?=\s|$)")
# Three dots right after other punctuation add nothing: "Klart?..." is "Klart?".
_PUNCT_ELLIPSIS = re.compile(r"(?<=[.?!:;,])(?:\.{3,}|…)(?=\s|$)")


def tidy_ellipses(text: str) -> str:
    """Replace hesitation dots a model left in Intuitive output with real punctuation.

    The prompt forbids three dots, but small models still copy them from the
    recognizer. Before a capital letter or at the end they become a period; before a
    lowercase word the sentence simply continues.
    """

    def fix(match: re.Match[str]) -> str:
        rest = text[match.end():].lstrip()
        return "" if rest and not rest[0].isupper() else "."

    text = _PUNCT_ELLIPSIS.sub("", text)
    return _ELLIPSIS.sub(fix, text)


class ProofreadProvider:
    """Subclasses implement _request(); everything else is shared."""

    id: str = "base"
    name: str = "Base"
    default_model: str = ""
    requires_key = True
    timeout: httpx.Timeout = DEFAULT_TIMEOUT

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
            self._client = httpx.Client(timeout=self.timeout, transport=self._transport)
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
        vocabulary: list[str] | None = None,
    ) -> ProofreadResult:
        """system_override replaces the bundled level prompt when non-empty
        (the user's custom prompt from Settings)."""
        if not text.strip():
            return ProofreadResult(text="")
        system = system_override.strip() or load_prompt(level, prompt_language)
        frame = load_frame(prompt_language)
        if frame:
            system = f"{system}\n\n{frame}"
        if vocabulary:
            system = f"{system}\n\n{vocabulary_prompt(prompt_language, vocabulary)}"

        def forward(partial: str) -> None:
            if on_chunk is not None:
                # Keep trailing spaces: the next streamed piece continues here.
                on_chunk(_ECHOED_TAGS.sub("", partial).lstrip())

        result = self._request(
            system, wrap_dictation(text), forward if on_chunk is not None else None
        )
        cleaned = unwrap_dictation(result.text)
        if not cleaned:  # the model answered with nothing but echoed frame tags
            raise ProofreadError(f"{self.name}: empty response")
        if level == "intuitive" and not system_override.strip():
            cleaned = tidy_ellipses(cleaned)
        return replace(result, text=cleaned)

    def _request(
        self, system: str, text: str, on_chunk: ChunkCallback | None
    ) -> ProofreadResult:
        raise NotImplementedError

    def _max_output_tokens(self, text: str) -> int:
        """Cap runaway answers while leaving room for rewrites and translations.

        Proofreading stays close to the input length, but "make it longer" in
        Rewrite selection or a wordier target language must not be cut short.
        """
        estimated_input_tokens = max(64, len(text) // 3)
        return min(8192, estimated_input_tokens * 2 + 256)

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
