"""Output router: where a finished transcript goes (S2-4 modes).

type   — inject into the focused window via the ladder
clipboard — copy only
both   — inject and copy
in_app — editor only (background delivery never appends to the editor)

A failed type-delivery falls back to the clipboard with a notification:
dictated text is never lost silently.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from PySide6.QtCore import QObject, Signal, Slot

from viska.core.hotkeys.base import session_type
from viska.core.inject.backends import prepare_clipboard_for_paste, set_clipboard
from viska.core.inject.base import InjectionLadder, NotifyFn
from viska.core.settings import SettingsService

log = logging.getLogger("viska.inject.router")


@dataclass(frozen=True)
class DeliveryResult:
    """The outcome of one final-text delivery.

    ``append_to_editor`` is deliberately independent of the output backend.
    A background dictation must never re-enter Viska's editor merely because
    the editor contains old text or the target program changes focus while the
    transcript is being produced.
    """

    mode: str
    backend_id: str = ""
    append_to_editor: bool = False
    fallback: bool = False
    external: bool = False
    clipboard_ready: bool = False


@dataclass(frozen=True)
class DeliveryContext:
    """Focus and native target captured at one recording's stop event."""

    external: bool
    native_targets: tuple[tuple[str, Any], ...] = ()
    # Per-recording override of the automatic-proofread switch; None follows
    # the setting. Set by the app shell from DictationService.toggleAlternate()
    # (Shift double-tap / ctrl+alt+shift+d) when the recording started that way.
    proofread_override: bool | None = None
    translate: bool = False  # Translate this recording instead of proofreading it.
    command_selection: str = ""  # Selected text to rewrite for this recording.
    app_id: str = ""
    submit: bool = False  # Press Enter after this recording's text was typed into another app.


