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


@pytest.mark.parametrize("language", ["de", "es", "fr", "pt", "pt-BR", "auto", "", "ru", "xx"])
def test_spoken_punctuation_needs_a_command_language(language):
    text = "hallo new line wie geht es dir question mark ny rad frågetecken"
    assert apply_spoken_punctuation(text, language) == text


@pytest.mark.parametrize(("language", "expected"), [
    ("sv", "sv"), ("sv-SE", "sv"), ("sv_SE", "sv"), ("SV", "sv"),
    ("en", "en"), ("en-US", "en"), ("en_GB", "en"),
    ("de", ""), ("pt_BR", ""), ("auto", ""), ("", ""), (None, ""),
])
def test_command_language(language, expected):
    from viska.core.textrules import command_language

    assert command_language(language) == expected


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
    # No command words outside sv/en: unknown, automatic and other languages never send.
    ("Hej skicka", "auto", ("Hej skicka", False)),
    ("Hello send", "", ("Hello send", False)),
    ("Bonjour send", "fr", ("Bonjour send", False)),
    ("Hallo send", "de", ("Hallo send", False)),
    ("Olá send", "pt", ("Olá send", False)),
    ("Hej skicka", "de", ("Hej skicka", False)),
    ("Hello—send…", "en", ("Hello", True)),
    ("Hello! send", "en", ("Hello!", True)),
])
def test_split_submit_word(text, language, expected):
    from viska.core.textrules import split_submit_word

    assert split_submit_word(text, language) == expected


def rules(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"from": source, "to": target} for source, target in pairs]


def test_replacement_whose_target_contains_its_source_is_idempotent() -> None:
    table = rules(("Viska", "Viska AB"))
    once = apply_replacements("Hej Viska och viska.", table)
    assert once == "Hej Viska AB och Viska AB."
    assert apply_replacements(once, table) == once
    assert apply_replacements("Viska AB", table) == "Viska AB"
    assert apply_replacements("viska ab", table) == "viska ab"  # protected as typed


def test_replacement_chain_still_advances_one_step_per_pass() -> None:
    table = rules(("A", "B"), ("B", "C"))
    assert apply_replacements("A", table) == "B"
    assert apply_replacements(apply_replacements("A", table), table) == "C"


def test_unchanged_model_answer_gives_the_same_text_after_two_passes() -> None:
    table = rules(("Viska", "Viska AB"), ("gpt", "GPT"))
    first = apply_replacements("viska använder gpt", table)  # before proofreading
    after_model = first  # the model returns the text unchanged
    assert apply_replacements(after_model, table) == first == "Viska AB använder GPT"


def test_empty_target_removes_the_word_and_empty_source_is_ignored() -> None:
    table = rules(("ehm", ""), ("", "x"))
    assert apply_replacements("Jag ehm tror det", table) == "Jag  tror det"
    assert apply_replacements(apply_replacements("ehm", table), table) == ""


def test_turkish_dotted_capital_i_cannot_raise_key_error() -> None:
    table = rules(("i", "x"))
    result = apply_replacements("İ ı i İstanbul", table)  # İ and ı also match the case-blind i
    assert result.endswith("İstanbul")
    assert apply_replacements("İstanbul ıı i", table) == "İstanbul ıı x"
    assert apply_replacements("İ", table) == "x"


def test_overlapping_rules_use_the_longest_source_and_keep_user_order() -> None:
    table = rules(("new york", "NYC"), ("york", "Y"), ("new york city", "NY City"),
                  ("York", "second"))
    assert apply_replacements("new york city, new york, york", table) == "NY City, NYC, Y"
    assert apply_replacements("newyork", table) == "newyork"  # word boundaries stay


def test_protected_target_beats_a_shorter_overlapping_rule() -> None:
    table = rules(("Viska", "Viska AB"), ("AB", "Aktiebolag"))
    assert apply_replacements("Viska", table) == "Viska AB"
    assert apply_replacements("Viska AB", table) == "Viska AB"
    assert apply_replacements("ett AB", table) == "ett Aktiebolag"
