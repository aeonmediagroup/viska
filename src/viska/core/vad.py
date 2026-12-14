"""Voice activity detection: Silero ONNX with an amplitude fallback.

Silero runs only when onnxruntime (the [vad] extra) and the model file
are present; otherwise a plain RMS threshold takes over. Both backends
consume 512-sample frames at 16 kHz. SilenceAutoStop turns per-frame
speech decisions into a "stop now" verdict once the user has spoken and
then gone quiet for the configured time.
"""

from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import platformdirs

FRAME_SAMPLES = 512  # Silero v5 frame size @ 16 kHz (32 ms)
FRAME_SECONDS = FRAME_SAMPLES / 16_000
EDGE_PADDING_SAMPLES = int(0.3 * 16_000)

# Pinned for the download manager (S1-5): v5.1.2, MIT license.
SILERO_URL = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/v5.1.2/"
    "src/silero_vad/data/silero_vad.onnx"
)
SILERO_SHA256 = "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"
SILERO_SIZE = 2_327_524


def silero_model_path() -> Path:
    return Path(platformdirs.user_data_dir("viska")) / "vad" / "silero_vad.onnx"


def bundled_silero_model_path() -> Path:
    return Path(__file__).parent.parent / "data" / "silero_vad.onnx"


def available_silero_model_path() -> Path | None:
    """Prefer a managed model download, then the packaged local model."""
    for path in (silero_model_path(), bundled_silero_model_path()):
        if path.exists():
            return path
    return None


class VadBackend(ABC):
    """Per-frame speech probability; stateful backends reset between utterances."""

    name: str = "base"

    def reset(self) -> None:  # noqa: B027 — optional hook, stateless backends skip it
        pass

    @abstractmethod
    def prob(self, frame: np.ndarray) -> float:
        """Speech probability 0..1 for one 512-sample 16 kHz frame."""


class AmplitudeVad(VadBackend):
    """RMS threshold — always available, no dependencies."""

    name = "amplitude"

    def __init__(self, threshold: float = 0.015) -> None:
        self._threshold = threshold

    def prob(self, frame: np.ndarray) -> float:
        if frame.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(np.square(frame, dtype=np.float64))))
        return 1.0 if rms >= self._threshold else 0.0


class SileroVad(VadBackend):
    """Silero VAD v5 via onnxruntime."""

    name = "silero"

    def __init__(self, model_path: Path | None = None) -> None:
        import onnxruntime

        path = model_path or available_silero_model_path() or silero_model_path()
        options = onnxruntime.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = 1
        # The tiny LSTM gains nothing from Arm's KleidiAI kernels, and their SME path has
        # crashed with SIGILL on Apple M4 while a signal arrived mid-kernel (onnxruntime
        # 1.31). Plain MLAS kernels are fast enough for 32 ms frames.
        # An older runtime without the key still works.
        with contextlib.suppress(Exception):
            options.add_session_config_entry("mlas.disable_kleidiai", "1")
        self._session = onnxruntime.InferenceSession(
            str(path), options, providers=["CPUExecutionProvider"]
        )
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)

    def prob(self, frame: np.ndarray) -> float:
        if frame.size != FRAME_SAMPLES:
            raise ValueError(f"Silero expects {FRAME_SAMPLES}-sample frames, got {frame.size}")
        input_frame = np.concatenate(
            [self._context, frame.reshape(1, -1).astype(np.float32)], axis=1
        )
        output, self._state = self._session.run(
            None,
            {
                "input": input_frame,
                "state": self._state,
                "sr": np.array(16_000, dtype=np.int64),
            },
        )
        self._context = input_frame[:, -64:]
        return float(output[0, 0])


def create_vad(prefer_silero: bool = True) -> VadBackend:
    """Best available backend; never raises."""
    if prefer_silero and available_silero_model_path() is not None:
        try:
            return SileroVad()
        except Exception:
            pass  # onnxruntime missing or model unreadable → fallback
    return AmplitudeVad()


def create_silero_vad() -> SileroVad | None:
    """Create the optional neural backend without falling back to amplitude."""
    if available_silero_model_path() is None:
        return None
    try:
        return SileroVad()
    except Exception:
        return None


def trim_silence_edges(
    audio: np.ndarray,
    vad: VadBackend | None,
    *,
    padding_samples: int = EDGE_PADDING_SAMPLES,
    speech_prob_threshold: float = 0.5,
    min_speech_frames: int = 2,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[np.ndarray | None, str]:
    """Trim only outer silence, preserving padding and every internal pause.

    ``None`` means the recording contains no speech.  A missing or failed
    neural detector preserves non-zero audio rather than applying amplitude
    gating, which could discard quiet speech.
    """
    if cancelled is not None and cancelled():
        return audio, "cancelled"
    if audio.size == 0 or not np.any(audio):
        return None, "exact-zero"
    if vad is None:
        return audio, "unavailable"
    try:
        vad.reset()
        first_speech: int | None = None
        last_speech: int | None = None
        run_start = 0
        run_length = 0
        for start in range(0, audio.size, FRAME_SAMPLES):
            if cancelled is not None and cancelled():
                return audio, "cancelled"
            frame = audio[start : start + FRAME_SAMPLES]
            if frame.size < FRAME_SAMPLES:
                frame = np.pad(frame, (0, FRAME_SAMPLES - frame.size))
            if vad.prob(frame) >= speech_prob_threshold:
                if run_length == 0:
                    run_start = start
                run_length += 1
                if run_length >= min_speech_frames:
                    if first_speech is None:
                        first_speech = run_start
                    last_speech = start + FRAME_SAMPLES
            else:
                run_length = 0
        if first_speech is None or last_speech is None:
            return None, getattr(vad, "name", "silero")
    except Exception:
        return audio, "failed"
    start = max(0, first_speech - padding_samples)
    end = min(audio.size, last_speech + padding_samples)
    return audio[start:end], getattr(vad, "name", "silero")


class FrameBuffer:
    """Rechunk arbitrary capture blocks into fixed VAD frames."""

    def __init__(self, frame_samples: int = FRAME_SAMPLES) -> None:
        self._size = frame_samples
        self._rest = np.zeros(0, dtype=np.float32)

    def push(self, block: np.ndarray) -> Iterator[np.ndarray]:
        data = np.concatenate([self._rest, block.astype(np.float32, copy=False)])
        n_full = data.size // self._size
        for i in range(n_full):
            yield data[i * self._size : (i + 1) * self._size]
        self._rest = data[n_full * self._size :]

    def reset(self) -> None:
        self._rest = np.zeros(0, dtype=np.float32)


class SilenceAutoStop:
    """Stop once the user has spoken and then been silent for the limit.

    silence_seconds <= 0 disables auto-stop entirely.
    """

    def __init__(
        self,
        silence_seconds: float,
        frame_seconds: float = FRAME_SECONDS,
        speech_prob_threshold: float = 0.5,
    ) -> None:
        self._limit = silence_seconds
        self._frame_s = frame_seconds
        self._threshold = speech_prob_threshold
        self.reset()

    def reset(self) -> None:
        self._heard_speech = False
        self._silence_s = 0.0

    def feed(self, speech_prob: float) -> bool:
        """Feed one frame's probability; True means auto-stop now."""
        if self._limit <= 0:
            return False
        if speech_prob >= self._threshold:
            self._heard_speech = True
            self._silence_s = 0.0
            return False
        if not self._heard_speech:
            return False
        self._silence_s += self._frame_s
        return self._silence_s >= self._limit
