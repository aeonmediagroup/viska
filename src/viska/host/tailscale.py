"""Publish the host on the tailnet with ``tailscale serve`` (host mode B5).

Qt-free. The host itself only listens on 127.0.0.1 (docs/ARCHITECTURE.md D14);
``tailscale serve`` puts TLS in front of it and makes it reachable at
``https://<machine>.<tailnet>.ts.net[:port]`` for the devices of the tailnet
only. Every call goes through an injectable ``Runner`` so tests need no
tailscale binary. Results carry codes, not UI text: the settings view
translates them. Tailscale output is only used for classification and is
never logged (it can contain the machine name).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from viska.core.startup import no_console_subprocess_kwargs

TIMEOUT_S = 15.0
HTTPS_PORT = 443
PUBLIC_PORTS = (443, 8443, 10000)  # the only ports `tailscale serve --https` accepts
DEFAULT_PUBLIC_PORT = 8443
OPERATOR_COMMAND = "sudo tailscale set --operator=$USER"
DNS_ADMIN_URL = "https://login.tailscale.com/admin/dns"

_MACOS_APP_CLI = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")


@dataclass(frozen=True)
class CommandOutput:
    returncode: int
    stdout: str = ""
    stderr: str = ""


# (argv, timeout seconds) -> output. Raises FileNotFoundError when the tool is
# missing and subprocess.TimeoutExpired on a timeout.
Runner = Callable[[list[str], float], CommandOutput]


@dataclass(frozen=True)
class TailscaleResult:
    """``code``: ok | tool_missing | access_denied | https_disabled | serve_disabled |
    not_connected | timeout | no_dns_name | port_in_use | command_failed."""

    ok: bool
    code: str
    url: str = ""  # the public URL after a successful publish
    detail: str = ""  # a link mentioned by tailscale (serve_disabled) or the target
    # that already occupies the public port (port_in_use), else ""


def find_tailscale() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    if sys.platform == "darwin" and _MACOS_APP_CLI.exists():
        return str(_MACOS_APP_CLI)
    return None


def default_runner(argv: list[str], timeout: float) -> CommandOutput:
    done = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **no_console_subprocess_kwargs(),
    )
    return CommandOutput(done.returncode, done.stdout or "", done.stderr or "")


def public_url(dns_name: str, port: int) -> str:
    """The address ``tailscale serve --https=<port>`` makes reachable."""
    host = dns_name.strip().rstrip(".")
    return f"https://{host}" if port == HTTPS_PORT else f"https://{host}:{port}"


def parse_dns_name(status_json: str) -> str | None:
    """``Self.DNSName`` of ``tailscale status --json`` without the trailing dot."""
    try:
        data = json.loads(status_json)
        name = data["Self"]["DNSName"]
    except (ValueError, KeyError, TypeError):
        return None
    name = name.strip().rstrip(".") if isinstance(name, str) else ""
    return name or None


def _serve_entries(serve_json: str) -> list[tuple[str, int, str]]:
    """(dns name, public port, target) for every web entry of ``serve status --json``.
    The target is the proxy URL, else a short description of the handler."""
    try:
        web = json.loads(serve_json).get("Web") or {}
    except (ValueError, AttributeError):
        return []
    entries: list[tuple[str, int, str]] = []
    for hostport, config in (web.items() if isinstance(web, dict) else []):
        name, _, listen = str(hostport).rpartition(":")
        handlers = config.get("Handlers") if isinstance(config, dict) else None
        if not (name and listen.isdigit() and isinstance(handlers, dict)):
            continue
        targets = []
        for handler in handlers.values():
            handler = handler if isinstance(handler, dict) else {}
            targets.append(
                str(handler.get("Proxy") or handler.get("Path") or handler.get("Text") or "?")
            )
        entries.append((name, int(listen), ", ".join(targets)))
    return entries


def _ours(target: str, host_port: int) -> bool:
    return target.rstrip("/") in (f"http://127.0.0.1:{host_port}", f"http://localhost:{host_port}")


def parse_published_url(serve_json: str, host_port: int, public_port: int) -> str | None:
    """The public URL if ``public_port`` already proxies to our loopback port."""
    for name, listen, target in _serve_entries(serve_json):
        if listen == public_port and _ours(target, host_port):
            return public_url(name, listen)
    return None


def parse_conflict(serve_json: str, host_port: int, public_port: int) -> str | None:
    """What already occupies ``public_port`` if it is not our own host, else None."""
    for _name, listen, target in _serve_entries(serve_json):
        if listen == public_port and not _ours(target, host_port):
            return target
    return None


_URL = re.compile(r"https://[^\s\"'<>]+")


def classify_error(output: str) -> tuple[str, str]:
    """(code, link) for the text a failed tailscale command printed."""
    text = output.lower()
    link = next(iter(_URL.findall(output)), "")
    if (
        "access denied" in text
        or "must be root" in text
        or "permission denied" in text
        or "--operator" in text
        or "sudo tailscale" in text
    ):
        return "access_denied", ""
    if "serve is not enabled" in text or "serve not enabled" in text:
        return "serve_disabled", link
    if "https" in text and ("not enabled" in text or "disabled" in text or "certificate" in text):
        return "https_disabled", ""
    if (
        "logged out" in text
        or "needslogin" in text
        or "not logged in" in text
        or "tailscale is stopped" in text
        or "tailscaled" in text
        or "failed to connect to local" in text
    ):
        return "not_connected", ""
    return "command_failed", ""


def operator_hint() -> str:
    """The one-time command that lets your own user run ``tailscale serve``."""
    return OPERATOR_COMMAND


class Tailscale:
    def __init__(
        self,
        run: Runner = default_runner,
        locate: Callable[[], str | None] = find_tailscale,
    ) -> None:
        self._run = run
        self._locate = locate

    def available(self) -> bool:
        return self._locate() is not None

    def _call(self, args: list[str]) -> CommandOutput | TailscaleResult:
        binary = self._locate()
        if binary is None:
            return TailscaleResult(False, "tool_missing")
        try:
            return self._run([binary, *args], TIMEOUT_S)
        except FileNotFoundError:
            return TailscaleResult(False, "tool_missing")
        except subprocess.TimeoutExpired:
            return TailscaleResult(False, "timeout")

    def _failure(self, done: CommandOutput) -> TailscaleResult:
        code, link = classify_error(f"{done.stderr}\n{done.stdout}")
        return TailscaleResult(False, code, detail=link)

    def dns_name(self) -> TailscaleResult:
        """The machine's ts.net name; ``url`` holds the bare name on success."""
        done = self._call(["status", "--json"])
        if isinstance(done, TailscaleResult):
            return done
        # `status --json` prints usable JSON even when logged out (BackendState).
        name = parse_dns_name(done.stdout)
        if done.returncode != 0 and name is None:
            return self._failure(done)
        if name is None:
            return TailscaleResult(False, "no_dns_name")
        try:
            state = json.loads(done.stdout).get("BackendState", "Running")
        except (ValueError, AttributeError):
            state = "Running"
        if state in ("NeedsLogin", "Stopped", "NoState"):
            return TailscaleResult(False, "not_connected")
        return TailscaleResult(True, "ok", url=name)

    def _serve_status(self) -> str | None:
        done = self._call(["serve", "status", "--json"])
        if isinstance(done, TailscaleResult) or done.returncode != 0:
            return None
        return done.stdout

    def conflict(self, host_port: int, public_port: int) -> str | None:
        """The target that already occupies ``public_port`` (not our host), if any."""
        status = self._serve_status()
        return parse_conflict(status, host_port, public_port) if status else None

    def publish(
        self, host_port: int, public_port: int = DEFAULT_PUBLIC_PORT, force: bool = False
    ) -> TailscaleResult:
        """``tailscale serve --bg --https=<public_port> http://127.0.0.1:<host_port>``.

        Refuses (``port_in_use``, the occupying target in ``detail``) when something else
        is already served on the public port, unless ``force``."""
        if not force:
            other = self.conflict(host_port, public_port)
            if other is not None:
                return TailscaleResult(False, "port_in_use", detail=other)
        done = self._call(
            ["serve", "--bg", f"--https={public_port}", f"http://127.0.0.1:{host_port}"]
        )
        if isinstance(done, TailscaleResult):
            return done
        if done.returncode != 0:
            return self._failure(done)
        name = self.dns_name()
        if not name.ok:
            return TailscaleResult(False, name.code)
        return TailscaleResult(True, "ok", url=public_url(name.url, public_port))

    def unpublish(self, public_port: int = DEFAULT_PUBLIC_PORT) -> TailscaleResult:
        """``tailscale serve --https=<public_port> off``."""
        done = self._call(["serve", f"--https={public_port}", "off"])
        if isinstance(done, TailscaleResult):
            return done
        if done.returncode != 0:
            return self._failure(done)
        return TailscaleResult(True, "ok")

    def published(self, host_port: int, public_port: int = DEFAULT_PUBLIC_PORT) -> str | None:
        """The public URL if the host is already published on ``public_port``, else None."""
        status = self._serve_status()
        return parse_published_url(status, host_port, public_port) if status else None
