"""``viska --host``: run the host server without any GUI (B3b).

Builds only what serving needs: a QCoreApplication (no display, no
audio cue player, no dictation service), the settings, an
EngineManager and a HostServer. Host mode is forced on for this process
without touching ``host_enabled`` in the settings file. Runs until SIGINT or
SIGTERM, then shuts the server and the engines down cleanly.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from typing import Any

import httpx

from viska.core import secrets
from viska.core.keyring_guard import last_failure_reason

log = logging.getLogger("viska.host")

SIGNAL_POLL_MS = 200
EX_CONFIG = 78


def token_available() -> bool:
    token = secrets.get_host_token()
    if token is None:
        log.error("host_token_unavailable reason=%s",
                  last_failure_reason(secrets.HOST_TOKEN_ACCOUNT) or "no_api_key")
    return token is not None


def port_answers_health(port: int) -> bool:
    """True if something already serves ``/health`` on 127.0.0.1:``port``."""
    try:
        httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
    except httpx.HTTPError:
        return False
    return True


def run_headless(port: int | None = None) -> int:
    """Serve until SIGINT/SIGTERM. Returns the process exit code."""
    from PySide6.QtCore import QCoreApplication, QTimer

    try:
        from viska.host.server import HostServer, HostTokenUnavailable
    except ImportError:
        print(
            'viska: host mode needs the optional network components: pip install "viska[host]"',
            file=sys.stderr,
        )
        return 1
    from viska.core.engines.manager import EngineManager
    from viska.core.settings import SettingsService

    app: Any = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    settings = SettingsService(parent=app)
    chosen = port if port is not None else settings.host_port_value()
    if port_answers_health(chosen):
        print(
            f"viska: port {chosen} on 127.0.0.1 already answers /health: another Viska host "
            "(or a service) is running there. Stop it or pick another port with --port.",
            file=sys.stderr,
        )
        return 1
    if not token_available():
        return EX_CONFIG
    engines = EngineManager(
        idle_unload_seconds=settings.engine_idle_unload_minutes_value() * 60
    )
    server = HostServer(engines, settings, port=chosen)
    try:
        server.start()
    except OSError as exc:
        print(f"viska: cannot listen on 127.0.0.1:{chosen}: {exc.strerror or exc}",
              file=sys.stderr)
        engines.shutdown()
        return 1
    except HostTokenUnavailable:
        print(
            "viska: no host token: the keyring is not usable here. Set the VISKA_HOST_TOKEN "
            "environment variable (for a systemd user service: Environment= or "
            "EnvironmentFile= in the unit).",
            file=sys.stderr,
        )
        engines.shutdown()
        return EX_CONFIG
    except RuntimeError:
        log.error("host_bind_failed")
        engines.shutdown()
        return 1

    def stop(_signum: int, _frame: object) -> None:
        app.quit()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    # Python-level signal handlers only run when the interpreter gets control
    # back from the Qt event loop, so wake it up regularly.
    wake = QTimer(app)
    wake.setInterval(SIGNAL_POLL_MS)
    wake.timeout.connect(lambda: None)
    wake.start()
    lan_reported: list[str | None] = [None]

    def report_lan(status: str) -> None:
        """Print the local-network address when the listener runs (never token or link)."""
        if status == lan_reported[0]:
            return
        lan_reported[0] = status
        if status == "running":
            from viska.host.lan import effective_lan_address, lan_url

            address = effective_lan_address(settings.host_lan_address_value())
            url = lan_url(address, server.lan_port) if address else ""
            print(f"Viska host listening on the local network: "
                  f"{url or f'https://<this computer>:{server.lan_port}'}", flush=True)
        elif status != "off":
            print(f"viska: the local-network listener is not running ({status})",
                  file=sys.stderr, flush=True)

    last_mtime = [settings.path.stat().st_mtime_ns if settings.path.exists() else None]

    def reload_settings() -> None:
        mtime = settings.path.stat().st_mtime_ns if settings.path.exists() else None
        if mtime != last_mtime[0]:
            last_mtime[0] = mtime
            settings.reload_from_disk()
            engines.set_idle_unload_seconds(settings.engine_idle_unload_minutes_value() * 60)
            server.refresh_proofread()
            report_lan(server.sync_lan())

    poll = QTimer(app)
    poll.setInterval(10_000)
    poll.timeout.connect(reload_settings)
    poll.start()
    print(f"Viska host listening on http://127.0.0.1:{server.port}", flush=True)
    log.info("host_headless_ready port=%d", server.port)
    report_lan(server.lan_status)
    try:
        code = int(app.exec())
    finally:
        wake.stop()
        poll.stop()
        killer = threading.Timer(10, lambda: os._exit(1))
        killer.daemon = True
        killer.start()
        server.stop()
        engines.shutdown()
        killer.cancel()
    print("Viska host stopped", flush=True)
    return code
