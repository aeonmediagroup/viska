import sys
from types import SimpleNamespace

import pytest

from viska.core import filechooser
from viska.core.filechooser import NativeAudioFileChooser, _folder_for_zenity, _folder_path


def completed(code: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)


def test_kdialog_selection_wins(monkeypatch, qapp) -> None:
    monkeypatch.setattr(filechooser.shutil, "which", lambda cmd: "/usr/bin/kdialog")
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        return completed(0, "/tmp/interview.ogg\n")

    monkeypatch.setattr(filechooser.subprocess, "run", fake_run)

    assert NativeAudioFileChooser().open("Pick", "/tmp") == "/tmp/interview.ogg"
    assert calls[0][:4] == ["kdialog", "--title", "Pick", "--getopenfilename"]


def test_kdialog_cancel_stops_fallbacks(monkeypatch, qapp) -> None:
    monkeypatch.setattr(filechooser.shutil, "which", lambda cmd: "/usr/bin/kdialog")
    monkeypatch.setattr(filechooser.subprocess, "run", lambda *_args, **_kwargs: completed(1))

    chooser = NativeAudioFileChooser()
    monkeypatch.setattr(chooser, "_open_qt_native_fallback", lambda *_args: "wrong.wav")

    assert chooser.open("Pick", "/tmp") == ""


def test_kdialog_runtime_error_falls_back(monkeypatch, qapp) -> None:
    monkeypatch.setattr(
        filechooser.shutil,
        "which",
        lambda cmd: f"/usr/bin/{cmd}" if cmd in {"kdialog", "zenity"} else None,
    )
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        if args[0] == "kdialog":
            return completed(1, stderr="could not connect to display")
        return completed(0, "/tmp/fallback.wav\n")

    monkeypatch.setattr(filechooser.subprocess, "run", fake_run)

    assert NativeAudioFileChooser().open("Pick", "/tmp") == "/tmp/fallback.wav"
    assert [call[0] for call in calls] == ["kdialog", "zenity"]


def test_zenity_used_when_kdialog_missing(monkeypatch, qapp) -> None:
    monkeypatch.setattr(
        filechooser.shutil,
        "which",
        lambda cmd: "/usr/bin/zenity" if cmd == "zenity" else None,
    )
    calls: list[list[str]] = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        return completed(0, "/tmp/interview.wav\n")

    monkeypatch.setattr(filechooser.subprocess, "run", fake_run)

    assert NativeAudioFileChooser().open("Pick", "/tmp") == "/tmp/interview.wav"
    assert calls[0][0] == "zenity"


def test_folder_path_accepts_file_urls() -> None:
    if sys.platform == "win32":
        pytest.skip("asserts a POSIX file URL")
    assert _folder_path("file:///tmp").startswith("/tmp")


def test_zenity_folder_has_trailing_slash() -> None:
    if sys.platform == "win32":
        pytest.skip("Zenity is a Linux backend")
    assert _folder_for_zenity("/tmp") == "/tmp/"
