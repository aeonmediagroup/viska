"""QML-facing setup for the remote GPU client: address, token, connection test.

The token flows UI -> keyring -> engine; it is never echoed back to QML (only
a has-token flag) and never logged. The address is plain settings.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from viska.core import secrets
from viska.core.engines.remote import REMOTE_HOST_ENGINE_ID, RemoteHostEngine
from viska.core.settings import SettingsService
from viska.host.pairing import parse_pair_link

HostFactory = Callable[[str, str], Any]  # (url, token) -> engine


class RemoteHostController(QObject):
    urlChanged = Signal()
    hasTokenChanged = Signal()
    testResult = Signal(bool, str)  # ok, message
    languagesChanged = Signal()
    _fetched = Signal(object)
    _refreshRequested = Signal()
    _finished = Signal(int)

    def __init__(
        self,
        settings: SettingsService,
        engine_factory: HostFactory | None = None,
        parent: QObject | None = None,
        *,
        start_timers: bool = True,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._factory = engine_factory or RemoteHostEngine
        self._served: tuple[set[str], dict[str, str]] | None = None
        self._fetch_thread: threading.Thread | None = None
        self._generation = 0
        self._fetched.connect(self._on_fetched)
        self._finished.connect(self._on_finished)
        self._refreshRequested.connect(self.refreshLanguages)
        settings.remoteHostUrlChanged.connect(lambda _url: self.urlChanged.emit())
        settings.remoteHostUrlChanged.connect(lambda _url: self._reset_languages())
        self.hasTokenChanged.connect(self._reset_languages)
        settings.engineChanged.connect(lambda _engine: self.refreshLanguages())
        if start_timers:
            self._timer = QTimer(self)
            self._timer.setInterval(120_000)
            self._timer.timeout.connect(self.refreshLanguages)
            self._timer.start()
            QTimer.singleShot(0, self.refreshLanguages)

    def _reset_languages(self) -> None:
        self._generation += 1
        if self._served is not None:
            self._served = None
            self.languagesChanged.emit()
        self.refreshLanguages()

    @Slot(object)
    def _on_fetched(self, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            return
        generation, value = result
        if generation != self._generation:
            self.refreshLanguages()
            return
        if value != self._served:
            self._served = value
            self.languagesChanged.emit()

    @Slot(int)
    def _on_finished(self, generation: int) -> None:
        self._fetch_thread = None
        if generation != self._generation:
            self.refreshLanguages()

    def served_languages(self) -> set[str] | None:
        return None if self._served is None else set(self._served[0])

    def served_models(self) -> dict[str, str]:
        return {} if self._served is None else dict(self._served[1])

    @Slot()
    def refreshLanguages(self) -> None:
        if self._settings.engine_value() != REMOTE_HOST_ENGINE_ID:
            return
        if self._fetch_thread is not None and self._fetch_thread.is_alive():
            return
        generation = self._generation
        url = self._settings.remote_host_url_value()

        def run() -> None:
            try:
                token = secrets.get_remote_host_token()
                if not url or not token:
                    return
                engine = self._factory(url, token)
                try:
                    result = engine.fetch_languages()
                finally:
                    engine.unload()
                self._fetched.emit((generation, result))
            except Exception as exc:
                logging.getLogger("viska.remote").info(
                    "remote_host_languages_error type=%s", type(exc).__name__
                )
            finally:
                self._finished.emit(generation)

        self._fetch_thread = threading.Thread(
            target=run, name="viska-remote-languages", daemon=True
        )
        self._fetch_thread.start()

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
            if ok:
                self._refreshRequested.emit()

        threading.Thread(target=run, name="viska-test-remote-host", daemon=True).start()
