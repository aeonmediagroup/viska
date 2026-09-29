"""Audio decoding for the host protocol: raw PCM16 frames and uploaded files."""

from __future__ import annotations

import subprocess

import numpy as np

from viska.core.startup import no_console_subprocess_kwargs

SAMPLE_RATE = 16000
FFMPEG_DECODE_TIMEOUT_SECONDS = 300


class FfmpegMissing(RuntimeError):
    pass


def pcm16_to_float32(data: bytes | bytearray) -> np.ndarray:
    """PCM16 little-endian to float32 in [-1, 1). A trailing odd byte is dropped."""
    usable = len(data) - (len(data) % 2)
    samples = np.frombuffer(bytes(data[:usable]), dtype="<i2")
    return samples.astype(np.float32) / 32768.0


def decode_audio(data: bytes) -> np.ndarray:
    """Decode any ffmpeg-readable audio to 16 kHz mono float32 (blocking).

    Raises ``FfmpegMissing`` without ffmpeg and ``ValueError`` for undecodable input.
    """
    from viska.core.dictation import _resolve_ffmpeg

    ffmpeg = _resolve_ffmpeg()
    if ffmpeg is None:
        raise FfmpegMissing("ffmpeg not installed")
    try:
        proc = subprocess.run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-i", "pipe:0",
                "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1",
            ],
            input=data,
            capture_output=True,
            timeout=FFMPEG_DECODE_TIMEOUT_SECONDS,
            check=False,
            **no_console_subprocess_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("audio decoding timed out") from exc
    if proc.returncode != 0:
        raise ValueError("undecodable audio")
    usable = len(proc.stdout) - (len(proc.stdout) % 4)
    return np.frombuffer(proc.stdout[:usable], dtype="<f4").astype(np.float32)
