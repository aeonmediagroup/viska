"""Injection ladder: startup probes, runtime fallback, upward recovery.

No single mechanism works everywhere on Wayland (D4). The ladder walks
top-down on every delivery: backends that failed earlier are re-probed
after a cool-down, so a daemon started later is picked up again
("upward recovery"). The clipboard rung at the bottom always succeeds —
dictated text is never lost silently.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.status import UNPROBED, BackendStatus

REPROBE_COOLDOWN_S = 10.0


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

    @property
    def backends(self) -> list[InjectorBackend]:
        return list(self._backends)

    @Slot()
    def probe_all(self) -> None:
        for backend in self._backends:
            backend.last_probe = time.monotonic()
            backend.status = backend.probe()
        self.statusesChanged.emit()

    def inject(self, text: str) -> tuple[bool, str]:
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
                if backend.inject(text):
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

    def statuses(self) -> list[dict[str, str]]:
        return [
            {
                "id": b.id,
                "name": b.name,
                "state": b.status.state,
                "detail": b.status.detail,
                "fixHint": b.status.fix_hint,
            }
            for b in self._backends
        ]

    def _get_status_list(self) -> list[dict[str, str]]:
        return self.statuses()

    statusList = Property("QVariantList", _get_status_list, notify=statusesChanged)  # type: ignore[arg-type]


NotifyFn = Callable[[str, str], None]
