"""Output router: where a finished transcript goes (S2-4 modes).

type   — inject into the focused window via the ladder
clipboard — copy only
both   — inject and copy
in_app — editor only (the editor always receives the text regardless)

A failed type-delivery falls back to the clipboard with a notification:
dictated text is never lost silently.
"""

from __future__ import annotations

from typing import cast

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

    @property
    def ladder(self) -> InjectionLadder:
        return self._ladder

    @Slot(str)
    def deliver(self, text: str) -> None:
        if not text:
            return
        mode = cast(str, self._settings.outputMode)
        if mode == "in_app":
            return  # the editor already has it
        if mode in ("clipboard", "both"):
            set_clipboard(text)
            self.delivered.emit("clipboard", "")
        if mode in ("type", "both"):
            ok, backend_id = self._ladder.inject(text)
            if ok:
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
                self.delivered.emit("clipboard-fallback", "")
