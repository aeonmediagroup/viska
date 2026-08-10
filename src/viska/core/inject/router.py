"""Output router: where a finished transcript goes (S2-4 modes).

type   — inject into the focused window via the ladder
clipboard — copy only
both   — inject and copy
in_app — editor only (the editor always receives the text regardless)

A failed type-delivery falls back to the clipboard with a notification:
dictated text is never lost silently.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any, cast

from PySide6.QtCore import QObject, Signal, Slot

from viska.core.inject.backends import set_clipboard
from viska.core.inject.base import InjectionLadder, NotifyFn
from viska.core.settings import SettingsService


class OutputRouter(QObject):
    delivered = Signal(str, str)  # mode used ("type"/"clipboard"/…), backend id or ""

    def __init__(
        self,
        settings: SettingsService,
        ladder: InjectionLadder,
        notify: NotifyFn | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._ladder = ladder
        self.notify = notify
        self.fallbackNotified = False
        # Returns True while Viska's own window has focus. Injecting then
        # would type into our own editor and double the text (Kubuntu
        # field test) — the editor already shows the transcript.
        self.own_window_active: Callable[[], bool] | None = None

    @property
    def ladder(self) -> InjectionLadder:
        return self._ladder

    def _self_focused(self) -> bool:
        check = self.own_window_active
        if check is None:
            return False
        try:
            return bool(check())
        except Exception:
            return False

    @Slot()
    def captureExternalTarget(self) -> None:
        """Capture the native paste target as recording stops."""
        if sys.platform not in ("darwin", "win32"):
            return
        for backend in self._ladder.backends:
            capture = getattr(backend, "capture_target", None)
            if callable(capture):
                native_backend: Any = backend
                if sys.platform == "darwin":
                    native_backend.own_window_active = self._self_focused
                capture()

    @Slot(result=bool)
    def requestMacOSAccessibility(self) -> bool:
        if sys.platform != "darwin":
            return False
        for backend in self._ladder.backends:
            request = getattr(backend, "request_access", None)
            if callable(request):
                backend.status = request()
                self._ladder.statusesChanged.emit()
                return backend.status.usable
        return False

    @Slot(result=bool)
    def openMacOSAccessibilitySettings(self) -> bool:
        if sys.platform != "darwin":
            return False
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        return QDesktopServices.openUrl(
            QUrl("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")
        )

    def _clipboard_fallback(self, text: str, clipboard_prepared: bool = False) -> None:
        if (clipboard_prepared or set_clipboard(text)) and self.notify is not None:
            from PySide6.QtCore import QCoreApplication

            shortcut = "Command+V" if sys.platform == "darwin" else "Ctrl+V"
            self.notify(
                QCoreApplication.translate("Inject", "Text copied to clipboard"),
                QCoreApplication.translate("Inject", "Paste with %1.").replace("%1", shortcut),
            )
            self.fallbackNotified = True

    def _has_native_paste_backend(self) -> bool:
        return any(
            backend.id in ("macos-paste", "windows-paste") for backend in self._ladder.backends
        )

    def _clear_native_targets(self) -> None:
        for backend in self._ladder.backends:
            clear = getattr(backend, "clear_target", None)
            if callable(clear):
                clear()

    @Slot(str)
    def deliver(self, text: str) -> None:
        self.deliverFinal(text)

    def deliverFinal(self, text: str, clipboard_prepared: bool = False) -> None:
        try:
            self._deliver_final(text, clipboard_prepared)
        finally:
            # A captured background target belongs to exactly one live
            # dictation. Never let a later file import reuse it.
            self._clear_native_targets()

    def _deliver_final(self, text: str, clipboard_prepared: bool = False) -> None:
        if not text:
            return
        self.fallbackNotified = False
        mode = cast(str, self._settings.outputMode)
        if mode == "in_app":
            return  # the editor already has it
        if (
            sys.platform in ("darwin", "win32")
            and self._has_native_paste_backend()
            and mode in ("type", "both")
        ):
            if self._self_focused() or not self._settings.autoPaste:
                self._clipboard_fallback(text, clipboard_prepared)
                self.delivered.emit("clipboard", "")
                if self._self_focused():
                    self.delivered.emit("in-app", "")
                return
            ok, backend_id = self._ladder.inject(text)
            if ok and backend_id != "clipboard":
                self.delivered.emit("type", backend_id)
            elif ok:
                self.fallbackNotified = True
                self.delivered.emit("clipboard-fallback", "")
            else:
                self._clipboard_fallback(text, clipboard_prepared)
                self.delivered.emit("clipboard-fallback", "")
            return
        if mode in ("clipboard", "both"):
            if not clipboard_prepared:
                set_clipboard(text)
            self.delivered.emit("clipboard", "")
        if mode in ("type", "both") and self._self_focused():
            # No self-injection loop: dictating into our own window must
            # not type the text a second time.
            if mode == "type" and sys.platform == "darwin":
                # macOS is clipboard-first. The self-focus guard must not
                # prevent the completed transcript from reaching Command+V.
                set_clipboard(text)
                self.delivered.emit("clipboard", "")
            self.delivered.emit("in-app", "")
            return
        if mode in ("type", "both"):
            ok, backend_id = self._ladder.inject(text)
            if ok:
                self.fallbackNotified = backend_id == "clipboard"
                self.delivered.emit("type", backend_id)
            else:
                # Bottom rung normally catches everything; this is belt and
                # braces for a clipboard-less environment.
                if set_clipboard(text) and self.notify is not None:
                    from PySide6.QtCore import QCoreApplication

                    self.notify(
                        QCoreApplication.translate("Inject", "Typing failed"),
                        QCoreApplication.translate(
                            "Inject",
                            "The text is on the clipboard instead — paste with "
                            "Ctrl+V (Ctrl+Shift+V in terminals).",
                        ),
                    )
                    self.fallbackNotified = True
                self.delivered.emit("clipboard-fallback", "")
