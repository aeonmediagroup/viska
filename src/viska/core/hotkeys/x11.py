"""X11 hotkey backend via pynput (global grab).

Used on X11 sessions where the portal is absent. Push-to-talk maps to
press/release of the combo's final key while the modifiers are held.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject

from viska.core.hotkeys.base import BackendStatus, Capability, HotkeyBackend, session_type

_MODS = {"ctrl", "alt", "shift", "super", "cmd"}


def parse_combo(combo: str) -> tuple[frozenset[str], str]:
    """"ctrl+alt+d" → ({"ctrl", "alt"}, "d"). Lowercase parts, '+'-separated."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    mods = frozenset(p for p in parts if p in _MODS)
    keys = [p for p in parts if p not in _MODS]
    return mods, keys[-1] if keys else ""


class X11HotkeyBackend(HotkeyBackend):
    id = "x11"
    name = "X11 (pynput)"
    capabilities = Capability.TOGGLE | Capability.PUSH_TO_TALK

    def __init__(
        self,
        toggle_combo: str = "ctrl+alt+d",
        ptt_combo: str = "ctrl+alt+space",
        language_combo: str = "ctrl+alt+shift+l",
        toggle_alt_combo: str = "ctrl+alt+shift+d",
        translate_combo: str = "",
        command_combo: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._toggle = parse_combo(toggle_combo)
        self._ptt = parse_combo(ptt_combo)
        self._language = parse_combo(language_combo)
        self._toggle_alt = parse_combo(toggle_alt_combo)
        self._translate = parse_combo(translate_combo) if translate_combo.strip() else None
        self._command = parse_combo(command_combo) if command_combo.strip() else None
        self._listener: Any = None
        self._pressed_mods: set[str] = set()
        self._ptt_down = False
        self._language_down = False

    def probe(self) -> BackendStatus:
        if session_type() not in ("x11", ""):
            status = BackendStatus("unavailable", "not an X11 session")
        else:
            try:
                import pynput  # noqa: F401

                status = BackendStatus("ready", "pynput grab")
            except Exception as exc:
                status = BackendStatus(
                    "unavailable",
                    f"pynput not importable: {exc}",
                    'Install the Linux extra: pip install "viska[linux]"',
                )
        self._set_status(status)
        return status

    def start(self) -> bool:
        if not self.probe().usable:
            return False
        try:
            from pynput import keyboard

            self._listener = keyboard.Listener(
                on_press=self._on_press, on_release=self._on_release
            )
            self._listener.start()
        except Exception as exc:
            self._set_status(BackendStatus("unavailable", str(exc)))
            return False
        return True

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        self._pressed_mods.clear()
        self._ptt_down = False
        self._language_down = False

    # -- pynput callbacks (listener thread; Qt signals are queued) ----------

    def _key_name(self, key: Any) -> str:
        from pynput import keyboard

        if isinstance(key, keyboard.KeyCode):
            return (key.char or "").lower()
        name = str(key).removeprefix("Key.")
        for mod in ("ctrl", "alt", "shift", "cmd"):
            if name.startswith(mod):
                return mod if mod != "cmd" else "super"
        return name

    def _on_press(self, key: Any) -> None:
        name = self._key_name(key)
        if name in _MODS:
            self._pressed_mods.add(name)
            return
        # toggle-alt is checked first and matched exactly: it shares its key
        # with toggle plus one modifier (Shift), so toggle must not swallow
        # it via a loose superset match.
        if (self._command is not None and self._command[1]
                and name == self._command[1] and self._pressed_mods == self._command[0]):
            self.commandRequested.emit()
        elif (self._translate is not None and self._translate[1]
                and name == self._translate[1] and self._pressed_mods == self._translate[0]):
            self.translateRequested.emit()
        elif name == self._toggle_alt[1] and self._pressed_mods == self._toggle_alt[0]:
            self.toggleAltRequested.emit()
        elif name == self._toggle[1] and self._pressed_mods == self._toggle[0]:
            self.toggleRequested.emit()
        elif (
            name == self._ptt[1]
            and self._pressed_mods >= self._ptt[0]
            and not self._ptt_down
        ):
            self._ptt_down = True
            self.pttPressed.emit()
        elif (
            name == self._language[1]
            and self._pressed_mods == self._language[0]
            and not self._language_down
        ):
            self._language_down = True
            self.languageRequested.emit()

    def _on_release(self, key: Any) -> None:
        name = self._key_name(key)
        if name in _MODS:
            self._pressed_mods.discard(name)
        if self._ptt_down and name == self._ptt[1]:
            self._ptt_down = False
            self.pttReleased.emit()
        if name == self._language[1]:
            self._language_down = False
