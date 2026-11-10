"""QML-facing status and lifecycle of the in-app host server (B3a, B5).

Owns the ``HostServer`` of a running GUI. It follows the ``host_enabled`` and
``host_port`` settings, surfaces start failures (busy port, missing token,
missing extra) as ``lastError`` instead of raising, and exposes plain status
for the settings view: ``running``, ``url``, ``lastError``, ``loadedModels``
and the ``requests``/``errors`` counters. A Viska host of this version that
already answers on the port (the background service) is reported as
``externalService`` and no second server is started.

The bearer token reaches QML only through the explicit ``revealToken``,
``copyToken`` and pairing slots; it is never logged. Registered as
``hostController``.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable
from importlib.util import find_spec
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from viska.core import secrets
from viska.core.engines.manager import EngineManager
from viska.core.models.catalog import load_catalog
from viska.core.models.controller import display_name
from viska.core.settings import SettingsService
from viska.host.local_service import probe_host_service, probe_port_owner
from viska.host.pairing import build_pair_link, qr_png_data_url

log = logging.getLogger("viska.host")

LEGACY_STOP_COMMAND = "sudo systemctl disable --now viska-remote"
REFRESH_INTERVAL_MS = 2000
EXTERNAL_PROBE_TIMEOUT_S = 0.5


class HostController(QObject):
    runningChanged = Signal()
    urlChanged = Signal()
    lastErrorChanged = Signal()
    lastErrorCommandChanged = Signal()
    loadedModelsChanged = Signal()
    requestsChanged = Signal()
    externalServiceChanged = Signal()
    loadedModelsInfoChanged = Signal()
    tokenChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        engines: EngineManager,
        parent: QObject | None = None,
        server_factory: Callable[[EngineManager, SettingsService], Any] | None = None,
        service_probe: Callable[[int], Any] | None = None,
        clipboard: Callable[[str], bool] | None = None,
        port_owner_probe: Callable[[int], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._engines = engines
        self._factory = server_factory
        self._probe = service_probe or (
            lambda port: probe_host_service(port, EXTERNAL_PROBE_TIMEOUT_S)
        )
        self._clipboard = clipboard
        self._port_owner = port_owner_probe or (
            lambda port: probe_port_owner(port, EXTERNAL_PROBE_TIMEOUT_S)
        )
        self._last_error_command = ""
        self._external = False
        self._loaded_info: list[tuple[str, int, bool]] = []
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

    def _get_available(self) -> bool:
        return all(find_spec(name) is not None for name in ("starlette", "uvicorn", "wsproto"))

    def _get_external(self) -> bool:
        return self._external

    def _get_loaded_models_info(self) -> list[dict[str, Any]]:
        catalog = load_catalog()
        rows = []
        for model_id, idle, busy in self._loaded_info:
            model = catalog.by_id(model_id)
            rows.append(
                {
                    "model": model_id,
                    "name": display_name(model) if model is not None else model_id,
                    "idleSeconds": idle,
                    "busy": busy,
                }
            )
        return rows

    def _get_token_from_env(self) -> bool:
        return bool(os.environ.get(secrets.HOST_TOKEN_ENV, "").strip())

    available = Property(bool, _get_available, constant=True)
    externalService = Property(bool, _get_external, notify=externalServiceChanged)
    loadedModelsInfo = Property(
        "QVariantList", _get_loaded_models_info, notify=loadedModelsInfoChanged  # type: ignore[arg-type]
    )
    tokenFromEnvironment = Property(bool, _get_token_from_env, notify=tokenChanged)
    running = Property(bool, _get_running, notify=runningChanged)
    url = Property(str, _get_url, notify=urlChanged)
    lastError = Property(str, _get_last_error, notify=lastErrorChanged)
    lastErrorCommand = Property(
        str, lambda self: self._last_error_command, notify=lastErrorCommandChanged
    )
    loadedModels = Property(
        "QVariantList", _get_loaded_models, notify=loadedModelsChanged  # type: ignore[arg-type]
    )
    requests = Property(int, _get_requests, notify=requestsChanged)
    errors = Property(int, _get_errors, notify=requestsChanged)

    # -- lifecycle ---------------------------------------------------------------

    def _set_error(self, message: str, command: str = "") -> None:
        if command != self._last_error_command:
            self._last_error_command = command
            self.lastErrorCommandChanged.emit()
        if message != self._last_error:
            self._last_error = message
            self.lastErrorChanged.emit()

    def _on_enabled_changed(self, enabled: bool) -> None:
        if enabled:
            self.start()
        else:
            self.stop()

    def _on_port_changed(self, _port: int) -> None:
        if self._running or self._external:
            self.stop()
            self.start()

    def _set_external(self, value: bool) -> None:
        if value != self._external:
            self._external = value
            self.externalServiceChanged.emit()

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
        if self._probe(self._settings.host_port_value()) is not None:
            # The background service already serves this port: never start a second one.
            self._set_external(True)
            self._timer.start()
            return
        self._set_external(False)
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
            self._set_busy_port_error(server.port)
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

    def _set_busy_port_error(self, port: int) -> None:
        if self._port_owner(port) == "legacy_remote":
            self._set_error(
                self.tr(
                    "Port %1 is used by the old standalone Viska Remote server. "
                    "Stop it with:"
                ).replace("%1", str(port)),
                LEGACY_STOP_COMMAND,
            )
        else:
            self._set_error(
                self.tr(
                    "Port %1 is used by another program. Choose another port."
                ).replace("%1", str(port))
            )

    @Slot(result=bool)
    def copyErrorCommand(self) -> bool:
        """Copy the command shown with the last error (a non-secret hint)."""
        return bool(self._last_error_command) and self._copy(self._last_error_command)

    @Slot()
    def stop(self) -> None:
        self._set_error("")
        self._set_external(False)
        if not self._running:
            self._timer.stop()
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
        if self._external:
            if self._probe(self._settings.host_port_value()) is None:  # the service went away
                self._set_external(False)
                self._timer.stop()
                if self._settings.host_enabled_value():
                    self.start()
            return
        if self._server is None:
            return
        if not self._server.is_running:  # the server thread died on its own
            self.stop()
            self._set_error(self.tr("The host server stopped unexpectedly. See the log."))
            return
        infos = [
            info for info in self._engines.loaded() if len(info.key) > 1 and info.key[0] == "local"
        ]
        loaded = sorted(str(info.key[1]) for info in infos)
        if loaded != self._loaded:
            self._loaded = loaded
            self.loadedModelsChanged.emit()
        rows = sorted(
            (
                str(info.key[1]),
                int(info.idle_seconds // 10 * 10 if info.idle_seconds < 60
                    else info.idle_seconds // 60 * 60),
                info.busy,
            )
            for info in infos
        )
        if rows != self._loaded_info:
            self._loaded_info = rows
            self.loadedModelsInfoChanged.emit()
        stats = self._server.stats
        if (stats.requests, stats.errors) != (self._requests, self._errors):
            self._requests, self._errors = stats.requests, stats.errors
            self.requestsChanged.emit()

    # -- token and pairing (the secret leaves only through these slots) ---------------

    def _token(self) -> str:
        return secrets.ensure_host_token() or ""

    def _copy(self, text: str) -> bool:
        if self._clipboard is not None:
            return self._clipboard(text)
        from viska.core.inject.backends import set_clipboard

        return set_clipboard(text)

    @Slot(result=str)
    def revealToken(self) -> str:
        """The host token, for the "Show" button. Creates one if none exists yet."""
        return self._token()

    @Slot(result=bool)
    def copyToken(self) -> bool:
        token = self._token()
        return bool(token) and self._copy(token)

    @Slot(result=bool)
    def rotateToken(self) -> bool:
        """Replace the token; every paired device must be paired again."""
        if self._get_token_from_env():
            return False  # VISKA_HOST_TOKEN wins over the keyring: rotating would do nothing
        rotate = getattr(self._server, "rotate_token", None)
        token = rotate() if self._running and rotate is not None else secrets.rotate_host_token()
        if token is None:
            return False
        if sys.platform.startswith("linux"):
            # The systemd unit reads the token from host.env, not from the keyring.
            from viska.host.service import write_host_env

            try:
                write_host_env(token)
                from viska.host.service import SYSTEMD_UNIT, _checked, _unit_path

                if _unit_path().exists():
                    _checked(["systemctl", "--user", "try-restart", SYSTEMD_UNIT])
            except OSError:
                log.warning("host_token_file_write_failed")
        log.info("host_token_rotated")
        self.tokenChanged.emit()
        return True

    @Slot(str, result=str)
    def pairingLink(self, public_url: str) -> str:
        """``viska-voice://pair?...`` for ``public_url``; contains the token."""
        token = self._token()
        return build_pair_link(public_url, token) if token and public_url else ""

    @Slot(str, result=str)
    def pairingQr(self, public_url: str) -> str:
        """The pairing link as a PNG data URL; "" if it cannot be made."""
        link = self.pairingLink(public_url)
        if not link:
            return ""
        try:
            return qr_png_data_url(link)
        except ImportError:
            log.warning("pairing_qr_unavailable")
            return ""

    @Slot(str, result=bool)
    def copyPairingLink(self, public_url: str) -> bool:
        link = self.pairingLink(public_url)
        return bool(link) and self._copy(link)

    def shutdown(self) -> None:
        """Stop the server for good (app exit); ignores further setting changes."""
        self._settings.hostEnabledChanged.disconnect(self._on_enabled_changed)
        self._settings.hostPortChanged.disconnect(self._on_port_changed)
        self.stop()
