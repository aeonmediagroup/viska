"""``viska --host``: run the host server without any GUI (B3b).

Builds only what serving needs: a QCoreApplication (no display, no
QtMultimedia cue player, no dictation service), the settings, an
EngineManager and a HostServer. Host mode is forced on for this process
without touching ``host_enabled`` in the settings file. Runs until SIGINT or
SIGTERM, then shuts the server and the engines down cleanly.
"""

from __future__ import annotations

import logging
import signal
import sys
from typing import Any

import httpx

log = logging.getLogger("viska.host")

SIGNAL_POLL_MS = 200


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
    print(f"Viska host listening on http://127.0.0.1:{server.port}", flush=True)
    log.info("host_headless_ready port=%d", server.port)
    try:
        code = int(app.exec())
    finally:
        wake.stop()
        server.stop()
        engines.shutdown()
    print("Viska host stopped", flush=True)
    return code
