"""Run the host as a background service: systemd --user or a launchd agent (B3c).

``install_service()``, ``uninstall_service()`` and ``service_status()`` act on the
current platform: a unit in ``~/.config/systemd/user`` driven by
``systemctl --user`` on Linux, a plist in ``~/Library/LaunchAgents`` driven by
``launchctl`` on macOS. The static copies shipped for packagers live in
``packaging/linux/viska-host.service`` and
``packaging/macos/se.idealvision.viska.host.plist``; a test keeps them in step
with what is rendered here. Results carry codes, not UI text: the settings view
(B5) translates them.
"""

from __future__ import annotations

import logging
import os
import plistlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import platformdirs

from viska.core import secrets
from viska.core.startup import no_console_subprocess_kwargs

log = logging.getLogger("viska.host")

SYSTEMD_UNIT = "viska-host.service"
LAUNCHD_LABEL = "se.idealvision.viska.host"
_TIMEOUT_S = 20


@dataclass(frozen=True)
class ServiceResult:
    ok: bool
    code: str  # ok | unsupported | not_installed | tool_missing | write_failed | command_failed
    detail: str = ""  # raw tool output, for the log or a "technical details" line


@dataclass(frozen=True)
class ServiceStatus:
    supported: bool
    installed: bool = False
    enabled: bool = False
    active: bool = False
    path: Path | None = None
    manager: str = ""  # systemd | launchd | ""


