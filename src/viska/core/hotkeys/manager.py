"""Hotkey manager: probe the ladder, run the best backend, surface status.

Linux order: portal (Wayland-sanctioned) → X11 grab → evdev (only when
the user opted in via the consent screen). The opted-in evdev backend also
runs beside a working portal or X11 backend, because double-tap gestures
exist only there. macOS uses its isolated Quartz backend. All statuses stay
visible for the settings UI.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from viska.core.hotkeys.base import HotkeyBackend
from viska.core.settings import SettingsService


class HotkeyManager(QObject):
    toggleRequested = Signal()
    toggleAltRequested = Signal()
    translateRequested = Signal()
    commandRequested = Signal()
    languageRequested = Signal()
    pttPressed = Signal()
    pttReleased = Signal()
    statusesChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        backends: list[HotkeyBackend] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._custom = backends is not None
        self._backends: list[HotkeyBackend] = (
            backends if backends is not None else self._build_defaults()
        )
        self._active: HotkeyBackend | None = None
        self._gestures: HotkeyBackend | None = None  # evdev beside the active backend
        self._muted = False
        self._connect_backends()

    def _build_defaults(self) -> list[HotkeyBackend]:
        """Built fresh on every start() so combo edits in Settings apply."""
        if sys.platform == "darwin":
            from viska.core.hotkeys.macos import MacOSHotkeyBackend

            return [
                MacOSHotkeyBackend(
                    fallback_combo=self._settings.macos_fallback_hotkey_value(),
                    alt_combo=self._settings.macos_alt_hotkey_value(),
                    translate_combo=self._settings.hotkey_translate_value(),
                    command_combo=self._settings.hotkey_command_value(),
                    language_combo=self._settings.macos_language_hotkey_value(),
                    double_tap_enabled=self._settings.macos_double_tap_enabled_value(),
                    parent=self,
                )
            ]
        if sys.platform == "win32":
            from viska.core.hotkeys.windows import WindowsHotkeyBackend

            return [
                WindowsHotkeyBackend(
                    toggle_combo=self._settings.hotkey_toggle_value(),
                    alt_combo=self._settings.hotkey_toggle_alt_value(),
                    translate_combo=self._settings.hotkey_translate_value(),
                    command_combo=self._settings.hotkey_command_value(),
                    language_combo=self._settings.hotkey_language_value(),
                    double_tap_enabled=self._settings.windows_double_tap_enabled_value(),
                    parent=self,
                )
            ]
        from viska.core.hotkeys.evdev import EvdevHotkeyBackend
        from viska.core.hotkeys.portal import PortalHotkeyBackend
        from viska.core.hotkeys.x11 import X11HotkeyBackend

        toggle = self._settings.hotkey_toggle_value()
        toggle_alt = self._settings.hotkey_toggle_alt_value()
        translate = self._settings.hotkey_translate_value()
        command = self._settings.hotkey_command_value()
        ptt = self._settings.hotkey_ptt_value()
        language = self._settings.hotkey_language_value()
        return [
            PortalHotkeyBackend(_portal_trigger(toggle), _portal_trigger(ptt),
                                _portal_trigger(language), _portal_trigger(toggle_alt),
                                translate_trigger=_portal_trigger(translate),
                                command_trigger=_portal_trigger(command), parent=self),
            X11HotkeyBackend(toggle, ptt, language, toggle_alt,
                             translate_combo=translate, command_combo=command, parent=self),
            EvdevHotkeyBackend(self._settings.evdev_modifier_value(), parent=self),
        ]

    def _connect_backends(self) -> None:
        for backend in self._backends:
            backend.toggleRequested.connect(self._forward_toggle)
            backend.toggleAltRequested.connect(self._forward_toggle_alt)
            backend.translateRequested.connect(self._forward_translate)
            backend.commandRequested.connect(self._forward_command)
            backend.languageRequested.connect(self._forward_language)
            backend.pttPressed.connect(self._forward_ptt_pressed)
            # A release always passes, so muting can never leave a recording running.
            backend.pttReleased.connect(self.pttReleased)
            backend.statusChanged.connect(self.statusesChanged)
            backend.statusChanged.connect(
                lambda b=backend: self._on_backend_status_changed(b)
            )

    def set_muted(self, muted: bool) -> None:
        """Drop hotkey actions while the settings record a new shortcut.

        The backends stay registered (restarting them could re-open a portal
        dialog); a chord that is already bound simply does nothing meanwhile.
        """
        self._muted = bool(muted)

    def _forward_toggle(self) -> None:
        if not self._muted:
            self.toggleRequested.emit()

    def _forward_toggle_alt(self) -> None:
        if not self._muted:
            self.toggleAltRequested.emit()

    def _forward_translate(self) -> None:
        if not self._muted:
            self.translateRequested.emit()

    def _forward_command(self) -> None:
        if not self._muted:
            self.commandRequested.emit()

    def _forward_language(self) -> None:
        if not self._muted:
            self.languageRequested.emit()

    def _forward_ptt_pressed(self) -> None:
        if not self._muted:
            self.pttPressed.emit()

    def _on_backend_status_changed(self, backend: HotkeyBackend) -> None:
        """A portal approval can fail after start() returned; resume the ladder."""
        if backend is self._gestures and backend.status.state == "unavailable":
            self._gestures = None
            backend.stop()
            self.statusesChanged.emit()
            return
        if backend is not self._active or backend.status.state != "unavailable":
            return
        self._active = None
        backend.stop()
        self._start_candidates(self._backends[self._backends.index(backend) + 1:])
        self.statusesChanged.emit()

    @property
    def backends(self) -> list[HotkeyBackend]:
        return list(self._backends)

    @property
    def active_backend(self) -> HotkeyBackend | None:
        return self._active

    def start(self) -> bool:
        """Probe in ladder order and start the first usable backend.

        Backends promise not to raise, but a broken one must still never
        take the app down (learned on the first Kubuntu run) — every
        probe/start is fenced and failures just continue down the ladder.
        """
        self.stop()
        if not self._custom:
            for backend in self._backends:
                backend.stop()
                backend.deleteLater()
            self._backends = self._build_defaults()
            self._connect_backends()
        return self._start_candidates(self._backends)

    def _start_candidates(self, candidates: list[HotkeyBackend]) -> bool:
        log = logging.getLogger("viska.hotkeys")
        for backend in candidates:
            if backend.id == "evdev" and not self._settings.evdev_enabled_value():
                continue  # opt-in only, behind the consent screen
            if backend is self._gestures:
                # Already running beside the failed backend: promote it.
                self._gestures = None
                self._active = backend
                log.info("hotkeys active via %s", backend.id)
                self.statusesChanged.emit()
                return True
            try:
                if backend.probe().usable and backend.start():
                    self._active = backend
                    log.info("hotkeys active via %s", backend.id)
                    if backend.id != "evdev":
                        self._start_gestures(log)
                    self.statusesChanged.emit()
                    return True
                log.info("hotkey backend %s: %s", backend.id, backend.status.detail)
            except Exception as exc:
                log.warning("hotkey backend %s crashed: %s", backend.id, exc)
                backend.mark_failed(
                    f"crashed: {exc}",
                    "This is a bug worth reporting — the app continues without it.",
                )
        log.info("no hotkey backend available — use `viska --toggle` bindings")
        self.statusesChanged.emit()
        return False

    def _start_gestures(self, log: logging.Logger) -> None:
        """Run the opted-in evdev backend for double-tap gestures as well."""
        if self._gestures is not None or not self._settings.evdev_enabled_value():
            return
        for backend in self._backends:
            if backend.id != "evdev" or backend is self._active:
                continue
            try:
                if backend.probe().usable and backend.start():
                    self._gestures = backend
                    log.info("double-tap gestures active via %s", backend.id)
                else:
                    log.info("hotkey backend %s: %s", backend.id, backend.status.detail)
            except Exception as exc:
                log.warning("hotkey backend %s crashed: %s", backend.id, exc)
                backend.mark_failed(
                    f"crashed: {exc}",
                    "This is a bug worth reporting — the app continues without it.",
                )
            return

    def stop(self) -> None:
        if self._gestures is not None:
            self._gestures.stop()
            self._gestures = None
        if self._active is not None:
            self._active.stop()
            self._active = None

    @Slot()
    def restart(self) -> None:
        """Re-probe and re-pick — bound to the UI's re-check button."""
        if self._settings.hotkeys_enabled_value():
            self.start()

    @Slot()
    def recheck(self) -> None:
        """Cheap periodic re-check for the permission list.

        Only the macOS listener is re-probed: a permission granted in
        System Settings then starts it without a click. Linux and Windows
        backends report changes through their own signals, and restarting
        the portal ladder on a timer would re-open the desktop's dialog.
        """
        if sys.platform != "darwin" or self._active is not None:
            return
        if not self._settings.hotkeys_enabled_value():
            return
        for backend in self._backends:
            if backend.id != "macos":
                continue
            try:
                if backend.probe().usable:
                    self._start_candidates([backend])
            except Exception as exc:
                logging.getLogger("viska.hotkeys").warning(
                    "hotkey backend %s crashed: %s", backend.id, exc
                )
            return

    @Slot(result=bool)
    def requestMacOSInputMonitoring(self) -> bool:
        """Request the narrow listen-event permission, then refresh status."""
        for backend in self._backends:
            if backend.id == "macos":
                request_access = getattr(backend, "request_input_monitoring_access", None)
                if not callable(request_access):
                    return False
                status = request_access()
                self.statusesChanged.emit()
                if status.usable and self._settings.hotkeys_enabled_value():
                    return self.start()
                return False
        return False

    @Slot(result=bool)
    def openMacOSInputMonitoringSettings(self) -> bool:
        """Open the exact privacy pane used by the Quartz listener."""
        return QDesktopServices.openUrl(
            QUrl(
                "x-apple.systempreferences:"
                "com.apple.preference.security?Privacy_ListenEvent"
            )
        )

    def _get_status_list(self) -> list[dict[str, str]]:
        return self.statuses()

    statusList = Property("QVariantList", _get_status_list, notify=statusesChanged)  # type: ignore[arg-type]

    def statuses(self) -> list[dict[str, str]]:
        """For the settings/onboarding UI."""
        result = []
        for backend in self._backends:
            status = backend.status
            result.append(
                {
                    "id": backend.id,
                    "name": backend.name,
                    "state": status.state,
                    "detail": status.detail,
                    "fixHint": status.fix_hint,
                    "active": "yes" if backend in (self._active, self._gestures) else "no",
                    # The desktop offers this backend even if it is not
                    # running now (e.g. a declined portal approval).
                    "offered": "yes" if status.usable or getattr(backend, "offered", False)
                    else "no",
                }
            )
        return result


# XKB keysym names are case-sensitive: "F5", "Up", "Return".
_PORTAL_KEYSYMS = {
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "enter": "Return", "return": "Return", "tab": "Tab",
    **{f"f{n}": f"F{n}" for n in range(1, 25)},
}


def _portal_trigger(combo: str) -> str:
    """"ctrl+alt+d" → "CTRL+ALT+d" (portal preferred_trigger format)."""
    if not combo.strip():
        return ""
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    return "+".join(
        p.upper() if p.lower() in ("ctrl", "alt", "shift", "super")
        else _PORTAL_KEYSYMS.get(p.lower(), p.lower())
        for p in parts
    )
