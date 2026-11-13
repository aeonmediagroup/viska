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


def apply_replacements(text: str, replacements: list[dict[str, str]]) -> str:
    """Replace whole Unicode words/phrases, longest source first."""
    ordered = sorted(replacements, key=lambda row: len(row["from"]), reverse=True)
    alternatives = [re.escape(entry["from"]) for entry in ordered if entry["from"]]
    if not alternatives:
        return text
    lookup = {entry["from"].casefold(): entry["to"] for entry in reversed(ordered)}
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)",
                         re.IGNORECASE)
    return pattern.sub(lambda match: lookup[match.group().casefold()], text)


_SUBMIT_WORDS = {"sv": ("skicka",), "en": ("send",)}


def split_submit_word(text: str, language: str) -> tuple[str, bool]:
    """Remove a final spoken submit command, leaving nonempty text to deliver."""
    normalized = language.casefold().split("-", 1)[0].split("_", 1)[0]
    words = _SUBMIT_WORDS.get(normalized, ("skicka", "send"))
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


def apply_spoken_punctuation(text: str, language: str) -> str:
    """Interpret explicit spoken punctuation without converting ordinary period words."""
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
