"""Audio import/export helpers keep existing recordings and destinations safe."""

import os
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import viska.core.dictation as dictation_mod
from viska.core.dictation import DictationService
from viska.core.settings import SettingsService
from viska.core.state import AppController


@pytest.fixture
def io_service(qapp, tmp_path):
    service = DictationService(AppController(), SettingsService(tmp_path / "config.json"))
    yield service
    service.shutdown()


def _audio() -> np.ndarray:
    return np.linspace(-0.5, 0.5, 16_000, dtype=np.float32)


def _assert_only_destination(directory: Path, destination: Path) -> None:
    assert list(directory.iterdir()) == [destination]


class TestAtomicExports:
    def test_wav_write_failure_preserves_destination_and_recording(
        self, io_service, tmp_path, monkeypatch, qtbot
    ) -> None:
        destination = tmp_path / "existing.wav"
        destination.write_bytes(b"keep this")
        audio = _audio()
        io_service._last_recording = audio.copy()

        def fail_wave_open(*args):
            raise OSError("disk full")

        monkeypatch.setattr(dictation_mod.wave, "open", fail_wave_open)

        with qtbot.waitSignal(io_service.errorOccurred, timeout=1000):
            assert not io_service.saveLastRecording(str(destination), "wav")

        assert destination.read_bytes() == b"keep this"
        assert np.array_equal(io_service._last_recording, audio)
        _assert_only_destination(tmp_path, destination)

    def test_ogg_failure_and_timeout_preserve_destination_without_temp_files(
        self, io_service, tmp_path, monkeypatch
    ) -> None:
        destination = tmp_path / "existing.ogg"
        destination.write_bytes(b"keep this")
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")

        monkeypatch.setattr(
            dictation_mod.subprocess,
            "run",
            lambda *args, **kwargs: SimpleNamespace(
                returncode=1, stderr="encoder failed", stdout=""
            ),
        )
        with pytest.raises(RuntimeError, match="encoder failed"):
            io_service._write_ogg(destination, _audio())
        assert destination.read_bytes() == b"keep this"
        _assert_only_destination(tmp_path, destination)

        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        monkeypatch.setattr(dictation_mod.subprocess, "run", timeout)
        with pytest.raises(RuntimeError, match="FFmpeg failed to export OGG"):
            io_service._write_ogg(destination, _audio())
        assert destination.read_bytes() == b"keep this"
        _assert_only_destination(tmp_path, destination)

    def test_ogg_output_temp_allocation_failure_cleans_input_temp(
        self, io_service, tmp_path, monkeypatch
    ) -> None:
        destination = tmp_path / "existing.ogg"
        destination.write_bytes(b"keep this")
        original_tempfile = dictation_mod.NamedTemporaryFile
        allocation_count = 0

        def fail_second_tempfile(*args, **kwargs):
            nonlocal allocation_count
            allocation_count += 1
            if allocation_count == 2:
                raise OSError("no temporary space")
            return original_tempfile(*args, **kwargs)

        monkeypatch.setattr(dictation_mod, "NamedTemporaryFile", fail_second_tempfile)
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")

        with pytest.raises(OSError, match="no temporary space"):
            io_service._write_ogg(destination, _audio())
        assert destination.read_bytes() == b"keep this"
        _assert_only_destination(tmp_path, destination)

    def test_replace_failures_preserve_destinations_and_clean_temp_files(
        self, io_service, tmp_path, monkeypatch
    ) -> None:
        wav_path = tmp_path / "existing.wav"
        ogg_path = tmp_path / "existing.ogg"
        wav_path.write_bytes(b"keep wav")
        ogg_path.write_bytes(b"keep ogg")
        original_replace = dictation_mod.os.replace

        monkeypatch.setattr(
            dictation_mod.os,
            "replace",
            lambda source, destination: (_ for _ in ()).throw(OSError("replace failed")),
        )
        with pytest.raises(OSError, match="replace failed"):
            io_service._write_wav(wav_path, _audio())
        assert wav_path.read_bytes() == b"keep wav"

        def fail_final_replace(source, destination):
            if Path(destination) == ogg_path:
                raise OSError("replace failed")
            return original_replace(source, destination)

        def successful_ffmpeg(args, **kwargs):
            Path(args[-1]).write_bytes(b"OggSfake")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        monkeypatch.setattr(dictation_mod.os, "replace", fail_final_replace)
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.subprocess, "run", successful_ffmpeg)
        with pytest.raises(OSError, match="replace failed"):
            io_service._write_ogg(ogg_path, _audio())

        assert ogg_path.read_bytes() == b"keep ogg"
        assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
            [wav_path.name, ogg_path.name]
        )

    def test_exports_replace_unicode_destination_only_after_success(
        self, io_service, tmp_path, monkeypatch
    ) -> None:
        wav_path = tmp_path / "ny inspelning åä.wav"
        ogg_path = tmp_path / "ny inspelning åä.ogg"
        io_service._write_wav(wav_path, _audio())
        with wave.open(str(wav_path), "rb") as handle:
            assert handle.getframerate() == 16_000
            assert handle.getnframes() == 16_000

        calls: list[tuple[list[str], dict[str, object]]] = []

        def successful_ffmpeg(args, **kwargs):
            calls.append((list(args), kwargs))
            Path(args[-1]).write_bytes(b"OggSfake")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.subprocess, "run", successful_ffmpeg)
        io_service._write_ogg(ogg_path, _audio())

        assert ogg_path.read_bytes() == b"OggSfake"
        assert "-nostdin" in calls[0][0]
        assert calls[0][1]["timeout"] == dictation_mod.FFMPEG_EXPORT_TIMEOUT_SECONDS
        assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
            [wav_path.name, ogg_path.name]
        )


