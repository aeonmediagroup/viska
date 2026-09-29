"""QML-facing status and lifecycle of the in-app host server (B3a; UI is B5).

Owns the ``HostServer`` of a running GUI. It follows the ``host_enabled`` and
``host_port`` settings, surfaces start failures (busy port, missing token,
missing extra) as ``lastError`` instead of raising, and exposes plain status
for the settings view: ``running``, ``url``, ``lastError``, ``loadedModels``
and the ``requests``/``errors`` counters. Registered as ``hostController``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from viska.core.engines.manager import EngineManager
from viska.core.settings import SettingsService

log = logging.getLogger("viska.host")

REFRESH_INTERVAL_MS = 2000


class HostController(QObject):
    runningChanged = Signal()
    urlChanged = Signal()
    lastErrorChanged = Signal()
    loadedModelsChanged = Signal()
    requestsChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        engines: EngineManager,
        parent: QObject | None = None,
        server_factory: Callable[[EngineManager, SettingsService], Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._engines = engines
        self._factory = server_factory
        self._server: Any = None
        self._running = False
        self._url = ""
        self._last_error = ""
        self._loaded: list[str] = []
        self._requests = 0
        self._errors = 0
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        settings.hostEnabledChanged.connect(self._on_enabled_changed)
        settings.hostPortChanged.connect(self._on_port_changed)

    # -- properties ------------------------------------------------------------

    def _get_running(self) -> bool:
        return self._running

    def _get_url(self) -> str:
        return self._url

    def _get_last_error(self) -> str:
        return self._last_error

    def _get_loaded_models(self) -> list[str]:
        return list(self._loaded)

    def _get_requests(self) -> int:
        return self._requests

    def _get_errors(self) -> int:
        return self._errors

    running = Property(bool, _get_running, notify=runningChanged)
    url = Property(str, _get_url, notify=urlChanged)
    lastError = Property(str, _get_last_error, notify=lastErrorChanged)
    loadedModels = Property(
        "QVariantList", _get_loaded_models, notify=loadedModelsChanged  # type: ignore[arg-type]
    )
    requests = Property(int, _get_requests, notify=requestsChanged)
    errors = Property(int, _get_errors, notify=requestsChanged)

    # -- lifecycle ---------------------------------------------------------------

    def _set_error(self, message: str) -> None:
        if message != self._last_error:
            self._last_error = message
            self.lastErrorChanged.emit()

    def _on_enabled_changed(self, enabled: bool) -> None:
        if enabled:
            self.start()
        else:
            self.stop()

    def _on_port_changed(self, _port: int) -> None:
        if self._running:
            self.stop()
            self.start()

    @Slot()
    def apply(self) -> None:
        """Start or stop to match ``host_enabled`` (called once at app start)."""
        if self._settings.host_enabled_value():
            self.start()
        else:
            self.stop()

    @Slot()
    def start(self) -> None:
        if self._running:
            return
        self._set_error("")
        try:
            from viska.host.server import HostServer, HostTokenUnavailable
        except ImportError:
            self._set_error(
                self.tr(
                    "Host mode needs the optional network components. "
                    "Install them with: pip install \"viska[host]\""
                )
            )
            return
        server = (
            self._factory(self._engines, self._settings)
            if self._factory is not None
            else HostServer(self._engines, self._settings)
        )
        try:
            server.start()
        except OSError:
            log.warning("host_port_unavailable port=%d", server.port)
            self._set_error(
                self.tr(
                    "Port %1 is already in use. Choose another port for host mode."
                ).replace("%1", str(server.port))
            )
            return
        except HostTokenUnavailable:
            self._set_error(
                self.tr(
                    "No access token is available because the system keyring is not "
                    "usable. Set the VISKA_HOST_TOKEN environment variable and restart Viska."
                )
            )
            return
        except Exception:
            log.exception("host_start_failed")
            self._set_error(self.tr("The host server could not be started. See the log."))
            return
        self._server = server
        self._running = True
        self._url = f"http://127.0.0.1:{server.port}"
        self.runningChanged.emit()
        self.urlChanged.emit()
        self._timer.start()
        self.refresh()

    @Slot()
    def stop(self) -> None:
        self._set_error("")
        if not self._running:
            return
        self._timer.stop()
        server, self._server = self._server, None
        self._running = False
        self._url = ""
        if server is not None:
            server.stop()
        self.runningChanged.emit()
        self.urlChanged.emit()
        self._loaded = []
        self.loadedModelsChanged.emit()

    @Slot()
    def refresh(self) -> None:
        """Pull the loaded-model list and the request counters."""
        if self._server is None:
            return
        if not self._server.is_running:  # the server thread died on its own
            self.stop()
            self._set_error(self.tr("The host server stopped unexpectedly. See the log."))
            return
        loaded = sorted(
            str(info.key[1])
            for info in self._engines.loaded()
            if len(info.key) > 1 and info.key[0] == "local"
        )
        if loaded != self._loaded:
            self._loaded = loaded
            self.loadedModelsChanged.emit()
        stats = self._server.stats
        if (stats.requests, stats.errors) != (self._requests, self._errors):
            self._requests, self._errors = stats.requests, stats.errors
            self.requestsChanged.emit()

    def shutdown(self) -> None:
        """Stop the server for good (app exit); ignores further setting changes."""
        self._settings.hostEnabledChanged.disconnect(self._on_enabled_changed)
        self._settings.hostPortChanged.disconnect(self._on_port_changed)
        self.stop()
