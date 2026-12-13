"""System tray icon with a state menu.

The tray is optional plumbing: when no tray is available (some Wayland
setups, headless tests) the app keeps running with the window only.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from viska.core.languages import LANGUAGE_NAMES
from viska.core.state import AppController, AppState

# The live microphone must be recognizable even without colour or animation.
_STATE_COLORS = {
    AppState.IDLE: "#fa4b16",  # Viska orange — the recognizable brand badge
    AppState.LISTENING: "#90004f",
    AppState.TRANSCRIBING: "#f9a825",
    AppState.ERROR: "#b00020",
}
_PULSE_COLOR = "#ce0061"
PULSE_INTERVAL_MS = 480


# Endonyms on purpose — "Svenska" stays "Svenska" in every UI language.
# "ml" (multilingual) shows as "ML" in the badge and "Multilingual" in the menu.


def make_tray_icon(state: AppState, label: str = "V", *, pulse: bool = False) -> QIcon:
    """Keep the language visible throughout both phases of the recording pulse."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    recording = state is AppState.LISTENING
    painter.setBrush(QColor(_PULSE_COLOR if recording and pulse else _STATE_COLORS[state]))
    if recording:
        painter.drawRoundedRect(1, 1, 62, 62, 14, 14)
        painter.setBrush(QColor("white"))
        radius = 8 if pulse else 11
        painter.drawEllipse(32 - radius, 16 - radius, 2 * radius, 2 * radius)
        text_rect = QRect(0, 25, size, 34)
    else:
        painter.drawEllipse(4, 4, size - 8, size - 8)
        text_rect = QRect(0, 0, size, size)
    painter.setPen(QColor("white"))
    font = QFont()
    font.setBold(True)
    font.setPixelSize(28 if recording or len(label) > 1 else 36)
    painter.setFont(font)
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label.upper())
    painter.end()
    return QIcon(pixmap)


def _language_badge(code: str) -> str:
    return "AU" if code == "auto" else code.upper()[:2]


