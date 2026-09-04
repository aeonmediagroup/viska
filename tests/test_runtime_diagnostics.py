"""Runtime support contracts stay private, headless, and platform-neutral."""

from __future__ import annotations

import json
import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import viska.core.diagnostics as diagnostics_mod
import viska.core.smoke as smoke_mod
import viska.core.startup as startup_mod
from viska import cli
from viska.core.diagnostics import DiagnosticsController


def test_initialize_logging_delegates_to_standard_log_setup(monkeypatch, caplog, tmp_path) -> None:
    log_path = tmp_path / "viska.log"
    calls: list[object] = []

    def setup_logging() -> Path:
        calls.append("setup")
        return log_path

    monkeypatch.setattr("viska.core.log.setup_logging", setup_logging)
    with caplog.at_level(logging.INFO, logger="viska"):
        assert startup_mod.initialize_logging() == log_path

    assert calls == ["setup"]
    assert "starting" in caplog.text


def test_no_console_subprocess_options_are_windows_only(monkeypatch) -> None:
    monkeypatch.setattr(startup_mod.sys, "platform", "linux")
    assert startup_mod.no_console_subprocess_kwargs() == {}

    monkeypatch.setattr(startup_mod.sys, "platform", "win32")
    monkeypatch.setattr(startup_mod.subprocess, "CREATE_NO_WINDOW", 1234, raising=False)
    assert startup_mod.no_console_subprocess_kwargs() == {"creationflags": 1234}


def test_windowed_stdio_supports_pywhispercpp_stderr_redirect(monkeypatch) -> None:
    utils = pytest.importorskip("pywhispercpp.utils")
    monkeypatch.setattr(startup_mod.sys, "stdout", None)
    monkeypatch.setattr(startup_mod.sys, "stderr", None)

    startup_mod.configure_windowed_stdio()

    assert startup_mod.sys.stdout is not None
    assert startup_mod.sys.stderr is not None
    with utils.redirect_stderr(to=None):
        startup_mod.sys.stderr.flush()


def test_windows_launcher_configures_stdio_before_cli_import(monkeypatch) -> None:
    events: list[str] = []
    fake_startup = SimpleNamespace(
        configure_windowed_stdio=lambda: events.append("stdio"),
        initialize_logging=lambda _path: events.append("logging") or None,
        show_startup_error=lambda _path: events.append("error"),
        smoke_log_path=lambda _argv: None,
    )
    fake_cli = SimpleNamespace(main=lambda: events.append("main") or 0)
    monkeypatch.setitem(sys.modules, "viska.core.startup", fake_startup)
    monkeypatch.setitem(sys.modules, "viska.cli", fake_cli)
    monkeypatch.setattr(sys, "argv", ["Viska.exe"])

    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path("packaging/windows/launcher.py", run_name="__main__")

    assert excinfo.value.code == 0
    assert events == ["stdio", "logging", "main"]


def test_smoke_arguments_are_hidden_paths_and_require_the_mode() -> None:
    args = cli.build_parser().parse_args(
        ["--smoke-test", "--model", "model.bin", "--audio", "clip.wav", "--report", "out.txt"]
    )

    assert args.smoke_test
    assert (args.model, args.audio, args.report) == (
        Path("model.bin"),
        Path("clip.wav"),
        Path("out.txt"),
    )


def test_cli_initializes_logging_before_forwarding_smoke_result(monkeypatch, tmp_path) -> None:
    events: list[object] = []
    model, audio, report = (tmp_path / "model.bin", tmp_path / "clip.wav", tmp_path / "report.txt")
    monkeypatch.setattr(
        startup_mod,
        "initialize_logging",
        lambda path=None: events.append(("logging", path)),
    )

    def run_smoke_test(*paths: Path) -> int:
        events.append(paths)
        return 7

    monkeypatch.setitem(
        sys.modules, "viska.core.smoke", SimpleNamespace(run_smoke_test=run_smoke_test)
    )

    assert cli.main(
        ["--smoke-test", "--model", str(model), "--audio", str(audio), "--report", str(report)]
    ) == 7
    assert events == [("logging", report.with_suffix(".log")), (model, audio, report)]


def _fake_shell(monkeypatch):
    import viska.app as app_mod

    shutdowns: list[object] = []

    class FakeShell:
        def __init__(self, *_args, **_kwargs) -> None:
            self.engine = SimpleNamespace(rootObjects=lambda: [object()])

        def shutdown(self) -> None:
            shutdowns.append(self)

    monkeypatch.setattr(app_mod, "ViskaShell", FakeShell)
    return shutdowns


@pytest.mark.usefixtures("qapp")
def test_smoke_report_is_allowlisted_after_two_nonempty_runs(monkeypatch, tmp_path) -> None:
    model = tmp_path / "private-model.gguf"
    audio = tmp_path / "private-recording.wav"
    report_path = tmp_path / "smoke.json"
    model.write_bytes(b"model")
    audio.write_bytes(b"audio")
    shutdowns = _fake_shell(monkeypatch)
    monkeypatch.setattr(smoke_mod, "_read_test_wav", lambda _path: object())
    monkeypatch.setattr(
        smoke_mod,
        "_run_engine_workload",
        lambda _model, _audio: {
            "engine": "whispercpp",
            "engine_status": "ready",
            "model_load_seconds": 0.1,
            "inference_seconds": [0.01, 0.02],
            "results_nonempty": [True, True],
            "transcript": "do not expose these words",
            "model_path": str(model),
            "audio_path": str(audio),
            "raw_exception": "private implementation detail",
        },
    )

    assert smoke_mod.run_smoke_test(model, audio, report_path) == 0
    report = json.loads(report_path.read_text())

    assert report["success"] is True
    assert report["results_nonempty"] == [True, True]
    assert len(shutdowns) == 1
    serialized = json.dumps(report)
    for private_value in (
        "do not expose these words",
        str(model),
        str(audio),
        "private implementation detail",
    ):
        assert private_value not in serialized


