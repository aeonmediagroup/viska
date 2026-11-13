"""Per-application proofreading styles."""

from __future__ import annotations

from viska.core.proofread.base import load_prompt, load_style_hint

APP_MODE_STYLES = ("chat", "email", "notes", "off", "custom")


def match_app_mode(modes: list[dict[str, str]], app_id: str) -> dict[str, str] | None:
    if not app_id:
        return None
    identifier = app_id.casefold()
    for mode in modes:
        name = mode.get("app", "").strip()
        if name and name.casefold() in identifier:
            return mode
    return None


def style_prompt(mode: dict[str, str], level: str, base_custom: str,
                 language: str) -> str | None:
    style = mode.get("style", "")
    if style == "custom":
        return mode.get("prompt", "") or None
    if style in ("chat", "email", "notes") and level == "intuitive":
        return (base_custom.strip() or load_prompt("intuitive", language)) + "\n\n" + (
            load_style_hint(style, language)
        )
    return None


def disables_proofreading(mode: dict[str, str]) -> bool:
    return mode.get("style") == "off"
