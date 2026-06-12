"""Shared backend-status contract (D-error philosophy in ARCHITECTURE.md).

Every platform backend — hotkeys and injection alike — reports one of
ready | degraded | unavailable(reason, fix_hint). The settings UI
renders these live; missing plumbing never crashes the app.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BackendStatus:
    state: str  # "ready" | "degraded" | "unavailable"
    detail: str = ""
    fix_hint: str = ""

    @property
    def usable(self) -> bool:
        return self.state in ("ready", "degraded")


UNPROBED = BackendStatus("unavailable", "not probed yet")