@pytest.mark.usefixtures("qapp")
def test_smoke_requires_two_nonempty_inference_results(monkeypatch, tmp_path) -> None:
    model = tmp_path / "model.gguf"
    audio = tmp_path / "clip.wav"
    report_path = tmp_path / "smoke.json"
    model.write_bytes(b"model")
    audio.write_bytes(b"audio")
    _fake_shell(monkeypatch)
    monkeypatch.setattr(smoke_mod, "_read_test_wav", lambda _path: object())
    monkeypatch.setattr(
        smoke_mod,
        "_run_engine_workload",
        lambda _model, _audio: {
            "engine": "whispercpp",
            "engine_status": "ready",
            "model_load_seconds": 0.1,
            "inference_seconds": [0.01],
            "results_nonempty": [True],
        },
    )

    assert smoke_mod.run_smoke_test(model, audio, report_path) == 1
    report = json.loads(report_path.read_text())
    assert report["success"] is False
    assert report["failure_stage"] == "result_check"


def test_diagnostics_allowlist_rejects_sensitive_provider_values(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(diagnostics_mod.platform, "system", lambda: "macOS\nsecret")
    monkeypatch.setattr(diagnostics_mod.platform, "release", lambda: "14.6")
    monkeypatch.setattr(diagnostics_mod.platform, "machine", lambda: "arm64")
    controller = DiagnosticsController(
        lambda: ("local\ntranscript: private words", "ready\n/api/key"),
    )

    report = controller.reportText

    assert "version:" in report
    assert "architecture: arm64" in report
    assert "engine: unknown" in report
    assert "engine_status: unavailable" in report
    assert "private words" not in report
    assert "/api/key" not in report
    assert "secret" not in report
    assert str(tmp_path / "viska.log") not in report


def test_diagnostics_hides_raw_provider_exceptions() -> None:
    def broken_status_provider() -> tuple[str, str]:
        raise RuntimeError("transcript and API key must never be reported")

    report = DiagnosticsController(broken_status_provider).reportText

    assert "engine: unknown" in report
    assert "engine_status: unavailable" in report
    assert "transcript" not in report
    assert "API key" not in report


def test_copy_diagnostics_writes_the_sanitized_report(monkeypatch) -> None:
    clipboard = SimpleNamespace(text=None, setText=lambda text: setattr(clipboard, "text", text))
    application = SimpleNamespace(clipboard=lambda: clipboard)
    monkeypatch.setattr(diagnostics_mod, "QGuiApplication", application)
    controller = DiagnosticsController(lambda: ("local", "ready"))

    assert controller.copyDiagnostics()
    assert clipboard.text == controller.reportText


def test_frozen_windows_ffmpeg_has_precedence_over_path(monkeypatch, tmp_path) -> None:
    """A bundled encoder must win even if an unrelated PATH entry exists."""
    import viska.core.dictation as dictation_mod

    frozen_ffmpeg = tmp_path / "ffmpeg" / "ffmpeg.exe"
    frozen_ffmpeg.parent.mkdir()
    frozen_ffmpeg.write_bytes(b"fake executable")
    monkeypatch.setattr(dictation_mod.sys, "platform", "win32")
    monkeypatch.setattr(dictation_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(dictation_mod.shutil, "which", lambda _name: "C:/PATH/ffmpeg.exe")
    monkeypatch.setattr(dictation_mod, "_is_executable_file", lambda path: path == frozen_ffmpeg)

    assert dictation_mod._resolve_ffmpeg() == str(frozen_ffmpeg)


@pytest.mark.usefixtures("qapp")
def test_ffmpeg_decode_passes_no_console_options_to_the_child(monkeypatch, tmp_path) -> None:
    """The Windows helper must not flash a console for decoder subprocesses."""
    import numpy as np

    import viska.core.dictation as dictation_mod
    from viska.core.dictation import DictationService
    from viska.core.settings import SettingsService
    from viska.core.state import AppController

    source = tmp_path / "sample.wav"
    source.write_bytes(b"audio")
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        dictation_mod, "_no_console_subprocess_kwargs", lambda: {"creationflags": 1234}
    )
    monkeypatch.setattr(
        dictation_mod.subprocess,
        "run",
        lambda _args, **kwargs: (
            calls.append(kwargs)
            or SimpleNamespace(returncode=0, stderr=b"", stdout=np.zeros(16_000, "<f4").tobytes())
        ),
    )
    service = DictationService(AppController(), SettingsService(tmp_path / "config.json"))
    try:
        service._decode_audio_file(source)
    finally:
        service.shutdown()

    assert len(calls) == 1
    assert calls[0]["creationflags"] == 1234