class TestLocalDecode:
    def test_decode_uses_bounded_local_file_pipe_options(
        self, io_service, tmp_path, monkeypatch
    ) -> None:
        source = tmp_path / "lokal inspelning åä.wav"
        source.write_bytes(b"audio")
        pcm = np.zeros(16_000, dtype="<f4").tobytes()
        calls: list[tuple[list[str], dict[str, object]]] = []

        def successful_ffmpeg(args, **kwargs):
            calls.append((list(args), kwargs))
            return SimpleNamespace(returncode=0, stderr=b"", stdout=pcm)

        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")
        monkeypatch.setattr(dictation_mod.subprocess, "run", successful_ffmpeg)

        decoded = io_service._decode_audio_file(source)

        assert decoded.size == 16_000
        args, kwargs = calls[0]
        assert args[1:3] == ["-nostdin", "-hide_banner"]
        assert args[args.index("-protocol_whitelist") + 1] == "file,pipe"
        assert args[args.index("-i") + 1] == str(source.resolve())
        assert args[-9:] == [
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "pipe:1",
        ]
        assert kwargs["timeout"] == dictation_mod.FFMPEG_DECODE_TIMEOUT_SECONDS

    def test_decode_timeout_uses_existing_error(self, io_service, tmp_path, monkeypatch) -> None:
        source = tmp_path / "audio.wav"
        source.write_bytes(b"audio")
        monkeypatch.setattr(dictation_mod, "_resolve_ffmpeg", lambda: "/usr/bin/ffmpeg")

        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        monkeypatch.setattr(dictation_mod.subprocess, "run", timeout)
        with pytest.raises(RuntimeError, match="Could not read the sound in this file"):
            io_service._decode_audio_file(source)


@pytest.mark.skipif(
    os.environ.get("VISKA_TEST_FFMPEG") != "1",
    reason="Set VISKA_TEST_FFMPEG=1 for native codec tests",
)
@pytest.mark.parametrize("format", ["wav", "ogg"])
def test_native_export_decode_round_trip(io_service, tmp_path, format):
    if dictation_mod._resolve_ffmpeg() is None:
        pytest.skip("FFmpeg is not installed")
    destination = tmp_path / f"inspelning åäö.{format}"
    destination.write_bytes(b"previous recording")
    getattr(io_service, f"_write_{format}")(destination, _audio())
    decoded = io_service._decode_audio_file(destination)
    assert decoded.size == 16_000
    assert np.isfinite(decoded).all()
    assert destination.stat().st_size > 100
    _assert_only_destination(tmp_path, destination)
