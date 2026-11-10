"""Host service files: systemd --user and launchd (subprocess and paths mocked)."""

from __future__ import annotations

import plistlib
import subprocess
from pathlib import Path

import pytest

from viska.host import service

ROOT = Path(__file__).resolve().parents[1]


class Recorder:
    """Stands in for subprocess.run; scripted return codes per command prefix."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.codes: dict[tuple[str, ...], tuple[int, str, str]] = {}
        self.missing = False

    def __call__(self, cmd, **kwargs):
        if self.missing:
            raise FileNotFoundError(cmd[0])
        self.calls.append(list(cmd))
        for prefix, (code, out, err) in self.codes.items():
            if tuple(cmd[: len(prefix)]) == prefix:
                return subprocess.CompletedProcess(cmd, code, out, err)
        return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def linux(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(service, "_manager", lambda: "systemd")
    monkeypatch.setattr(service.secrets, "host_token_status",
                        lambda: ("fake-host-token", None))
    monkeypatch.setattr(service.platformdirs, "user_config_dir",
                        lambda _name: str(tmp_path / "viska"))
    monkeypatch.setattr(service, "_unit_path", lambda: tmp_path / "systemd" / "user" / "u.service")
    monkeypatch.setattr(service.subprocess, "run", rec)
    return rec, tmp_path / "systemd" / "user" / "u.service"


@pytest.fixture
def mac(tmp_path, monkeypatch):
    rec = Recorder()
    plist = tmp_path / "LaunchAgents" / "se.idealvision.viska.host.plist"
    monkeypatch.setattr(service, "_manager", lambda: "launchd")
    monkeypatch.setattr(service, "_plist_path", lambda: plist)
    monkeypatch.setattr(service.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(service.subprocess, "run", rec)
    return rec, plist


CMD = ["/usr/bin/viska", "--host"]


def test_install_writes_the_unit_and_enables_it(linux):
    rec, path = linux
    result = service.install_service(CMD)
    assert result == service.ServiceResult(True, "ok")
    text = path.read_text()
    assert "ExecStart=/usr/bin/viska --host\n" in text
    assert "Restart=always" in text and "WantedBy=default.target" in text
    assert rec.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", "viska-host.service"],
    ]


def test_unit_quotes_awkward_paths():
    unit = service.render_systemd_unit(["/opt/My Apps/viska 100%", "--host"])
    assert 'ExecStart="/opt/My Apps/viska 100%%" --host\n' in unit


def test_install_does_not_rotate_token_on_keyring_error(linux, monkeypatch):
    rec, path = linux
    monkeypatch.setattr(service.secrets, "host_token_status",
                        lambda: (None, "keyring_error"))
    monkeypatch.setattr(service.secrets, "rotate_host_token",
                        lambda: pytest.fail("must not rotate"))
    assert not service.install_service(CMD).ok
    assert not path.exists() and rec.calls == []


def test_install_reports_a_failing_systemctl(linux):
    rec, _path = linux
    rec.codes[("systemctl", "--user", "enable")] = (1, "", "Failed to connect to bus")
    result = service.install_service(CMD)
    assert not result.ok and result.code == "command_failed"
    assert "bus" in result.detail


def test_install_without_systemctl(linux):
    rec, _path = linux
    rec.missing = True
    result = service.install_service(CMD)
    assert (result.ok, result.code) == (False, "tool_missing")


def test_install_write_failure(linux, monkeypatch):
    _rec, path = linux
    path.parent.parent.write_text("a file where a directory should be")
    result = service.install_service(CMD)
    assert (result.ok, result.code) == (False, "write_failed")


def test_uninstall_removes_unit_and_is_idempotent(linux):
    rec, path = linux
    service.install_service(CMD)
    rec.calls.clear()
    assert service.uninstall_service().ok
    assert not path.exists()
    assert rec.calls == [
        ["systemctl", "--user", "disable", "--now", "viska-host.service"],
        ["systemctl", "--user", "daemon-reload"],
    ]
    rec.codes[("systemctl", "--user", "disable")] = (1, "", "unit does not exist")
    assert service.uninstall_service().ok  # nothing to remove is not an error


def test_status_tracks_the_unit_and_systemctl_answers(linux):
    rec, _path = linux
    status = service.service_status()
    assert status.supported and not status.installed and status.manager == "systemd"
    service.install_service(CMD)
    rec.codes[("systemctl", "--user", "is-enabled")] = (0, "enabled\n", "")
    rec.codes[("systemctl", "--user", "is-active")] = (3, "inactive\n", "")
    status = service.service_status()
    assert (status.installed, status.enabled, status.active) == (True, True, False)
    rec.codes[("systemctl", "--user", "is-active")] = (0, "active\n", "")
    assert service.service_status().active is True


def test_launchd_install_uninstall_and_status(mac):
    rec, plist = mac
    assert service.install_service(CMD).ok
    data = plistlib.loads(plist.read_bytes())
    assert data["Label"] == "se.idealvision.viska.host"
    assert data["ProgramArguments"] == CMD and data["RunAtLoad"] is True
    assert rec.calls[-1] == ["launchctl", "bootstrap", "gui/501", str(plist)]
    assert service.service_status().active is True
    rec.codes[("launchctl", "print")] = (113, "", "not found")
    status = service.service_status()
    assert status.installed and not status.active
    assert service.uninstall_service().ok
    assert not plist.exists()
    assert ["launchctl", "bootout", "gui/501/se.idealvision.viska.host"] in rec.calls


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr(service, "_manager", lambda: "")
    assert service.service_status() == service.ServiceStatus(False)
    assert service.install_service(CMD).code == "unsupported"
    assert service.uninstall_service().code == "unsupported"


def test_default_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert service._unit_path() == tmp_path / "cfg" / "systemd" / "user" / "viska-host.service"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setattr(service.Path, "home", lambda: tmp_path)
    assert service._unit_path() == tmp_path / ".config/systemd/user/viska-host.service"
    assert service._plist_path() == (
        tmp_path / "Library/LaunchAgents/se.idealvision.viska.host.plist"
    )


def test_command_prefers_the_viska_executable(monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: "/usr/bin/viska")
    assert service.viska_command() == ["/usr/bin/viska", "--host"]
    monkeypatch.setattr(service.shutil, "which", lambda name: None)
    command = service.viska_command()
    assert command[1:] == ["-m", "viska.cli", "--host"]


# -- the static copies shipped to packagers match what is rendered ------------------
def test_packaged_systemd_unit_matches_the_rendered_one():
    packaged = (ROOT / "packaging/linux/viska-host.service").read_text()
    body = "".join(
        line + "\n" for line in packaged.splitlines() if not line.startswith("#")
    ).lstrip("\n")
    assert body == service.render_systemd_unit(["viska", "--host"])
    assert "loginctl enable-linger" in packaged


def test_packaged_launchd_plist_matches_the_rendered_one():
    packaged = plistlib.loads(
        (ROOT / "packaging/macos/se.idealvision.viska.host.plist").read_bytes()
    )
    rendered = plistlib.loads(
        service.render_launchd_plist(["/Applications/Viska.app/Contents/MacOS/Viska", "--host"])
    )
    assert packaged == rendered


def test_restart_systemd_user_service(linux):
    rec, unit = linux
    assert service.restart_service() == service.ServiceResult(False, "not_installed")
    unit.parent.mkdir(parents=True)
    unit.write_text("x")
    assert service.restart_service().ok
    assert rec.calls == [["systemctl", "--user", "restart", service.SYSTEMD_UNIT]]


def test_restart_launchd_agent(mac):
    rec, plist = mac[0], mac[1]
    assert service.restart_service().code == "not_installed"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(b"x")
    assert service.restart_service().ok
    assert rec.calls[0][:3] == ["launchctl", "kickstart", "-k"]
    assert rec.calls[0][3].endswith("/" + service.LAUNCHD_LABEL)


def test_restart_reports_failures_and_missing_tools(linux):
    rec, unit = linux
    unit.parent.mkdir(parents=True)
    unit.write_text("x")
    rec.codes[("systemctl", "--user", "restart")] = (1, "", "Unit not found")
    assert service.restart_service().code == "command_failed"
    rec.missing = True
    assert service.restart_service().code == "tool_missing"


def test_restart_on_an_unsupported_platform(monkeypatch):
    monkeypatch.setattr(service, "_manager", lambda: "")
    assert service.restart_service().code == "unsupported"
