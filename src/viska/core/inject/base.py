"""Injection ladder: startup probes, runtime fallback, upward recovery.

No single mechanism works everywhere on Wayland (D4). The ladder walks
top-down on every delivery: backends that failed earlier are re-probed
after a cool-down, so a daemon started later is picked up again
("upward recovery"). The clipboard rung at the bottom always succeeds —
dictated text is never lost silently.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Callable

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.hotkeys.base import session_type
from viska.core.status import UNPROBED, BackendStatus

REPROBE_COOLDOWN_S = 10.0
log = logging.getLogger("viska.inject")


class InjectorBackend:
    """Subclasses override probe() and inject(); both must never raise."""

    id: str = "base"
    name: str = "Base"

    def __init__(self) -> None:
        self.status: BackendStatus = UNPROBED
        self.last_probe: float = -1e9

    def probe(self) -> BackendStatus:
        raise NotImplementedError

    def inject(self, text: str) -> bool:
        raise NotImplementedError

    def inject_prepared(self, text: str) -> bool:
        """Inject after the router verified this delivery's system clipboard.

        Clipboard-based backends override this to avoid changing ownership
        again. Other backends retain their usual focus and permission checks.
        """
        return self.inject(text)

    def press_enter(self) -> bool:
        """Submit text in the target application when supported."""
        return False

    def should_demote_on_failure(self) -> bool:
        """Whether a failed delivery means this backend is technically unavailable."""
        return True

    def refresh(self, now: float | None = None, cooldown: float = REPROBE_COOLDOWN_S) -> None:
        now = time.monotonic() if now is None else now
        if now - self.last_probe >= cooldown:
            self.last_probe = now
            self.status = self.probe()


class InjectionLadder(QObject):
    statusesChanged = Signal()

    def __init__(
        self,
        backends: list[InjectorBackend],
        reprobe_cooldown: float = REPROBE_COOLDOWN_S,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._backends = backends
        self._cooldown = reprobe_cooldown
        for backend in backends:
            if backend.id == "portal-remote-desktop":
                backend.statusChanged.connect(self.statusesChanged.emit)  # type: ignore[attr-defined]

    @property
    def backends(self) -> list[InjectorBackend]:
        return list(self._backends)

    @Slot()
    def probe_all(self) -> None:
        for backend in self._backends:
            backend.last_probe = time.monotonic()
            backend.status = backend.probe()
        self.statusesChanged.emit()

    def inject(self, text: str, *, clipboard_prepared: bool = False) -> tuple[bool, str]:
        """Walk the ladder; returns (delivered, backend_id)."""
        changed = False
        try:
            for backend in self._backends:
                if not backend.status.usable:
                    old = backend.status
                    backend.refresh(cooldown=self._cooldown)
                    changed = changed or backend.status != old
                    if not backend.status.usable:
                        continue
                try:
                    injected = (
                        backend.inject_prepared(text)
                        if clipboard_prepared else backend.inject(text)
                    )
                except Exception as exc:
                    # A broken platform adapter must still reach the next rung.
                    # Do not log its body: it may contain dictated text.
                    log.warning("Injection backend=%s error=%s", backend.id, type(exc).__name__)
                    injected = False
                if injected:
                    return True, backend.id
                # Runtime failure: demote and fall through to the next rung.
                if backend.should_demote_on_failure():
                    backend.status = BackendStatus(
                        "unavailable", "last injection failed", backend.status.fix_hint
                    )
                    changed = True
            return False, ""
        finally:
            if changed:
                self.statusesChanged.emit()

    def press_enter(self, backend_id: str) -> bool:
        for backend in self._backends:
            if backend.id == backend_id:
                try:
                    time.sleep(0.08)
                    return backend.press_enter()
                except Exception as exc:
                    log.warning("Voice submit backend=%s error=%s", backend_id, type(exc).__name__)
                    return False
        return False

    def resume_portal_if_saved(self) -> None:
        for backend in self._backends:
            if backend.id == "portal-remote-desktop":
                backend.resume_if_saved()  # type: ignore[attr-defined]

    @Slot()
    def requestPortalPaste(self) -> None:
        for backend in self._backends:
            if backend.id == "portal-remote-desktop":
                backend.start()  # type: ignore[attr-defined]
                return

    def _auto_paste_backend(self) -> str:
        return next(
            (b.name for b in self._backends if b.id != "clipboard" and b.status.state == "ready"),
            "",
        )

    autoPasteReady = Property(
        bool, lambda self: bool(self._auto_paste_backend()), notify=statusesChanged
    )
    autoPasteBackend = Property(str, _auto_paste_backend, notify=statusesChanged)

    def _portal_state(self) -> str:
        for backend in self._backends:
            if backend.id == "portal-remote-desktop":
                return backend.portalState  # type: ignore[attr-defined]
        return "unavailable"

    portalState = Property(str, _portal_state, notify=statusesChanged)

    def _setup_guide(self) -> dict[str, object]:
        from viska.core.inject.setup import setup_guide

        return setup_guide()

    setupGuide = Property("QVariantMap", _setup_guide, notify=statusesChanged)  # type: ignore[arg-type]

    @Slot(result=bool)
    def enableYdotoolService(self) -> bool:
        try:
            success = (
                subprocess.run(
                    ["systemctl", "--user", "enable", "--now", "ydotool.service"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                ).returncode
                == 0
            )
        except (OSError, subprocess.TimeoutExpired):
            success = False
        self.probe_all()
        return success

    @Slot(str, result=bool)
    def copyText(self, text: str) -> bool:
        from viska.core.inject.backends import set_clipboard

        return set_clipboard(text)

    @staticmethod
    def _applicable(backend: InjectorBackend) -> bool:
        if backend.id == "ibus":
            return False
        if backend.id == "portal-remote-desktop":
            return backend.status.state != "unavailable"
        if backend.id == "xdotool" and session_type() == "wayland":
            return False
        if backend.id == "wtype" and session_type() == "wayland":
            desktop = " ".join(
                os.environ.get(key, "")
                for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
            ).lower()
            return not any(name in desktop for name in ("kde", "plasma", "gnome"))
        return True

    def statuses(self) -> list[dict[str, str | bool]]:
        return [
            {
                "id": b.id,
                "applicable": self._applicable(b),
                "name": b.name,
                "state": b.status.state,
                "detail": b.status.detail,
                "fixHint": b.status.fix_hint,
            }
            for b in self._backends
        ]

    def _get_status_list(self) -> list[dict[str, str | bool]]:
        return self.statuses()

    statusList = Property("QVariantList", _get_status_list, notify=statusesChanged)  # type: ignore[arg-type]


NotifyFn = Callable[[str, str], None]
