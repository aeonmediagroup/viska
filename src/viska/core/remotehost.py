"""QML-facing setup for the remote GPU client: address, token, connection test.

The token flows UI -> keyring -> engine; it is never echoed back to QML (only
a has-token flag) and never logged. The address is plain settings. A host on the
local network is pinned (``pinned``): the pin comes from the pairing link, the token
is then kept per pin, so a new address keeps both.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Any

import httpx
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from viska.core import secrets
from viska.core.engines.remote import REMOTE_HOST_ENGINE_ID, RemoteHostEngine
from viska.core.hostclient import host_http_client
from viska.core.settings import SettingsService, normalize_remote_host_url
from viska.host.pairing import parse_pair_link

HostFactory = Callable[..., Any]  # (url, token[, pin=...]) -> engine; pin only when pinned


class RemoteHostController(QObject):
    urlChanged = Signal()
    pinnedChanged = Signal()
    testCodeChanged = Signal()
    hasTokenChanged = Signal()
    addressErrorChanged = Signal()
    proofreadStatusChanged = Signal()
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
        self._address_error = ""
        self._test_code = ""
        self._proofread_status = ""
        self._fetch_thread: threading.Thread | None = None
        self._generation = 0
        self._fetched.connect(self._on_fetched)
        self._finished.connect(self._on_finished)
        self._refreshRequested.connect(self.refreshLanguages)
        settings.remoteHostUrlChanged.connect(lambda _url: self.urlChanged.emit())
        settings.remoteHostUrlChanged.connect(lambda _url: self.hasTokenChanged.emit())
        settings.remoteHostUrlChanged.connect(lambda _url: self._reset_languages())
        settings.remoteHostPinChanged.connect(lambda _pin: self.pinnedChanged.emit())
        settings.remoteHostPinChanged.connect(lambda _pin: self.hasTokenChanged.emit())
        settings.remoteHostPinChanged.connect(lambda _pin: self._reset_languages())
        self.hasTokenChanged.connect(self._reset_languages)
        settings.engineChanged.connect(lambda _engine: self.refreshLanguages())
        if start_timers:
            self._timer = QTimer(self)
            self._timer.setInterval(120_000)
            self._timer.timeout.connect(self.refreshLanguages)
            self._timer.start()
            QTimer.singleShot(0, self.refreshLanguages)

    def _new_engine(self, url: str, token: str, pin: str | None) -> Any:
        return self._factory(url, token, pin=pin) if pin else self._factory(url, token)

    def _reset_languages(self) -> None:
        self._generation += 1
        if self._served is not None:
            self._served = None
            self.languagesChanged.emit()
        self._set_proofread_status("")
        self.refreshLanguages()

    @Slot(object)
    def _on_fetched(self, result: object) -> None:
        if not isinstance(result, tuple) or len(result) != 3:
            return
        generation, value, status = result
        if generation != self._generation:
            self.refreshLanguages()
            return
        if value != self._served:
            self._served = value
            self.languagesChanged.emit()
        self._set_proofread_status(status)

    @Slot(int)
    def _on_finished(self, generation: int) -> None:
        self._fetch_thread = None
        if generation != self._generation:
            self.refreshLanguages()

    def _set_proofread_status(self, status: str) -> None:
        if status != self._proofread_status:
            self._proofread_status = status
            self.proofreadStatusChanged.emit()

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
        pin = self._settings.remote_host_pin_value() or None
        previous = self._served

        def run() -> None:
            try:
                if not url:
                    self._fetched.emit((generation, None, ""))
                    return
                engine = None
                try:
                    token = secrets.get_remote_host_token(url, pin)
                except Exception:
                    token = None
                if token:
                    with contextlib.suppress(Exception):
                        engine = self._new_engine(url, token, pin)
                elif self._factory is not RemoteHostEngine:
                    # An injected factory can provide a test transport without a token.
                    with contextlib.suppress(Exception):
                        engine = self._new_engine(url, "", pin)
                try:
                    with host_http_client(url, "", pin, httpx.Timeout(5.0, connect=3.0),
                                          transport=getattr(engine, "_transport", None)) as client:
                        response = client.get("/health")
                        response.raise_for_status()
                        health = response.json()
                    status = ("ok" if health.get("proofread") is True else
                              health.get("proofread_reason") or "disabled")
                    if not isinstance(status, str):
                        status = "disabled"
                except Exception:
                    status = ""
                if engine is not None:
                    try:
                        result = engine.fetch_languages() if token else None
                    except Exception as exc:
                        logging.getLogger("viska.remote").info(
                            "remote_host_languages_error type=%s", type(exc).__name__
                        )
                        result = previous
                    finally:
                        engine.unload()
                else:
                    result = None
                self._fetched.emit((generation, result, status))
            except Exception as exc:
                self._fetched.emit((generation, previous, ""))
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
        self.applyAddress(value)

    def _get_has_token(self) -> bool:
        return bool(secrets.get_remote_host_token(
            self._settings.remote_host_url_value(), self._settings.remote_host_pin_value() or None
        ))

    url = Property(str, _get_url, _set_url, notify=urlChanged)
    hasToken = Property(bool, _get_has_token, notify=hasTokenChanged)
    pinned = Property(bool, lambda self: bool(self._settings.remote_host_pin_value()),
                      notify=pinnedChanged)
    # The error code of the last failed connection test ("" when it passed): pin_mismatch,
    # lan_timeout, auth, unreachable, ...; QML translates it.
    testCode = Property(str, lambda self: self._test_code, notify=testCodeChanged)
    addressError = Property(str, lambda self: self._address_error, notify=addressErrorChanged)
    proofreadStatus = Property(str, lambda self: self._proofread_status,
                               notify=proofreadStatusChanged)

    def _set_address_error(self, message: str) -> None:
        if message != self._address_error:
            self._address_error = message
            self.addressErrorChanged.emit()

    def _set_test_code(self, code: str) -> None:
        if code != self._test_code:
            self._test_code = code
            self.testCodeChanged.emit()

    @Slot(str, result=bool)
    def setToken(self, token: str) -> bool:
        token = token.strip()
        url = self._settings.remote_host_url_value()
        pin = self._settings.remote_host_pin_value() or None
        if not url or not token or not secrets.set_remote_host_token(url, token, pin):
            return False
        self.hasTokenChanged.emit()
        return True

    @Slot(str, result=bool)
    def applyAddress(self, text: str) -> bool:
        """Store what was typed or pasted in the address field.

        A pairing link (``viska-voice://pair?url=...&token=...``, also ``viska://``)
        fills in the address and stores the token in the keyring; True then. A link with
        ``&pin=`` also stores the pin and keeps the token per pin; a link without one
        clears the pin. Anything else is taken as a plain address (a pinned host keeps
        its pin and token while the address changes; False).
        """
        pair = parse_pair_link(text)
        if pair is None:
            if text.strip() and not normalize_remote_host_url(text):
                self._set_address_error(self.tr(
                    "The address must start with https:// (or http:// on a private network)."
                ))
                return False
            self._set_address_error("")
            self._settings.set_remote_host_url(text)
            return False
        self._set_address_error("")
        # Token first, then the pin, then the address: each step is complete when the next
        # one triggers a refresh.
        stored = secrets.set_remote_host_token(pair.url, pair.token, pair.pin)
        self._settings.set_remote_host_pin(pair.pin or "")
        self._settings.set_remote_host_url(pair.url)
        if stored:
            self.hasTokenChanged.emit()
        return True

    @Slot()
    def clearToken(self) -> None:
        url = self._settings.remote_host_url_value()
        if not url:
            return
        secrets.delete_remote_host_token(url, self._settings.remote_host_pin_value() or None)
        self.hasTokenChanged.emit()

    @Slot()
    def testConnection(self) -> None:
        """Async; the result arrives via the testResult signal."""
        url = self._settings.remote_host_url_value()
        pin = self._settings.remote_host_pin_value() or None
        token = secrets.get_remote_host_token(url, pin)
        if not url:
            self._set_test_code("config")
            self.testResult.emit(False, self.tr("Enter the host address first."))
            return
        if not token:
            self._set_test_code("config")
            self.testResult.emit(False, self.tr("No token stored"))
            return

        def run() -> None:
            code = ""
            try:
                engine = self._new_engine(url, token, pin)
                try:
                    ok, message = engine.test_connection()
                    code = "" if ok else str(getattr(engine, "last_error_kind", "") or "error")
                finally:
                    engine.unload()
            except Exception as exc:
                ok, message = False, str(exc)
                code = "error"
            self._set_test_code(code)
            self.testResult.emit(ok, message)
            if ok:
                self._refreshRequested.emit()

        threading.Thread(target=run, name="viska-test-remote-host", daemon=True).start()
