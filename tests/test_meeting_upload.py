"""Meetings through the Viska Server upload the sound of a film, not the film."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_meeting import await_status, make_service
from test_video_import import make_film, needs_ffmpeg

import viska.core.meeting as meeting_mod

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="shell script stand-in")
FILM_BYTES = b"MP4-BYTES-OF-THE-FILM"


def fake_ffmpeg(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake-ffmpeg"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


class Host:
    """A fake Viska Server that keeps what was uploaded."""

    def __init__(self, finish: bool = True) -> None:
        self.uploads: list[bytes] = []
        self.deleted = threading.Event()
        self.polled = threading.Event()
        self.finish = finish

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings"]})
        if request.method == "POST":
            self.uploads.append(request.read())
            return httpx.Response(202, json={"id": "abc"})
        if request.method == "DELETE":
            self.deleted.set()
            return httpx.Response(204)
        self.polled.set()
        if self.finish:
            rows = [{"start": 0, "end": 1, "speaker": 0, "text": "hello"}]
            return httpx.Response(200, json={"status": "done", "result": {"segments": rows}})
        return httpx.Response(200, json={"status": "transcribing", "progress": 0.1})


@pytest.fixture
def remote(monkeypatch: Any, tmp_path: Path) -> Any:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    host = Host()
    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(host))
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(meeting_mod.secrets, "get_remote_host_token", lambda url, pin=None: "t")
    folder = tmp_path / "user-files"
    folder.mkdir()
    yield service, host, scratch, folder
    service.shutdown()
    manager.shutdown()


@posix_only
def test_film_uploads_flac_and_removes_the_temporary_file(
    remote: Any, monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, host, scratch, folder = remote
    film = folder / "talk.mp4"
    film.write_bytes(FILM_BYTES)
    log = tmp_path / "ffmpeg-args"
    ffmpeg = fake_ffmpeg(tmp_path, f'''
for last; do :; done
printf '%s\\n' "$@" > "{log}"
printf 'FLAC-DATA' > "$last"
''')
    monkeypatch.setattr(meeting_mod, "_resolve_ffmpeg", lambda: str(ffmpeg))
    emitted: list[tuple[str, float]] = []
    original = service._emit
    service._emit = lambda generation, status, fraction: (  # type: ignore[method-assign]
        emitted.append((status, fraction)), original(generation, status, fraction))
    assert service.start(str(film), 0, False, "sv")
    await_status(qtbot, service, "done")
    qtbot.waitUntil(lambda: not service.busy, timeout=5000)
    assert host.uploads == [b"FLAC-DATA"]
    assert FILM_BYTES not in host.uploads
    args = log.read_text().split("\n")
    for flag in ("-vn", "-sn", "-dn", "flac"):
        assert flag in args
    assert args[args.index("-ac") + 1] == "1"
    assert args[args.index("-ar") + 1] == "16000"
    assert args[args.index("-sample_fmt") + 1] == "s16"
    target = Path(args[-2])
    assert target.suffix == ".flac"
    assert scratch in target.parents and folder not in target.parents
    assert not target.exists()
    assert list(scratch.iterdir()) == []
    assert list(folder.iterdir()) == [film]
    assert ("transcribing", 0.02) in emitted


@posix_only
def test_cancel_during_extraction_kills_ffmpeg_and_leaves_no_file(
    remote: Any, monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, host, scratch, folder = remote
    film = folder / "talk.mkv"
    film.write_bytes(FILM_BYTES)
    pid_file = tmp_path / "pid"
    ffmpeg = fake_ffmpeg(tmp_path, f'''
for last; do :; done
printf 'partial' > "$last"
echo $$ > "{pid_file}"
exec sleep 60
''')
    monkeypatch.setattr(meeting_mod, "_resolve_ffmpeg", lambda: str(ffmpeg))
    assert service.start(str(film), 0, False, "sv")
    qtbot.waitUntil(lambda: pid_file.exists() and pid_file.read_text().strip() != "", timeout=5000)
    pid = int(pid_file.read_text())
    service.cancel()
    await_status(qtbot, service, "cancelled")
    qtbot.waitUntil(lambda: not service.busy, timeout=5000)
    with pytest.raises(ProcessLookupError):
        for _ in range(50):  # the child is reaped by the worker before it ends
            os.kill(pid, 0)
            qtbot.wait(100)
    assert host.uploads == []
    assert list(scratch.iterdir()) == []


@posix_only
def test_failed_extraction_reports_and_cleans_up(
    remote: Any, monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, host, scratch, folder = remote
    film = folder / "talk.mov"
    film.write_bytes(FILM_BYTES)
    ffmpeg = fake_ffmpeg(tmp_path, '''
for last; do :; done
printf 'half' > "$last"
echo "Output file does not contain any stream" >&2
exit 234
''')
    monkeypatch.setattr(meeting_mod, "_resolve_ffmpeg", lambda: str(ffmpeg))
    assert service.start(str(film), 0, False, "sv")
    await_status(qtbot, service, "error")
    assert service.errorText == "This file has no sound to transcribe."
    assert host.uploads == [] and list(scratch.iterdir()) == []


def test_audio_files_are_uploaded_as_they_are(
    remote: Any, monkeypatch: Any, qtbot: Any
) -> None:
    service, host, scratch, folder = remote
    audio = folder / "call.wav"
    audio.write_bytes(b"WAV-BYTES")
    monkeypatch.setattr(meeting_mod, "_resolve_ffmpeg",
                        lambda: pytest.fail("ffmpeg used for a small audio file"))
    assert service.start(str(audio), 0, False, "sv")
    await_status(qtbot, service, "done")
    assert host.uploads == [b"WAV-BYTES"]
    assert list(scratch.iterdir()) == []


def test_files_above_the_size_limit_are_extracted_too(
    remote: Any, monkeypatch: Any, qtbot: Any
) -> None:
    service, host, scratch, folder = remote
    big = folder / "long.wav"
    big.write_bytes(b"x" * 100)
    monkeypatch.setattr(meeting_mod, "EXTRACT_ABOVE_BYTES", 99)
    monkeypatch.setattr(meeting_mod, "_resolve_ffmpeg", lambda: None)
    assert service.start(str(big), 0, False, "sv")
    await_status(qtbot, service, "error")  # extraction was attempted, and ffmpeg is missing
    assert service.errorText == "FFmpeg is required to import audio and video files."
    assert host.uploads == []


@needs_ffmpeg
def test_real_film_uploads_a_flac_stream(remote: Any, qtbot: Any) -> None:
    service, host, scratch, folder = remote
    film = make_film(folder / "talk.mp4", sound=True)
    assert service.start(str(film), 0, False, "sv")
    await_status(qtbot, service, "done")
    assert len(host.uploads) == 1 and host.uploads[0].startswith(b"fLaC")
    assert list(scratch.iterdir()) == []


@needs_ffmpeg
def test_real_film_without_sound_is_reported(remote: Any, qtbot: Any) -> None:
    service, host, scratch, folder = remote
    film = make_film(folder / "silent.mp4", sound=False)
    assert service.start(str(film), 0, False, "sv")
    await_status(qtbot, service, "error")
    assert service.errorText == "This file has no sound to transcribe."
    assert host.uploads == [] and list(scratch.iterdir()) == []