def viska_command() -> list[str]:
    """How the service starts Viska: this executable with ``--host``."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--host"]
    found = shutil.which("viska")
    if found:
        return [found, "--host"]
    return [sys.executable, "-m", "viska.cli", "--host"]


def _manager() -> str:
    if sys.platform.startswith("linux"):
        return "systemd"
    if sys.platform == "darwin":
        return "launchd"
    return ""


def _unit_path() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config) / "systemd" / "user" / SYSTEMD_UNIT


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def _systemd_quote(arg: str) -> str:
    """One ExecStart word: quote when needed, escape ``%`` and backslashes."""
    escaped = arg.replace("\\", "\\\\").replace("%", "%%").replace('"', '\\"')
    return f'"{escaped}"' if any(c in arg for c in ' \t"\'\\') else escaped


def render_systemd_unit(command: list[str]) -> str:
    return (
        "[Unit]\n"
        "Description=Viska host (speech-to-text server for your tailnet)\n"
        "Documentation=https://github.com/aeonmediagroup/viska\n"
        "\n"
        "[Service]\n"
        "Type=notify\n"
        "NotifyAccess=main\n"
        "EnvironmentFile=-%h/.config/viska/host.env\n"
        f"ExecStart={' '.join(_systemd_quote(part) for part in command)}\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "WatchdogSec=60\n"
        "TimeoutStopSec=15\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def render_launchd_plist(command: list[str]) -> bytes:
    return plistlib.dumps(
        {
            "Label": LAUNCHD_LABEL,
            "ProgramArguments": command,
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "ProcessType": "Interactive",
        }
    )


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str] | None:
    """Run a service-manager command; None if the tool does not exist."""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            check=False,
            **no_console_subprocess_kwargs(),
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timed out")


def _checked(cmd: list[str]) -> ServiceResult | None:
    """None on success, else the failure result."""
    done = _run(cmd)
    if done is None:
        return ServiceResult(False, "tool_missing", cmd[0])
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()
        log.warning("service_command_failed cmd=%s rc=%d", cmd[0], done.returncode)
        return ServiceResult(False, "command_failed", detail)
    return None


def _write(path: Path, data: str | bytes) -> ServiceResult | None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
    except OSError as exc:
        return ServiceResult(False, "write_failed", exc.strerror or str(exc))
    return None


def write_host_env(token: str) -> Path:
    """Write only the host token, atomically, with private permissions."""
    path = Path(platformdirs.user_config_dir("viska")) / "host.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".env.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(f"{secrets.HOST_TOKEN_ENV}={token}\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _launchd_domain() -> str:
    return f"gui/{os.getuid()}"


def install_service(command: list[str] | None = None) -> ServiceResult:
    """Write the service definition, then enable and start it."""
    command = command or viska_command()
    manager = _manager()
    if manager == "systemd":
        token, failure = secrets.host_token_status()
        if token is None and failure is None:
            token = secrets.rotate_host_token()
        if token is None:
            return ServiceResult(False, "write_failed", "host token unavailable")
        try:
            write_host_env(token)
        except OSError:
            return ServiceResult(False, "write_failed", "host token file unavailable")
    if manager == "systemd":
        failed = _write(_unit_path(), render_systemd_unit(command))
        if failed is None:
            failed = _checked(["systemctl", "--user", "daemon-reload"])
        if failed is None:
            failed = _checked(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
        return failed or ServiceResult(True, "ok")
    if manager == "launchd":
        path = _plist_path()
        failed = _write(path, render_launchd_plist(command))
        if failed is None:
            # Reinstalling: unload a previous definition first (fails harmlessly if none).
            _run(["launchctl", "bootout", f"{_launchd_domain()}/{LAUNCHD_LABEL}"])
            failed = _checked(["launchctl", "bootstrap", _launchd_domain(), str(path)])
        return failed or ServiceResult(True, "ok")
    return ServiceResult(False, "unsupported")


def uninstall_service() -> ServiceResult:
    """Stop and disable the service and remove its definition (idempotent)."""
    manager = _manager()
    if manager == "systemd":
        path = _unit_path()
        # Stopping a unit that was never installed fails; that is fine.
        if _run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT]) is None:
            return ServiceResult(False, "tool_missing", "systemctl")
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            return ServiceResult(False, "write_failed", exc.strerror or str(exc))
        failed = _checked(["systemctl", "--user", "daemon-reload"])
        return failed or ServiceResult(True, "ok")
    if manager == "launchd":
        path = _plist_path()
        if _run(["launchctl", "bootout", f"{_launchd_domain()}/{LAUNCHD_LABEL}"]) is None:
            return ServiceResult(False, "tool_missing", "launchctl")
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            return ServiceResult(False, "write_failed", exc.strerror or str(exc))
        return ServiceResult(True, "ok")
    return ServiceResult(False, "unsupported")


def restart_service() -> ServiceResult:
    """Restart the installed service, e.g. to make it read a renewed host token."""
    manager = _manager()
    if manager == "systemd":
        if not _unit_path().exists():
            return ServiceResult(False, "not_installed")
        failed = _checked(["systemctl", "--user", "restart", SYSTEMD_UNIT])
    elif manager == "launchd":
        if not _plist_path().exists():
            return ServiceResult(False, "not_installed")
        failed = _checked(
            ["launchctl", "kickstart", "-k", f"{_launchd_domain()}/{LAUNCHD_LABEL}"]
        )
    else:
        return ServiceResult(False, "unsupported")
    return failed or ServiceResult(True, "ok")


def upgrade_service_unit() -> bool:
    """Refresh an existing user unit without enabling one the user disabled.

    Units from 0.7.1 and earlier read the token from the keyring at start, which
    hangs while the login keyring is locked. The GUI can read the keyring, so it
    hands the token over through host.env, and a running host is restarted so the
    new unit and the newly installed code take effect.
    """
    path = _unit_path()
    if _manager() != "systemd" or not path.exists():
        return False
    desired = render_systemd_unit(viska_command())
    try:
        if path.read_text(encoding="utf-8") == desired:
            return False
    except OSError:
        pass
    host_env = Path(platformdirs.user_config_dir("viska")) / "host.env"
    if not host_env.exists():
        token = secrets.get_key(secrets.HOST_TOKEN_ACCOUNT)
        if token:
            try:
                write_host_env(token)
            except OSError:
                log.warning("host_token_file_write_failed")
    if _write(path, desired) is not None:
        return False
    _checked(["systemctl", "--user", "daemon-reload"])
    _checked(["systemctl", "--user", "try-restart", SYSTEMD_UNIT])
    log.info("host_service_unit_upgraded")
    return True


def service_status() -> ServiceStatus:
    manager = _manager()
    if manager == "systemd":
        path = _unit_path()
        if not path.exists():
            return ServiceStatus(True, path=path, manager=manager)
        enabled = _run(["systemctl", "--user", "is-enabled", SYSTEMD_UNIT])
        active = _run(["systemctl", "--user", "is-active", SYSTEMD_UNIT])
        return ServiceStatus(
            True,
            installed=True,
            enabled=enabled is not None
            and enabled.returncode == 0
            and enabled.stdout.strip() == "enabled",
            active=active is not None and active.returncode == 0,
            path=path,
            manager=manager,
        )
    if manager == "launchd":
        path = _plist_path()
        if not path.exists():
            return ServiceStatus(True, path=path, manager=manager)
        loaded = _run(["launchctl", "print", f"{_launchd_domain()}/{LAUNCHD_LABEL}"])
        running = loaded is not None and loaded.returncode == 0
        return ServiceStatus(
            True, installed=True, enabled=running, active=running, path=path, manager=manager
        )
    return ServiceStatus(False)
