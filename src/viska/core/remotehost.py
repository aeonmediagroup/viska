"""QML-facing setup for the remote GPU client: address, token, connection test.

The token flows UI -> keyring -> engine; it is never echoed back to QML (only
a has-token flag) and never logged. The address is plain settings.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core import secrets
from viska.core.engines.remote import RemoteHostEngine
from viska.core.settings import SettingsService
from viska.host.pairing import parse_pair_link

HostFactory = Callable[[str, str], Any]  # (url, token) -> engine


class RemoteHostController(QObject):
    urlChanged = Signal()
    hasTokenChanged = Signal()
    testResult = Signal(bool, str)  # ok, message

    def __init__(
        self,
        settings: SettingsService,
        engine_factory: HostFactory | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._factory = engine_factory or RemoteHostEngine
        settings.remoteHostUrlChanged.connect(lambda _url: self.urlChanged.emit())

    def _get_url(self) -> str:
        return self._settings.remote_host_url_value()

    def _set_url(self, value: str) -> None:
        self._settings.set_remote_host_url(value)

    def _get_has_token(self) -> bool:
        return bool(secrets.get_remote_host_token())

    url = Property(str, _get_url, _set_url, notify=urlChanged)
    hasToken = Property(bool, _get_has_token, notify=hasTokenChanged)

    @Slot(str, result=bool)
    def setToken(self, token: str) -> bool:
        token = token.strip()
        if not token or not secrets.set_remote_host_token(token):
            return False
        self.hasTokenChanged.emit()
        return True

    @Slot(str, result=bool)
    def applyAddress(self, text: str) -> bool:
        """Store what was typed or pasted in the address field.

        A pairing link (``viska-voice://pair?url=...&token=...``, also ``viska://``)
        fills in the address and stores the token in the keyring; True then.
        Anything else is taken as a plain address; False.
        """
        pair = parse_pair_link(text)
        if pair is None:
            self._settings.set_remote_host_url(text)
            return False
        url, token = pair
        self._settings.set_remote_host_url(url)
        if secrets.set_remote_host_token(token):
            self.hasTokenChanged.emit()
        return True

    @Slot()
    def clearToken(self) -> None:
        secrets.delete_remote_host_token()
        self.hasTokenChanged.emit()

    @Slot()
    def testConnection(self) -> None:
        """Async; the result arrives via the testResult signal."""
        url = self._settings.remote_host_url_value()
        token = secrets.get_remote_host_token()
        if not url:
            self.testResult.emit(False, self.tr("Enter the host address first."))
            return
        if not token:
            self.testResult.emit(False, self.tr("No token stored"))
            return

        def run() -> None:
            try:
                engine = self._factory(url, token)
                try:
                    ok, message = engine.test_connection()
                finally:
                    engine.unload()
            except Exception as exc:
                ok, message = False, str(exc)
            self.testResult.emit(ok, message)

        threading.Thread(target=run, name="viska-test-remote-host", daemon=True).start()
