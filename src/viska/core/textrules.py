"""Pure final-transcript substitutions and spoken punctuation rules."""

from __future__ import annotations

import re

_PUNCTUATION = {
    "sv": {
        "nytt stycke": "\n\n", "ny rad": "\n", "frågetecken": "?",
        "utropstecken": "!", "kommatecken": ",", "semikolon": ";", "kolon": ":",
    },
    "en": {
        "new paragraph": "\n\n", "new line": "\n", "question mark": "?",
        "exclamation mark": "!", "exclamation point": "!", "comma": ",",
        "semicolon": ";", "colon": ":", "full stop": ".",
    },
}


def command_language(language: str | None) -> str:
    """The language whose spoken commands apply: "sv" or "en", else "" (none).

    Spoken punctuation and the send word are defined for Swedish and English only.
    Any other dictation language, an unknown one, or "auto" without a language
    reported by the engine gets neither: the text is left untouched and Enter is
    never pressed.
    """
    code = (language or "").casefold().replace("_", "-").split("-", 1)[0]
    return code if code in _PUNCTUATION else ""


def _word_search(source: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(source) + r"(?!\w)", re.IGNORECASE)


def apply_replacements(text: str, replacements: list[dict[str, str]]) -> str:
    """Replace whole Unicode words/phrases, longest source first.

    Running it again on its own output changes nothing for a target that contains
    its source ("Viska" -> "Viska AB"): such a target is also a protected
    alternative that is replaced by itself, unless another rule uses it as source.
    Chains (A -> B, B -> C) still advance one step per pass.
    """
    rules = [(entry["from"], entry["to"]) for entry in replacements if entry["from"]]
    sources = {source.casefold() for source, _ in rules}
    # (match text, replacement or None to keep the match as it is)
    alternatives: list[tuple[str, str | None]] = list(rules)
    for source, target in rules:
        if (target and target.casefold() not in sources
                and _word_search(source).search(target) is not None):
            alternatives.append((target, None))
    if not alternatives:
        return text
    # Stable sort: among equal lengths the earlier rule wins, as before.
    alternatives.sort(key=lambda alternative: len(alternative[0]), reverse=True)
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(f"({re.escape(match)})" for match, _ in alternatives)
        + r")(?!\w)",
        re.IGNORECASE,
    )

    def replace(match: re.Match[str]) -> str:
        # Each alternative is its own capture group, so the group that matched
        # names the rule; no case folding of the matched text is involved.
        replacement = alternatives[(match.lastindex or 1) - 1][1]
        return match.group() if replacement is None else replacement

    return pattern.sub(replace, text)


_SUBMIT_WORDS = {"sv": ("skicka",), "en": ("send",)}


def split_submit_word(text: str, language: str | None) -> tuple[str, bool]:
    """Remove a final spoken submit command, leaving nonempty text to deliver."""
    words = _SUBMIT_WORDS.get(command_language(language))
    if words is None:
        return text, False
    match = re.search(
        r"(?<!\w)(?:" + "|".join(words) + r")[.!?,;:…]*\s*$",
        text, re.IGNORECASE,
    )
    if match is None:
        return text, False
    remainder = re.sub(r"[\s,;:\-–—]+$", "", text[:match.start()])
    if not remainder.strip():
        return text, False
    return remainder, True


def apply_spoken_punctuation(text: str, language: str | None) -> str:
    """Interpret explicit spoken punctuation without converting ordinary period words."""
    language = command_language(language)
    words = _PUNCTUATION.get(language)
    if words is None:
        return text
    conditional = "punkt" if language == "sv" else "period"
    newline = "ny rad|nytt stycke" if language == "sv" else "new line|new paragraph"
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(word) for word in (*words, conditional))
        + r")(?!\w)", re.IGNORECASE,
    )
    positions: list[tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        word = match.group().lower()
        if word == conditional and not re.match(
            rf"\s*(?:(?:{newline})(?!\w)|$)", text[match.end():], re.IGNORECASE,
        ):
            continue
        positions.append((match.start(), match.end(), words.get(word, ".")))
    if not positions:
        return text
    # Mark what was inserted, so spacing and capitals are only adjusted next to
    # it: the rest of the text (addresses, decimals, times) is left untouched.
    begin, finish = "\ue000", "\ue001"
    for start, end, value in reversed(positions):
        # Whisper often puts a punctuation mark immediately after the spoken word.
        if end < len(text) and text[end] in ".,!?;:":
            end += 1
        text = text[:start] + begin + value + finish + text[end:]
    text = re.sub(rf"[ \t]+{begin}", begin, text)
    text = re.sub(rf"{finish}[ \t]+", finish, text)
    # ...and a comma or period right before a spoken mark ("igår, frågetecken").
    text = re.sub(rf"[,.]{begin}(?=[.,!?;:])", begin, text)
    text = re.sub(rf"([.,!?;:]){finish}(?=[^\s{begin}])", rf"\1{finish} ", text)

    def capitalise(match: re.Match[str]) -> str:
        return match.group(1) + match.group(2).upper()

    text = re.sub(rf"((?:[.!?]|\n){finish}(?:[ ]|{begin}[^{finish}]*{finish})*)(\w)",
                  capitalise, text)
    return text.replace(begin, "").replace(finish, "").strip()
