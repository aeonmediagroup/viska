"""Final text rules, including ordinary words that resemble punctuation commands."""

import pytest

from viska.core.textrules import apply_replacements, apply_spoken_punctuation


@pytest.mark.parametrize("language,source,expected", [
    ("sv", "Jag ska komma hem", "Jag ska komma hem"),
    ("sv", "det är en viktig punkt i avtalet", "det är en viktig punkt i avtalet"),
    ("sv", "Hej Erik ny rad tack för igår punkt ny rad vi hörs imorgon",
     "Hej Erik\nTack för igår.\nVi hörs imorgon"),
    ("sv", "hej nytt stycke god morgon", "hej\n\nGod morgon"),
    ("sv", "hej frågetecken.", "hej?"),
    ("sv", "ja utropstecken", "ja!"),
    ("sv", "a kommatecken b", "a, b"),
    ("sv", "a semikolon b", "a; b"),
    ("sv", "a kolon b", "a: b"),
    ("sv", "hej punkt", "hej."),
    ("sv", "en PUNKT nu", "en PUNKT nu"),
    ("sv", "hej ny rad vi ses", "hej\nVi ses"),
    ("en", "hello new line thank you", "hello\nThank you"),
    ("en", "hello new line.", "hello"),
    ("en", "hello new paragraph thank you", "hello\n\nThank you"),
    ("en", "hello question mark.", "hello?"),
    ("en", "hello exclamation mark", "hello!"),
    ("en", "hello exclamation point", "hello!"),
    ("en", "a comma b", "a, b"),
    ("en", "a semicolon b", "a; b"),
    ("en", "a colon b", "a: b"),
    ("en", "hello full stop", "hello."),
    ("en", "hello period", "hello."),
    ("en", "this period of time", "this period of time"),
    ("en", "hello period new line bye", "hello.\nBye"),
    ("en", "HELLO QUESTION MARK", "HELLO?"),
])
def test_spoken_punctuation(language, source, expected):
    assert apply_spoken_punctuation(source, language) == expected


def test_unsupported_language_unchanged():
    assert apply_spoken_punctuation("bonjour period", "fr") == "bonjour period"


def test_replacements_unicode_word_boundaries_and_case():
    rules = [{"from": "tes", "to": "A"}, {"from": "tes igen", "to": "B"}]
    assert apply_replacements("TES IGEN, tester åtes", rules) == "B, tester åtes"
    assert apply_replacements("abc", []) == "abc"


@pytest.mark.parametrize(("language", "spoken", "expected"), [
    # Only the text next to a spoken mark is adjusted (review of 0.8.0).
    ("sv", "mejla anna@exempel.se klockan 10:30 frågetecken",
     "mejla anna@exempel.se klockan 10:30?"),
    ("sv", "priset är 2,5 miljoner utropstecken det gäller getviska.app",
     "priset är 2,5 miljoner! Det gäller getviska.app"),
    ("sv", "tack för igår, frågetecken. hur mår du", "tack för igår? Hur mår du"),
    ("sv", "nytt stycke i slutet ny rad", "I slutet"),
    ("en", "a period of time, send to john@example.com at 9:30 question mark",
     "a period of time, send to john@example.com at 9:30?"),
])
def test_spoken_punctuation_leaves_other_punctuation_alone(language, spoken, expected) -> None:
    assert apply_spoken_punctuation(spoken, language) == expected


@pytest.mark.parametrize(("text", "language", "expected"), [
    ("Tack för senast. Skicka.", "sv", ("Tack för senast.", True)),
    ("Vi ses i morgon, skicka", "sv-SE", ("Vi ses i morgon", True)),
    ("See you tomorrow send.", "en", ("See you tomorrow", True)),
    ("See you tomorrow; SEND!? ", "en-US", ("See you tomorrow", True)),
    ("Jag ska skicka den sen.", "sv", ("Jag ska skicka den sen.", False)),
    ("Kan du skickas", "sv", ("Kan du skickas", False)),
    ("Skicka.", "sv", ("Skicka.", False)),
    ("send!", "en", ("send!", False)),
    ("Hej send", "sv", ("Hej send", False)),
    ("Hello skicka", "en", ("Hello skicka", False)),
    ("Hej skicka", "auto", ("Hej", True)),
    ("Hello send", "", ("Hello", True)),
    ("Bonjour send", "fr", ("Bonjour", True)),
    ("Hello—send…", "en", ("Hello", True)),
    ("Hello! send", "en", ("Hello!", True)),
])
def test_split_submit_word(text, language, expected):
    from viska.core.textrules import split_submit_word

    assert split_submit_word(text, language) == expected