class OutputRouter(QObject):
    delivered = Signal(str, str)  # mode used ("type"/"clipboard"/…), backend id or ""
    editorReady = Signal(str)  # only finals that belong in Viska's editor
    deliveryFailed = Signal(str, str)  # actionable clipboard failure, never a success claim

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
        # field test) — the editor receives an explicit signal instead.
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

    def captureExternalTarget(self) -> DeliveryContext:
        """Freeze whether this recording belongs to Viska or another app.

        Native targets are captured on macOS/Windows as before.  The
        in-app/external decision is captured on every OS, including KDE,
        because finalization/proofreading can finish after focus has changed.
        """
        external = not self._self_focused()
        if sys.platform not in ("darwin", "win32"):
            return DeliveryContext(external)
        targets: list[tuple[str, Any]] = []
        for backend in self._ladder.backends:
            capture = getattr(backend, "capture_target", None)
            if callable(capture):
                native_backend: Any = backend
                if sys.platform == "darwin":
                    native_backend.own_window_active = self._self_focused
                capture()
                take = getattr(backend, "take_target", None)
                if callable(take):
                    target = take()
                    if target is not None:
                        targets.append((backend.id, target))
        return DeliveryContext(external, tuple(targets))

    @Slot()
    def clearDeliveryContext(self) -> None:
        """Discard a target captured for a dictation that never completed."""
        self._clear_native_targets()

    def _restore_native_targets(self, context: DeliveryContext | None) -> None:
        if context is None:
            return
        targets = dict(context.native_targets)
        for backend in self._ladder.backends:
            restore = getattr(backend, "set_target", None)
            if callable(restore):
                restore(targets.get(backend.id))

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

    def _clipboard_fallback(
        self,
        text: str,
        clipboard_prepared: bool = False,
        *,
        verify_commit: bool = False,
    ) -> bool:
        """Keep a recoverable system-clipboard copy and notify when verified.

        ``verify_commit`` is used after a KDE/Wayland commit timeout.  In
        that case a bare Qt ``setText`` is not evidence that KWin owns the
        new selection yet, so retry the verified publication instead of
        falsely telling the user that Ctrl+V is safe.
        """
        copied = clipboard_prepared or (
            self._prepare_external_clipboard(text) if verify_commit else set_clipboard(text)
        )
        if copied and self.notify is not None:
            from PySide6.QtCore import QCoreApplication

            shortcut = "Command+V" if sys.platform == "darwin" else "Ctrl+V"
            self.notify(
                QCoreApplication.translate("Inject", "Text copied to clipboard"),
                QCoreApplication.translate("Inject", "Paste with %1.").replace("%1", shortcut),
            )
            self.fallbackNotified = True
        return copied

    def _prepare_external_clipboard(self, text: str) -> bool:
        """Publish an external result before attempting any input injection.

        This is deliberately independent of the optional ``autoCopy``
        preference.  A background dictation must leave the finished text in
        the system clipboard even when the selected injector cannot reach the
        target application.  KDE/Wayland additionally needs a compositor
        round-trip before ``ydotool`` can send Ctrl+V; otherwise the target
        can paste the previous clipboard selection.
        """
        if sys.platform.startswith("linux") and session_type() == "wayland":
            return prepare_clipboard_for_paste(text)
        return set_clipboard(text)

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

    def deliverFinal(
        self,
        text: str,
        clipboard_prepared: bool = False,
        context: DeliveryContext | None = None,
    ) -> DeliveryResult:
        try:
            self._restore_native_targets(context)
            result = self._deliver_final(text, clipboard_prepared, context)
        finally:
            # A captured background target belongs to exactly one live
            # dictation. Never let a later file import reuse it.
            self._clear_native_targets()
        if result.append_to_editor:
            self.editorReady.emit(text)
        log.info(
            "Delivery mode=%s external=%s backend=%s clipboard_ready=%s fallback=%s editor=%s",
            result.mode, result.external, result.backend_id or "none",
            result.clipboard_ready, result.fallback, result.append_to_editor,
        )
        return result

    def _voice_submit(self, context: DeliveryContext | None, backend_id: str) -> None:
        if context is not None and context.submit:
            ok = self._ladder.press_enter(backend_id)
            log.info("Voice submit backend=%s ok=%s", backend_id, ok)

    def _deliver_final(
        self,
        text: str,
        clipboard_prepared: bool = False,
        context: DeliveryContext | None = None,
    ) -> DeliveryResult:
        if not text:
            return DeliveryResult("empty")
        self.fallbackNotified = False
        mode = cast(str, self._settings.outputMode)
        external = context.external if context is not None else not self._self_focused()
        # "Only in app" is an explicit override: it remains useful when the
        # user starts the global hotkey while another app is active.
        if mode == "in_app":
            self.delivered.emit("in-app", "")
            return DeliveryResult(
                "in-app", append_to_editor=True, external=external,
                clipboard_ready=clipboard_prepared,
            )

        # A foreground dictation belongs to Viska.  Do not route it through
        # the injection ladder even if focus happens to change later.
        if not external:
            if mode in ("clipboard", "both"):
                if not clipboard_prepared:
                    clipboard_prepared = set_clipboard(text)
                self.delivered.emit("clipboard", "")
            elif mode == "type" and sys.platform == "darwin":
                # Preserve macOS's clipboard-first in-app workflow without
                # ever sending Command+V back into Viska.
                clipboard_prepared = clipboard_prepared or set_clipboard(text)
                self.delivered.emit("clipboard", "")
            self.delivered.emit("in-app", "")
            return DeliveryResult(
                "in-app", append_to_editor=True, external=False,
                clipboard_ready=clipboard_prepared,
            )

        # Always put a successful background dictation on the *system*
        # clipboard before trying to paste it.  Recent Segments is a separate
        # session-only list and must never become the sole copy of a result.
        # On Wayland, fail closed rather than risk sending Ctrl+V before KWin
        # has committed the new clipboard selection.
        clipboard_prepared = self._prepare_external_clipboard(text)
        if not clipboard_prepared:
            # A successful retry is a real publication: continue to paste it,
            # rather than silently stopping at the old clipboard-fallback path.
            clipboard_prepared = self._prepare_external_clipboard(text)
        if not clipboard_prepared:
            message = self.tr("Could not update the system clipboard.")
            hint = self.tr(
                "Automatic paste was not attempted. Your text remains in Recent segments "
                "if enabled. Check System-wide setup and try Copy segment again."
            )
            self.deliveryFailed.emit(message, hint)
            if self.notify is not None:
                self.notify(message, hint)
            self.fallbackNotified = True
            self.delivered.emit("clipboard-fallback", "")
            return DeliveryResult("clipboard-fallback", fallback=True, external=True)

        # The recording started outside Viska.  If the user brought Viska to
        # the foreground during transcription, never self-inject: preserve
        # the text on the system clipboard instead, while keeping the editor
        # untouched for this external delivery.
        if self._self_focused() and mode in ("type", "both"):
            self._clipboard_fallback(text, clipboard_prepared)
            self.delivered.emit("clipboard-fallback", "")
            return DeliveryResult(
                "clipboard-fallback", fallback=True, external=True, clipboard_ready=True
            )
        if (
            sys.platform in ("darwin", "win32")
            and self._has_native_paste_backend()
            and mode in ("type", "both")
        ):
            if not self._settings.autoPaste:
                self._clipboard_fallback(text, clipboard_prepared)
                self.delivered.emit("clipboard", "")
                return DeliveryResult("clipboard", external=True, clipboard_ready=True)
            ok, backend_id = self._ladder.inject(text, clipboard_prepared=True)
            if ok and backend_id != "clipboard":
                self._voice_submit(context, backend_id)
                self.delivered.emit("type", backend_id)
                return DeliveryResult("type", backend_id, external=True, clipboard_ready=True)
            elif ok:
                self.fallbackNotified = True
                self.delivered.emit("clipboard-fallback", "")
                return DeliveryResult(
                    "clipboard-fallback", fallback=True, external=True, clipboard_ready=True
                )
            else:
                self._clipboard_fallback(text, clipboard_prepared)
                self.delivered.emit("clipboard-fallback", "")
                return DeliveryResult(
                    "clipboard-fallback", fallback=True, external=True, clipboard_ready=True
                )
        if mode in ("clipboard", "both"):
            if not clipboard_prepared:
                set_clipboard(text)
            self.delivered.emit("clipboard", "")
            if mode == "clipboard":
                return DeliveryResult("clipboard", external=True, clipboard_ready=True)
        if mode in ("type", "both"):
            ok, backend_id = self._ladder.inject(text, clipboard_prepared=True)
            if ok:
                if backend_id != "clipboard":
                    self._voice_submit(context, backend_id)
                self.fallbackNotified = backend_id == "clipboard"
                self.delivered.emit("type", backend_id)
                return DeliveryResult(
                    "type", backend_id, fallback=backend_id == "clipboard", external=True,
                    clipboard_ready=True,
                )
            else:
                # Bottom rung normally catches everything; this is belt and
                # braces for an injection ladder without its clipboard rung.
                # The verified external selection above must not be replaced
                # here by a fresh, Qt-only setText on Wayland.
                if clipboard_prepared and self.notify is not None:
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
                return DeliveryResult(
                    "clipboard-fallback", fallback=True, external=True, clipboard_ready=True
                )
        return DeliveryResult(mode, external=True, clipboard_ready=True)
