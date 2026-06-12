"""S0-3: theming — scheme resolution, KDE pick-up, palette signals."""

from pathlib import Path

from viska.core.settings import SettingsService
from viska.core.theme import (
    PALETTES,
    KdeColorScheme,
    ThemeController,
    is_plasma,
    read_kde_color_scheme,
)


def settings_with_theme(tmp_path: Path, theme: str) -> SettingsService:
    s = SettingsService(tmp_path / "config.json")
    s.theme = theme
    return s


class TestSchemeResolution:
    def test_forced_dark(self, qapp, tmp_path) -> None:
        theme = ThemeController(settings_with_theme(tmp_path, "dark"))
        assert theme.effectiveScheme == "dark"
        assert theme.palette["window"] == PALETTES["dark"]["window"]

    def test_forced_light(self, qapp, tmp_path) -> None:
        theme = ThemeController(settings_with_theme(tmp_path, "light"))
        assert theme.effectiveScheme == "light"
        assert theme.palette["window"] == PALETTES["light"]["window"]

    def test_follow_system_resolves_to_something(self, qapp, tmp_path) -> None:
        s = SettingsService(tmp_path / "config.json")
        theme = ThemeController(s)
        assert theme.effectiveScheme in ("light", "dark")

    def test_change_emits_scheme_and_palette(self, qapp, qtbot, tmp_path) -> None:
        s = settings_with_theme(tmp_path, "light")
        theme = ThemeController(s)
        with qtbot.waitSignals([theme.effectiveSchemeChanged, theme.paletteChanged]):
            s.theme = "dark"
        assert theme.effectiveScheme == "dark"

    def test_same_scheme_does_not_emit(self, qapp, qtbot, tmp_path) -> None:
        s = settings_with_theme(tmp_path, "light")
        theme = ThemeController(s)
        with qtbot.assertNotEmitted(theme.effectiveSchemeChanged):
            s.theme = "system" if theme._system_scheme() == "light" else "light"
            s.theme = "light"


class TestKdePickup:
    def test_dark_scheme_and_accent(self, tmp_path) -> None:
        kdeglobals = tmp_path / "kdeglobals"
        kdeglobals.write_text(
            "[General]\n"
            "ColorScheme=BreezeDark\n"
            "AccentColor=61,174,233\n"
            "\n"
            "[Colors:Window]\n"
            "BackgroundNormal=27,30,32\n"
        )
        kde = read_kde_color_scheme(kdeglobals)
        assert kde.scheme == "dark"
        assert kde.accent == "#3daee9"

    def test_light_scheme(self, tmp_path) -> None:
        kdeglobals = tmp_path / "kdeglobals"
        kdeglobals.write_text("[Colors:Window]\nBackgroundNormal=239,240,241\n")
        assert read_kde_color_scheme(kdeglobals).scheme == "light"

    def test_missing_file_degrades(self, tmp_path) -> None:
        kde = read_kde_color_scheme(tmp_path / "nope")
        assert kde == KdeColorScheme()

    def test_garbage_values_degrade(self, tmp_path) -> None:
        kdeglobals = tmp_path / "kdeglobals"
        kdeglobals.write_text(
            "[Colors:Window]\nBackgroundNormal=not,a,color\n[General]\nAccentColor=999,0,0\n"
        )
        kde = read_kde_color_scheme(kdeglobals)
        assert kde.scheme is None
        assert kde.accent is None

    def test_headerless_file_degrades(self, tmp_path) -> None:
        kdeglobals = tmp_path / "kdeglobals"
        kdeglobals.write_text("BackgroundNormal=1,2,3\n")
        assert read_kde_color_scheme(kdeglobals) == KdeColorScheme()

    def test_kde_accent_does_not_override_brand_color(self, qapp, tmp_path) -> None:
        """The Viska mint accent must stay recognizable on every desktop."""
        theme = ThemeController(
            settings_with_theme(tmp_path, "dark"),
            kde=KdeColorScheme(accent="#3daee9"),
        )
        assert theme.palette["accent"] == PALETTES["dark"]["accent"]
        assert theme.palette["window"] == PALETTES["dark"]["window"]


class TestPlasmaDetection:
    def test_kde_desktop(self) -> None:
        assert is_plasma({"XDG_CURRENT_DESKTOP": "KDE"})

    def test_kde_in_colon_list(self) -> None:
        assert is_plasma({"XDG_CURRENT_DESKTOP": "ubuntu:KDE"})

    def test_other_desktop(self) -> None:
        assert not is_plasma({"XDG_CURRENT_DESKTOP": "GNOME"})

    def test_unset(self) -> None:
        assert not is_plasma({})


def test_palettes_cover_same_roles() -> None:
    assert set(PALETTES["light"]) == set(PALETTES["dark"])
