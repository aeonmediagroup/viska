"""Theming: dark / light / follow-system with a custom palette.

Under KDE Plasma the system scheme and accent color are picked up from
kdeglobals; elsewhere Qt's style hints decide. The effective scheme and
palette are exposed to QML as the `theme` context property.
"""

from __future__ import annotations

import configparser
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from PySide6.QtCore import Property, QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication

from viska.core.settings import SettingsService

# Viska's brand color is mint green — distinctive in the tray and panels
# (deliberately NOT overridden by the desktop accent color).
PALETTES: dict[str, dict[str, str]] = {
    "light": {
        "window": "#f4f7f5",
        "surface": "#ffffff",
        "surfaceElevated": "#ffffff",
        "border": "#d5dcd8",
        "text": "#1a1f1c",
        "textMuted": "#5c655f",
        "accent": "#14a06e",
        "onAccent": "#ffffff",
        "danger": "#b00020",
        "success": "#2e7d32",
        "onSuccess": "#ffffff",
        "warning": "#a15c00",
        "selectionText": "#06140f",
    },
    "dark": {
        "window": "#1a1e1c",
        "surface": "#242a27",
        "surfaceElevated": "#2d3531",
        "border": "#3c4540",
        "text": "#e6eae8",
        "textMuted": "#9aa49e",
        "accent": "#3ddc97",
        "onAccent": "#0a2e1f",
        "danger": "#ef7a85",
        "success": "#66bb6a",
        "onSuccess": "#0b2410",
        "warning": "#f9a825",
        "selectionText": "#06140f",
    },
}


@dataclass(frozen=True)
class KdeColorScheme:
    """What we lift from kdeglobals: scheme darkness and accent color."""

    scheme: str | None = None  # "light" | "dark" | None (undetermined)
    accent: str | None = None  # "#rrggbb" | None


def is_plasma(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return "kde" in env.get("XDG_CURRENT_DESKTOP", "").lower()


def default_kdeglobals_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    config_home = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "kdeglobals"


def _rgb_to_hex(value: str) -> str | None:
    parts = value.split(",")
    if len(parts) != 3:
        return None
    try:
        r, g, b = (int(p.strip()) for p in parts)
    except ValueError:
        return None
    if not all(0 <= c <= 255 for c in (r, g, b)):
        return None
    return f"#{r:02x}{g:02x}{b:02x}"


def read_kde_color_scheme(path: Path) -> KdeColorScheme:
    """Parse kdeglobals; every failure degrades to "don't know", never raises."""
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]  # kdeglobals keys are case-sensitive
    try:
        with path.open(encoding="utf-8") as fh:
            parser.read_file(fh)
    except (OSError, UnicodeDecodeError, configparser.Error):
        return KdeColorScheme()

    scheme: str | None = None
    background = parser.get("Colors:Window", "BackgroundNormal", fallback=None)
    if background and (hex_bg := _rgb_to_hex(background)):
        r, g, b = (int(hex_bg[i : i + 2], 16) for i in (1, 3, 5))
        luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
        scheme = "dark" if luminance < 0.5 else "light"

    accent_raw = parser.get("General", "AccentColor", fallback=None)
    accent = _rgb_to_hex(accent_raw) if accent_raw else None
    return KdeColorScheme(scheme=scheme, accent=accent)


def detect_kde_color_scheme(env: Mapping[str, str] | None = None) -> KdeColorScheme | None:
    """KDE colors when running under Plasma, else None."""
    if not is_plasma(env):
        return None
    return read_kde_color_scheme(default_kdeglobals_path(env))


class ThemeController(QObject):
    """Resolves settings + system hints into an effective scheme and palette."""

    effectiveSchemeChanged = Signal(str)
    paletteChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        kde: KdeColorScheme | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._kde = detect_kde_color_scheme() if kde is None else kde
        self._scheme = self._resolve_scheme()
        settings.themeChanged.connect(self._recompute)
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            # Live dark/light flips from the desktop (Plasma, GNOME, macOS).
            app.styleHints().colorSchemeChanged.connect(self._recompute)

    def _system_scheme(self) -> str:
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            hint = app.styleHints().colorScheme()
            if hint == Qt.ColorScheme.Dark:
                return "dark"
            if hint == Qt.ColorScheme.Light:
                return "light"
        # Qt does not know (e.g. offscreen): trust kdeglobals, default light.
        if self._kde and self._kde.scheme:
            return self._kde.scheme
        return "light"

    def _resolve_scheme(self) -> str:
        # cast: PySide6 stubs type Property class attributes, not instance reads
        mode = cast(str, self._settings.theme)
        if mode in ("light", "dark"):
            return mode
        return self._system_scheme()

    def _recompute(self) -> None:
        scheme = self._resolve_scheme()
        if scheme == self._scheme:
            return
        self._scheme = scheme
        self.effectiveSchemeChanged.emit(scheme)
        self.paletteChanged.emit()

    def _get_effective_scheme(self) -> str:
        return self._scheme

    def _get_palette(self) -> dict[str, str]:
        # kdeglobals still decides light/dark, but the accent stays Viska
        # mint — the brand color must be recognizable everywhere.
        return dict(PALETTES[self._scheme])

    effectiveScheme = Property(str, _get_effective_scheme, notify=effectiveSchemeChanged)
    palette = Property("QVariantMap", _get_palette, notify=paletteChanged)  # type: ignore[arg-type]
