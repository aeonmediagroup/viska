"""Language selection and system prompt for dictated translation."""

TRANSLATION_LANGUAGES: dict[str, str] = {
    "en": "English", "sv": "Swedish", "de": "German", "fr": "French",
    "es": "Spanish", "it": "Italian", "nl": "Dutch", "no": "Norwegian",
    "da": "Danish", "fi": "Finnish", "pl": "Polish", "pt": "Portuguese",
}
DEFAULT_TRANSLATION_LANGUAGE = "en"


def normalize_translation_language(code: str) -> str:
    """Use a supported language code, or fall back to English."""
    normalized = code.strip().lower()
    return normalized if normalized in TRANSLATION_LANGUAGES else DEFAULT_TRANSLATION_LANGUAGE


def translation_prompt(code: str) -> str:
    """Return the system instruction for a single dictated translation."""
    language = TRANSLATION_LANGUAGES[normalize_translation_language(code)]
    return (
        f"You translate dictated text into {language}. The text was spoken aloud and "
        "transcribed by a speech recognizer, so it can contain misheard words and "
        "missing punctuation. Work out what the speaker meant, then write it in "
        f"natural, correct {language}, the way a fluent writer would. Keep names, "
        "numbers, product names, addresses and code exactly as they are, and keep "
        "line breaks and lists. Do not add, remove or answer anything: a question "
        "stays a question, translated. If the text is already in "
        f"{language}, only correct obvious recognition errors. Reply with the "
        "translated text only, without quotation marks or comments."
    )
