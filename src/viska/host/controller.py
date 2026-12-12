"""QML-facing status and lifecycle of the in-app host server (B3a, B5).

Owns the ``HostServer`` of a running GUI. It follows the ``host_enabled`` and
``host_port`` settings, surfaces start failures (busy port, missing token,
missing extra) as ``lastError`` instead of raising, and exposes plain status
for the settings view: ``running``, ``url``, ``lastError``, ``loadedModels``
and the ``requests``/``errors`` counters. The optional local-network listener
(HTTPS, pinned certificate) is exposed as ``lanEnabled``, ``lanPort``,
``lanAddress``, ``lanAddressOverride``, ``lanStatus`` (a code, never text),
``lanUrl`` and ``lanPin``; its pairing link and QR code, which contain the
token, come only from the explicit ``lanPairingLink``/``lanPairingQr`` slots.

A Viska host of this version that already answers on the port (the background service)
is reported as ``externalService`` and no second server is started.

The bearer token reaches QML only through the explicit ``revealToken``,
``copyToken`` and pairing slots; it is never logged. Registered as
``hostController``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from importlib.util import find_spec
from typing import Any

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from viska.core import secrets
from viska.core.engines.manager import EngineManager
from viska.core.models.catalog import load_catalog
from viska.core.models.controller import display_name
from viska.core.settings import SettingsService
from viska.host import lan as lan_mod
from viska.host import tls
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
    lanChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        engines: EngineManager,
        parent: QObject | None = None,
        server_factory: Callable[[EngineManager, SettingsService], Any] | None = None,
        service_probe: Callable[[int], Any] | None = None,
        clipboard: Callable[[str], bool] | None = None,
        port_owner_probe: Callable[[int], str] | None = None,
        restart_service_on_lan_change: bool = False,
    ) -> None:
        super().__init__(parent)
        # The app restarts the background service when the local-network setting changes;
        # tests leave it off so that no real service is touched.
        self._restart_service: Callable[[], None] | None = (
            self._restart_service_for_lan if restart_service_on_lan_change else None
        )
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
        settings.hostLanEnabledChanged.connect(self._on_lan_settings_changed)
        settings.hostLanPortChanged.connect(self._on_lan_settings_changed)
        settings.hostLanAddressChanged.connect(lambda _address: self.lanChanged.emit())
        self._lan_status_seen = "off"
        self._service_lan = "off"  # the background service's listener, as last probed
        # While we restart the background service it is briefly gone; never take its port then.
        self._service_restart_until = 0.0
        self._lan_prober = lan_mod.probe_certificate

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

    # -- the local-network listener ------------------------------------------------

    def _get_lan_enabled(self) -> bool:
        return self._settings.host_lan_enabled_value()

    def _set_lan_enabled(self, value: bool) -> None:
        self._settings.set_host_lan_enabled(bool(value))

    def _get_lan_port(self) -> int:
        return self._settings.host_lan_port_value()

    def _set_lan_port(self, value: int) -> None:
        self._settings.set_host_lan_port(value)

    def _get_lan_address_override(self) -> str:
        return self._settings.host_lan_address_value()

    def _set_lan_address_override(self, value: str) -> None:
        self._settings.set_host_lan_address(value)

    def _get_lan_address(self) -> str:
        return lan_mod.effective_lan_address(self._settings.host_lan_address_value()) or ""

    def _get_lan_status(self) -> str:
        """``off`` | ``running`` | ``port_busy`` | ``cert_error`` | ``error`` |
        ``host_off`` | ``service_restart``.

        With a background service the service's own listener is probed (see refresh):
        ``running`` when it presents this computer's certificate, ``service_restart`` when
        it does not serve the local network yet. ``host_off``: the local network is on but
        host mode is not running.
        """
        if self._external:
            return self._service_lan if self._settings.host_lan_enabled_value() else "off"
        if self._server is None or not self._running:
            return "host_off" if self._settings.host_lan_enabled_value() else "off"
        status = getattr(self._server, "lan_status", "off")
        return status if isinstance(status, str) else "off"

    def _get_lan_url(self) -> str:
        if not self._settings.host_lan_enabled_value():
            return ""
        port = self._settings.host_lan_port_value()
        return lan_mod.lan_url(self._get_lan_address() or None, port)

    def _get_lan_pin(self) -> str:
        pinner = getattr(self._server, "lan_pin", None)
        if self._running and pinner is not None:
            return str(pinner())
        return tls.cert_pin(tls.tls_directory() / tls.CERT_NAME) or ""

    lanEnabled = Property(bool, _get_lan_enabled, _set_lan_enabled, notify=lanChanged)
    lanPort = Property(int, _get_lan_port, _set_lan_port, notify=lanChanged)
    lanAddress = Property(str, _get_lan_address, notify=lanChanged)
    lanAddressOverride = Property(
        str, _get_lan_address_override, _set_lan_address_override, notify=lanChanged
    )
    lanStatus = Property(str, _get_lan_status, notify=lanChanged)
    lanUrl = Property(str, _get_lan_url, notify=lanChanged)
    lanPin = Property(str, _get_lan_pin, notify=lanChanged)

    def _probe_service_lan(self) -> None:
        """Ask the background service's listener for its certificate (localhost, fast)."""
        status = "off"
        if self._settings.host_lan_enabled_value():
            der = self._lan_prober(self._settings.host_lan_port_value())
            pin = tls.parse_pin(self._get_lan_pin())
            if der and pin and hmac.compare_digest(hashlib.sha256(der).digest(), pin):
                status = "running"
            else:
                status = "service_restart"
        self._service_lan = status

    def _restart_service_for_lan(self) -> None:
        """The background service reads the setting at start: restart it, then look again."""
        def work() -> None:
            from viska.host.service import restart_service

            result = restart_service()
            log.info("host_service_restart_for_lan code=%s", getattr(result, "code", ""))

        self._service_restart_until = time.monotonic() + 20
        threading.Thread(target=work, name="viska-lan-service-restart", daemon=True).start()
        for delay in (3000, 8000):
            QTimer.singleShot(delay, self.refresh)

    def _on_lan_settings_changed(self, _value: object) -> None:
        """Turning the listener on or off, or changing its port, restarts only the listener."""
        if self._external:
            self._service_lan = (
                "service_restart" if self._settings.host_lan_enabled_value() else "off"
            )
            if self._restart_service is not None:
                self._restart_service()
            self.lanChanged.emit()
            return
        if self._running and self._server is not None:
            sync = getattr(self._server, "sync_lan", None)
            if sync is not None:
                sync()
            else:  # a server without a separate listener: the whole host, as for the port
                self.stop()
                self.start()
        self.lanChanged.emit()

    @Slot(result=bool)
    def renewCertificate(self) -> bool:
        """New local-network certificate; every client paired over it must pair again.

        QML asks the user to confirm first. Python only does the work.
        """
        renew = getattr(self._server, "renew_certificate", None)
        if self._running and renew is not None:
            ok = bool(renew())
        elif (tls.tls_directory() / tls.CERT_NAME).is_file():
            try:
                tls.renew()
                ok = True
            except (OSError, ImportError):
                log.error("lan_cert_error")
                ok = False
            if ok and self._external and sys.platform.startswith("linux"):
                from viska.host.service import SYSTEMD_UNIT, _checked, _unit_path

                if _unit_path().exists():  # the background service reads the new files
                    self._service_restart_until = time.monotonic() + 20
                    _checked(["systemctl", "--user", "try-restart", SYSTEMD_UNIT])
            elif ok and self._external and self._restart_service is not None:
                self._restart_service()
        else:
            ok = False
        self.lanChanged.emit()
        return ok

    @Slot(result=str)
    def lanPairingLink(self) -> str:
        """The local-network pairing link, pin included; contains the token. "" until the
        listener has a certificate and an address."""
        token, pin, url = self._token(), self._get_lan_pin(), self._get_lan_url()
        return build_pair_link(url, token, pin) if token and pin and url else ""

    @Slot(result=str)
    def lanPairingQr(self) -> str:
        link = self.lanPairingLink()
        if not link:
            return ""
        try:
            return qr_png_data_url(link)
        except ImportError:
            log.warning("pairing_qr_unavailable")
            return ""

    @Slot(result=bool)
    def copyLanPairingLink(self) -> bool:
        link = self.lanPairingLink()
        return bool(link) and self._copy(link)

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
        self._note_lan_status()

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
        self._note_lan_status()

    def _note_lan_status(self) -> None:
        status = self._get_lan_status()
        if status != self._lan_status_seen:
            self._lan_status_seen = status
            self.lanChanged.emit()

    @Slot()
    def refresh(self) -> None:
        """Pull the loaded-model list and the request counters."""
        if self._external:
            if self._probe(self._settings.host_port_value()) is None:  # the service went away
                if time.monotonic() < self._service_restart_until:
                    return  # we are restarting it ourselves
                self._set_external(False)
                self._timer.stop()
                if self._settings.host_enabled_value():
                    self.start()
                return
            self._probe_service_lan()
            self._note_lan_status()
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
        self._note_lan_status()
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
        self._settings.hostLanEnabledChanged.disconnect(self._on_lan_settings_changed)
        self._settings.hostLanPortChanged.disconnect(self._on_lan_settings_changed)
        self.stop()
