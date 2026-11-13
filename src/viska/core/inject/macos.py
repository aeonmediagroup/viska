"""macOS Accessibility-backed paste, isolated from the passive hotkey tap."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from typing import Any

from viska.core.inject.backends import set_clipboard
from viska.core.inject.base import InjectorBackend
from viska.core.status import BackendStatus

_ACCESSIBILITY_HINT = (
    "Allow Viska in System Settings → Privacy & Security → Accessibility, then re-check."
)


def _load_quartz() -> Any:
    return importlib.import_module("Quartz")


def _load_appkit() -> Any:
    return importlib.import_module("AppKit")


def _load_application_services() -> Any:
    return importlib.import_module("ApplicationServices")


class MacOSPasteBackend(InjectorBackend):
    """Paste only into the same external app that was focused at recording start."""

    id = "macos-paste"
    name = "macOS Accessibility paste"

    def __init__(self, own_window_active: Callable[[], bool] | None = None) -> None:
        super().__init__()
        self.own_window_active = own_window_active
        self._target: tuple[str, int] | None = None

    def probe(self) -> BackendStatus:
        if sys.platform != "darwin":
            return BackendStatus("unavailable", "macOS-only backend")
        try:
            preflight = getattr(_load_quartz(), "CGPreflightPostEventAccess", None)
            if preflight is None:
                return BackendStatus(
                    "unavailable", "Quartz cannot check Accessibility", _ACCESSIBILITY_HINT
                )
            if not preflight():
                return BackendStatus(
                    "unavailable", "Accessibility permission is not granted", _ACCESSIBILITY_HINT
                )
            return BackendStatus("ready", "Accessibility event posting is available")
        except Exception as exc:
            return BackendStatus(
                "unavailable", f"Quartz/PyObjC unavailable: {exc}", _ACCESSIBILITY_HINT
            )

    def request_access(self) -> BackendStatus:
        if sys.platform != "darwin":
            return self.probe()
        try:
            request = getattr(_load_quartz(), "CGRequestPostEventAccess", None)
            if request is None:
                return BackendStatus(
                    "unavailable", "Quartz cannot request Accessibility", _ACCESSIBILITY_HINT
                )
            request()
        except Exception as exc:
            return BackendStatus(
                "unavailable", f"Accessibility request failed: {exc}", _ACCESSIBILITY_HINT
            )
        return self.probe()

    def capture_target(self) -> None:
        """Remember the external frontmost application when recording stops."""
        self._target = None
        target = self._frontmost_target()
        if target is None or target[1] == self._own_process_id() or self._self_focused():
            return
        self._target = target

    def clear_target(self) -> None:
        """Forget a captured target after one final transcript delivery."""
        self._target = None

    def take_target(self) -> tuple[str, int] | None:
        """Detach the target so multiple async recordings cannot overwrite it."""
        target = self._target
        self._target = None
        return target

    def set_target(self, target: tuple[str, int] | None) -> None:
        self._target = target

    def inject(self, text: str) -> bool:
        target = self._target
        self.clear_target()
        if not target or self._self_focused() or target[1] == self._own_process_id():
            return False
        if self._frontmost_target() != target or self._secure_field_focused():
            return False
        if not set_clipboard(text):
            return False
        try:
            quartz = _load_quartz()
            command = quartz.CGEventCreateKeyboardEvent(None, 9, True)
            quartz.CGEventSetFlags(command, quartz.kCGEventFlagMaskCommand)
            quartz.CGEventPost(quartz.kCGHIDEventTap, command)
            release = quartz.CGEventCreateKeyboardEvent(None, 9, False)
            quartz.CGEventSetFlags(release, quartz.kCGEventFlagMaskCommand)
            quartz.CGEventPost(quartz.kCGHIDEventTap, release)
            return True
        except Exception:
            return False

    def press_enter(self) -> bool:
        try:
            quartz = _load_quartz()
            for pressed in (True, False):
                event = quartz.CGEventCreateKeyboardEvent(None, 36, pressed)
                quartz.CGEventSetFlags(event, 0)
                quartz.CGEventPost(quartz.kCGHIDEventTap, event)
            return True
        except Exception:
            return False

    def should_demote_on_failure(self) -> bool:
        # Focus changes and secure fields are expected per-delivery safeguards.
        return False

    def _self_focused(self) -> bool:
        try:
            return bool(self.own_window_active and self.own_window_active())
        except Exception:
            return True

    @staticmethod
    def _frontmost_target() -> tuple[str, int] | None:
        try:
            app = _load_appkit().NSWorkspace.sharedWorkspace().frontmostApplication()
            if app is None:
                return None
            return str(app.bundleIdentifier() or ""), int(app.processIdentifier())
        except Exception:
            return None

    @staticmethod
    def _own_process_id() -> int | None:
        try:
            app = _load_appkit().NSRunningApplication.currentApplication()
            return int(app.processIdentifier()) if app is not None else None
        except Exception:
            return None

    @staticmethod
    def _secure_field_focused() -> bool:
        """Best-effort AX check; absence of an accessibility element is not a failure."""
        try:
            ax = _load_application_services()
            focused = _ax_value(
                ax, ax.AXUIElementCreateSystemWide(), ax.kAXFocusedUIElementAttribute
            )
            role = _ax_value(ax, focused, ax.kAXRoleAttribute)
            subrole = _ax_value(ax, focused, ax.kAXSubroleAttribute)
            return role == "AXTextField" and subrole == "AXSecureTextField"
        except Exception:
            return False


def _ax_value(ax: Any, element: Any, attribute: str) -> Any:
    """Return an AX attribute from PyObjC's ``(AXError, value)`` result."""
    result = ax.AXUIElementCopyAttributeValue(element, attribute, None)
    if not isinstance(result, tuple):
        return result
    error, value = result
    if error != 0:
        raise RuntimeError(f"AX attribute read failed: {error}")
    return value