class TrayIcon(QSystemTrayIcon):
    """Tray icon whose icon, tooltip and menu follow the dictation state."""

    showWindowRequested = Signal()
    quitRequested = Signal()

    def __init__(
        self,
        controller: AppController,
        actions: Any = None,  # toggle() provider: DictationService in the app
        settings: Any = None,  # SettingsService enables the language indicator
        languages: Any = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._actions = actions if actions is not None else controller
        self._settings = settings
        self._languages = languages

        menu = QMenu()
        self._state_action = QAction(menu)
        self._state_action.setEnabled(False)
        menu.addAction(self._state_action)
        menu.addSeparator()
        self._toggle_action = QAction(menu)
        self._toggle_action.triggered.connect(self._actions.toggle)
        menu.addAction(self._toggle_action)
        # The second recording action always gives the opposite of the
        # automatic-proofreading switch, like the second hotkey.
        self._alternate_action = QAction(menu)
        self._alternate_action.triggered.connect(self._toggle_alternate)
        self._alternate_action.setVisible(
            settings is not None and hasattr(self._actions, "toggleAlternate")
        )
        menu.addAction(self._alternate_action)
        self._translate_action = QAction(menu)
        self._translate_action.triggered.connect(self._toggle_translate)
        self._translate_action.setVisible(hasattr(self._actions, "toggleTranslate"))
        menu.addAction(self._translate_action)
        self._command_action = QAction(menu)
        self._command_action.triggered.connect(self._toggle_command)
        self._command_action.setVisible(hasattr(self._actions, "toggleCommand"))
        menu.addAction(self._command_action)
        self._language_action = QAction(menu)
        self._language_action.triggered.connect(self._toggle_language)
        self._language_action.setVisible(settings is not None)
        menu.addAction(self._language_action)
        self._language_menu = QMenu(menu)
        self._language_group = QActionGroup(self._language_menu)
        self._language_menu_action = menu.addMenu(self._language_menu)
        self._language_menu_action.setVisible(False)
        menu.addSeparator()
        self._proofread_auto_action = QAction(menu)
        self._proofread_auto_action.setCheckable(True)
        self._proofread_auto_action.toggled.connect(self._set_proofread_auto)
        menu.addAction(self._proofread_auto_action)
        self._level_menu = QMenu(menu)
        self._level_group = QActionGroup(self._level_menu)
        self._level_actions: dict[str, QAction] = {}
        for level in ("grammar", "intuitive"):
            action = QAction(self._level_menu)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, value=level: self._set_level(value))
            self._level_group.addAction(action)
            self._level_menu.addAction(action)
            self._level_actions[level] = action
        self._level_menu_action = menu.addMenu(self._level_menu)
        proofread_visible = settings is not None and hasattr(settings, "proofreadAutoChanged")
        self._proofread_auto_action.setVisible(proofread_visible)
        self._level_menu_action.setVisible(proofread_visible)
        menu.addSeparator()
        if settings is not None:
            settings.activeLanguageChanged.connect(lambda _c: self._sync())
            settings.languageModelsChanged.connect(self._sync)
            if proofread_visible:
                settings.proofreadAutoChanged.connect(lambda _v: self._sync())
                settings.proofreadLevelChanged.connect(lambda _v: self._sync())
        if languages is not None:
            languages.availableChanged.connect(self._sync)
        self._show_action = QAction(menu)
        self._show_action.triggered.connect(self.showWindowRequested)
        menu.addAction(self._show_action)
        self._support_action = QAction(menu)
        self._support_action.triggered.connect(self._open_support_page)
        menu.addAction(self._support_action)
        menu.addSeparator()
        self._quit_action = QAction(menu)
        self._quit_action.triggered.connect(self.quitRequested)
        menu.addAction(self._quit_action)
        self.setContextMenu(menu)
        self._menu = menu  # keep alive; QSystemTrayIcon does not take ownership

        self._pulse_phase = False
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(PULSE_INTERVAL_MS)
        self._pulse_timer.timeout.connect(self._pulse_tick)

        controller.stateChanged.connect(self._sync)
        self.activated.connect(self._on_activated)
        self.retranslate()

    def retranslate(self) -> None:
        """Re-fetch every visible string; called after a language switch."""
        self._show_action.setText(self.tr("Show window"))
        self._quit_action.setText(self.tr("Quit"))
        self._support_action.setText(self.tr("Support the developer…"))
        self._sync()

    def _open_support_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self.tr("https://getviska.app/about/#support")))

    def _state_label(self, state: AppState) -> str:
        labels = {
            AppState.IDLE: self.tr("Idle"),
            AppState.LISTENING: self.tr("Listening"),
            AppState.TRANSCRIBING: self.tr("Transcribing"),
            AppState.ERROR: self.tr("Error"),
        }
        return labels[state]

    def _active_language(self) -> str:
        if self._settings is None:
            return ""
        return self._settings.active_language_value()

    def _available_languages(self) -> list[str]:
        """Languages the user has a model for — drives the rotation order."""
        if self._languages is not None:
            return self._languages.available_codes()
        if self._settings is None:
            return ["sv", "en"]
        available: list[str] = []
        for code in self._settings.language_favorites_value():
            if self._settings.language_model_for(code):
                available.append(code)
        # Fall back to sv/en if nothing is assigned yet (first-run).
        return available or ["sv", "en"]

    def _next_language(self) -> str:
        available = self._available_languages()
        current = self._active_language()
        if not available:
            return current
        if not current or current not in available or len(available) == 1:
            return available[0]
        idx = available.index(current)
        return available[(idx + 1) % len(available)]

    def _toggle_language(self) -> None:
        if self._languages is not None:
            self._languages.cycle()
            return
        if self._settings is not None:
            self._settings.setProperty("activeLanguage", self._next_language())

    def _toggle_alternate(self) -> None:
        toggle_alternate = getattr(self._actions, "toggleAlternate", None)
        if toggle_alternate is not None:
            toggle_alternate()

    def _toggle_command(self) -> None:
        toggle_command = getattr(self._actions, "toggleCommand", None)
        if toggle_command is not None:
            toggle_command()

    def _toggle_translate(self) -> None:
        toggle_translate = getattr(self._actions, "toggleTranslate", None)
        if toggle_translate is not None:
            toggle_translate()

    def _set_proofread_auto(self, enabled: bool) -> None:
        if self._settings is not None and self._settings.proofread_auto_value() != enabled:
            self._settings.setProperty("proofreadAuto", enabled)

    def _set_level(self, level: str) -> None:
        if self._settings is not None:
            self._settings.setProperty("proofreadLevel", level)

    def _choose_language(self, code: str) -> None:
        if self._languages is not None and hasattr(self._languages, "select"):
            self._languages.select(code)
        elif self._settings is not None:
            self._settings.setProperty("activeLanguage", code)

    def _language_name(self, code: str) -> str:
        if code == "auto":
            return self.tr("Automatic")
        return LANGUAGE_NAMES.get(code, code.upper())

    def _sync_language_menu(self, current: str, available: list[str]) -> None:
        self._language_menu.setTitle(self.tr("Dictation language"))
        self._language_menu.clear()
        for action in self._language_group.actions():
            self._language_group.removeAction(action)
        for code in available:
            action = QAction(self._language_name(code), self._language_menu)
            action.setCheckable(True)
            action.setChecked(code == current)
            action.triggered.connect(
                lambda _checked=False, value=code: self._choose_language(value)
            )
            self._language_group.addAction(action)
            self._language_menu.addAction(action)
        self._language_menu_action.setVisible(len(available) > 2)

    def _sync_proofreading(self, idle: bool) -> None:
        if self._settings is None or not hasattr(self._settings, "proofread_auto_value"):
            return
        auto = self._settings.proofread_auto_value()
        self._proofread_auto_action.blockSignals(True)
        self._proofread_auto_action.setChecked(auto)
        self._proofread_auto_action.blockSignals(False)
        self._proofread_auto_action.setText(self.tr("Proofread automatically"))
        self._level_menu.setTitle(self.tr("Proofreading mode"))
        self._level_actions["grammar"].setText(self.tr("Grammar"))
        self._level_actions["intuitive"].setText(self.tr("Intuitive"))
        level = self._settings.proofread_level_value()
        if level in self._level_actions:
            self._level_actions[level].setChecked(True)
        self._alternate_action.setText(
            self.tr("Record without proofreading") if auto
            else self.tr("Record with proofreading")
        )
        self._alternate_action.setEnabled(idle)
        self._translate_action.setText(self.tr("Dictate and translate"))
        self._translate_action.setEnabled(idle)
        self._command_action.setText(self.tr("Rewrite selection"))
        self._command_action.setEnabled(idle)

    def _pulse_tick(self) -> None:
        self._pulse_phase = not self._pulse_phase
        code = self._active_language()
        self.setIcon(make_tray_icon(
            AppState.LISTENING,
            _language_badge(code) if code else "V",
            pulse=self._pulse_phase,
        ))

    def _sync(self) -> None:
        state = self._controller.app_state
        if state is AppState.LISTENING:
            self._pulse_phase = False
            if not self._pulse_timer.isActive():
                self._pulse_timer.start()
        else:
            self._pulse_timer.stop()
        code = self._active_language()
        self.setIcon(make_tray_icon(state, _language_badge(code) if code else "V"))
        label = self._state_label(state)
        tooltip = self.tr("Viska — %1").replace("%1", label)
        if code:
            language_name = self._language_name(code)
            tooltip += f" · {language_name}"
            next_code = self._next_language()
            next_name = self._language_name(next_code)
            available = self._available_languages()
            self._sync_language_menu(code, available)
            # Hide the switch action when fewer than two languages are available.
            show_switch = next_code != code and len(available) > 1
            self._language_action.setVisible(show_switch)
            if show_switch:
                self._language_action.setText(
                    self.tr("Language: %1 — switch to %2")
                    .replace("%1", language_name)
                    .replace("%2", next_name)
                )
        else:
            self._language_action.setVisible(False)
            self._language_menu_action.setVisible(False)
        self.setToolTip(tooltip)
        self._state_action.setText(label)
        if state is AppState.LISTENING:
            self._toggle_action.setText(self.tr("Stop dictation"))
        else:
            self._toggle_action.setText(self.tr("Start dictation"))
        self._sync_proofreading(state is AppState.IDLE)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.showWindowRequested.emit()
