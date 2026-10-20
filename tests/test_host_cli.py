"""`viska --host`: parsing, and the real headless process end to end (B3b)."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from viska import cli
from viska.host import headless

TOKEN = "cli-test-token-0123456789abcdef"
SRC = str(Path(__file__).resolve().parents[1] / "src")


class TestParser:
    def test_host_flag_and_port(self) -> None:
        args = cli.build_parser().parse_args(["--host", "--port", "8799"])
        assert args.host is True and args.port == 8799
        assert cli.picked_verb(args) is None  # not a verb for a running instance

    def test_host_is_exclusive_with_verbs(self) -> None:
        with pytest.raises(SystemExit) as excinfo:
            cli.build_parser().parse_args(["--host", "--toggle"])
        assert excinfo.value.code == 2

    @pytest.mark.parametrize("argv", [["--port", "8799"], ["--host", "--port", "0"],
                                       ["--host", "--port", "70000"]])
    def test_port_needs_host_and_a_valid_range(self, argv, capsys) -> None:
        with pytest.raises(SystemExit) as excinfo:
            cli.main(argv)
        assert excinfo.value.code == 2

    def test_main_dispatches_to_the_headless_runner(self, monkeypatch) -> None:
        seen: list[int | None] = []
        monkeypatch.setattr(headless, "run_headless", lambda port=None: seen.append(port) or 0)
        assert cli.main(["--host", "--port", "8123"]) == 0
        assert seen == [8123]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def host_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("QT_QPA_PLATFORM", "DISPLAY",
                                                              "WAYLAND_DISPLAY")}
    for name in ("config", "data", "state", "cache"):
        (tmp_path / name).mkdir(exist_ok=True)
    env.update(
        HOME=str(tmp_path),
        XDG_CONFIG_HOME=str(tmp_path / "config"),
        XDG_DATA_HOME=str(tmp_path / "data"),
        XDG_STATE_HOME=str(tmp_path / "state"),
        XDG_CACHE_HOME=str(tmp_path / "cache"),
        PYTHONPATH=SRC + os.pathsep + env.get("PYTHONPATH", ""),
        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
        VISKA_HOST_TOKEN=TOKEN,
    )
    env.update(extra)
    return env


def start_host(tmp_path: Path, port: int, **extra: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "viska.cli", "--host", "--port", str(port)],
        env=host_env(tmp_path, **extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_for_health(port: int, proc: subprocess.Popen[str], timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            pytest.fail(f"host exited early: {proc.stderr.read() if proc.stderr else ''}")
        if headless.port_answers_health(port):
            return
        time.sleep(0.2)
    pytest.fail("host did not come up")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_headless_host_serves_and_shuts_down_cleanly(tmp_path) -> None:
    port = free_port()
    proc = start_host(tmp_path, port)
    try:
        wait_for_health(port, proc)
        health = httpx.get(f"http://127.0.0.1:{port}/health", timeout=5).json()
        assert health["status"] == "ok" and health["ready"] is False  # no model installed
        models = httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=5)
        assert models.status_code == 401  # the environment token guards it
        ok = httpx.get(f"http://127.0.0.1:{port}/v1/models",
                       headers={"Authorization": f"Bearer {TOKEN}"}, timeout=5)
        assert ok.status_code == 200 and ok.json()["models"] == []
        proc.send_signal(signal.SIGTERM)
        out, _err = proc.communicate(timeout=20)
        assert proc.returncode == 0
        assert f"listening on http://127.0.0.1:{port}" in out
        assert "stopped" in out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    # host mode was forced on for that process only: nothing was persisted
    config = tmp_path / "config" / "viska" / "config.json"
    assert not config.exists() or '"host_enabled": true' not in config.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_headless_host_sigint_is_clean_too(tmp_path) -> None:
    port = free_port()
    proc = start_host(tmp_path, port)
    try:
        wait_for_health(port, proc)
        proc.send_signal(signal.SIGINT)
        proc.communicate(timeout=20)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def test_headless_host_refuses_a_port_that_already_answers_health(tmp_path) -> None:
    port = free_port()
    first = start_host(tmp_path, port)
    try:
        wait_for_health(port, first)
        second = start_host(tmp_path, port)
        _out, err = second.communicate(timeout=30)
        assert second.returncode == 1
        assert f"port {port}" in err and "already answers /health" in err
        assert headless.port_answers_health(port)  # the first host is untouched
    finally:
        first.kill()
        first.communicate()


def test_headless_host_without_token_exits_with_a_hint(tmp_path) -> None:
    env = host_env(tmp_path)
    env.pop("VISKA_HOST_TOKEN")
    proc = subprocess.run(
        [sys.executable, "-m", "viska.cli", "--host", "--port", str(free_port())],
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 78 and "host_token_unavailable reason=" in proc.stderr


def test_headless_process_needs_no_display_and_no_gui_modules(tmp_path) -> None:
    """No QApplication, QtMultimedia or QML may be pulled in by `--host`."""
    code = (
        "import sys, os\n"
        "from viska.host import headless\n"
        "from PySide6.QtCore import QCoreApplication\n"
        "import viska.host.server\n"
        "bad = [m for m in ('PySide6.QtWidgets', 'PySide6.QtQml', 'PySide6.QtMultimedia',"
        " 'PySide6.QtQuick') if m in sys.modules]\n"
        "print('QT_QPA_PLATFORM' in os.environ, bad)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], env=host_env(tmp_path), capture_output=True, text=True,
        timeout=60, check=False,
    )
    assert proc.stdout.strip() == "False []", proc.stderr
