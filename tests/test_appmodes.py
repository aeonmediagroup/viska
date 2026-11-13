"""Application mode matching and per-style prompt composition."""

import pytest

from viska.core.appmodes import disables_proofreading, match_app_mode, style_prompt
from viska.core.proofread.base import load_prompt, load_style_hint


def test_match_uses_first_casefolded_substring() -> None:
    first = {"app": " Slack ", "style": "chat", "prompt": ""}
    modes = [first, {"app": "slack", "style": "off", "prompt": ""}]
    assert match_app_mode(modes, "com.SLACK.desktop") is first
    assert match_app_mode(modes, "") is None
    assert match_app_mode([{"app": "  ", "style": "chat"}], "test") is None
    assert match_app_mode(modes, "com.outlook") is None


@pytest.mark.parametrize("language", ["en", "sv"])
@pytest.mark.parametrize("style", ["chat", "email", "notes"])
def test_style_prompt(language: str, style: str) -> None:
    mode = {"app": "app", "style": style, "prompt": ""}
    hint = load_style_hint(style, language)
    assert hint
    assert style_prompt(mode, "intuitive", " ", language) == (
        load_prompt("intuitive", language) + "\n\n" + hint
    )
    assert style_prompt(mode, "intuitive", "  personal ", language) == (
        "personal\n\n" + hint
    )
    assert style_prompt(mode, "grammar", "personal", language) is None


def test_custom_and_off() -> None:
    assert style_prompt({"style": "custom", "prompt": "exact"}, "grammar", "", "sv") == "exact"
    assert style_prompt({"style": "custom", "prompt": ""}, "intuitive", "", "sv") is None
    assert style_prompt({"style": "off"}, "intuitive", "", "sv") is None
    assert disables_proofreading({"style": "off"})
    assert not disables_proofreading({"style": "chat"})
