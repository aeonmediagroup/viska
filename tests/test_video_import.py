"""Films are imported by decoding their sound only."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

import viska.core.dictation as dictation_mod
from viska.core.dictation import DictationService
from viska.core.filechooser import AUDIO_EXTENSIONS, AUDIO_FILTER
from viska.core.settings import SettingsService
from viska.core.state import AppController

FFMPEG = dictation_mod._resolve_ffmpeg()
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="no ffmpeg")
SECONDS = 2.0
VIDEO_EXTENSIONS = ("mp4", "m4v", "mov", "mkv", "avi", "wmv", "mpg", "mpeg", "mts", "m2ts", "3gp")


def test_video_extensions_are_offered_by_the_chooser() -> None:
    for extension in VIDEO_EXTENSIONS:
        assert extension in AUDIO_EXTENSIONS
        assert f"*.{extension}" in AUDIO_FILTER
    assert AUDIO_FILTER.startswith("Audio and video files (")


def test_qml_drop_list_matches_the_chooser_list() -> None:
    qml = (Path(dictation_mod.__file__).parents[1] / "ui" / "Main.qml").read_text()
    start = qml.index("readonly property var audioFileExtensions:")
    block = qml[start:qml.index("]", start)]
    listed = [part.strip().strip('"') for part in block.split("[", 1)[1].split(",")]
    assert tuple(listed) == AUDIO_EXTENSIONS


def make_film(path: Path, *, sound: bool, seconds: float = SECONDS) -> Path:
    """A tiny black film, with a sine tone when ``sound``."""
    command = [FFMPEG or "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
               f"color=c=black:s=64x64:r=10:d={seconds}"]
    if sound:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    else:
        command += ["-an"]
    if path.suffix == ".mp4" and sound:
        command += ["-c:a", "aac"]
    elif path.suffix == ".mkv" and sound:
        command += ["-c:a", "flac"]
    subprocess.run([*command, str(path)], check=True, capture_output=True)
    return path


@pytest.fixture
def service(qapp: Any, tmp_path: Path) -> Any:
    svc = DictationService(AppController(), SettingsService(tmp_path / "config.json"))
    yield svc
    svc.shutdown()


@needs_ffmpeg
@pytest.mark.parametrize("name", ["film.mp4", "film.mkv"])
def test_film_with_sound_decodes_to_its_length(service: Any, tmp_path: Path, name: str) -> None:
    audio = service._decode_audio_file(make_film(tmp_path / name, sound=True))
    assert abs(len(audio) / 16_000 - SECONDS) <= 0.1


@needs_ffmpeg
@pytest.mark.parametrize("name", ["silent.mp4", "silent.mkv"])
def test_film_without_sound_has_its_own_error(service: Any, tmp_path: Path, name: str) -> None:
    with pytest.raises(RuntimeError, match="^This file has no sound to transcribe\\.$"):
        service._decode_audio_file(make_film(tmp_path / name, sound=False))


@needs_ffmpeg
def test_film_without_sound_through_the_cancellable_path(service: Any, tmp_path: Path) -> None:
    film = make_film(tmp_path / "silent.mp4", sound=False)
    with pytest.raises(RuntimeError, match="no sound"):
        service._decode_audio_file(film, lambda: False)


def test_empty_output_from_ffmpeg_is_no_sound(
    service: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "film.mp4"
    source.write_bytes(b"x")
    monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(
        dictation_mod.subprocess, "run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 0, b"", b""),
    )
    with pytest.raises(RuntimeError, match="no sound"):
        service._decode_audio_file(source)


def test_decode_asks_for_the_sound_only_and_waits_long_enough(
    service: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np

    source = tmp_path / "film.mp4"
    source.write_bytes(b"x")
    seen: dict[str, Any] = {}

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen.update(command=command, **kwargs)
        return subprocess.CompletedProcess(command, 0, np.zeros(16_000, "<f4").tobytes(), b"")

    monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dictation_mod.subprocess, "run", run)
    service._decode_audio_file(source)
    command = seen["command"]
    assert command.index("-i") < command.index("-vn") < command.index("-f")
    assert {"-vn", "-sn", "-dn"} <= set(command)
    assert seen["timeout"] == 1800


@needs_ffmpeg
def test_cancelling_stops_the_decode_at_once(service: Any, tmp_path: Path) -> None:
    film = make_film(tmp_path / "film.mp4", sound=True)
    with pytest.raises(dictation_mod._JobCancelled):
        service._decode_audio_file(film, lambda: True)
