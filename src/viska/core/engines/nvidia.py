"""External NVIDIA ASR engines.

Parakeet and Canary need heavier ML stacks than the base Viska package should
carry. These engines run a dedicated per-model Python venv under the user's
Viska data directory and communicate through a small JSON subprocess boundary.
"""

from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    SegmentCallback,
    STTEngine,
    TranscribeResult,
)
from viska.core.models.catalog import CatalogModel
from viska.core.models.registry import external_runtime_python
from viska.core.startup import no_console_subprocess_kwargs

PARAKEET_MODEL = "nvidia/parakeet-tdt-0.6b-v3"
CANARY_MODEL = "nvidia/canary-1b-v2"


def nvidia_setup_command(model: CatalogModel) -> str:
    py = external_runtime_python(model)
    venv = py.parent.parent
    if model.engine == "canary":
        package_line = f"{py} -m pip install 'nemo_toolkit[asr]' soundfile"
    else:
        package_line = (
            f"{py} -m pip install torch torchaudio transformers accelerate librosa soundfile"
        )
    return "\n".join((
        f"python3.11 -m venv {venv}",
        f"{py} -m pip install --upgrade pip",
        package_line,
    ))


def _write_wav(audio: np.ndarray) -> Path:
    with NamedTemporaryFile(prefix="viska-nvidia-", suffix=".wav", delete=False) as tmp:
        path = Path(tmp.name)
    pcm = np.clip(audio.astype(np.float32, copy=False), -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16_000)
        wf.writeframes(pcm16.tobytes())
    return path


PARAKEET_WORKER = r"""
import json
import sys

import torch
from transformers import pipeline

audio = sys.argv[1]
device = 0 if torch.cuda.is_available() else -1
pipe = pipeline("automatic-speech-recognition", model="nvidia/parakeet-tdt-0.6b-v3", device=device)
out = pipe(audio)
text = out.get("text", "") if isinstance(out, dict) else str(out)
print(json.dumps({"text": text}, ensure_ascii=False))
"""


CANARY_WORKER = r"""
import json
import sys

from nemo.collections.asr.models import ASRModel

audio = sys.argv[1]
language = sys.argv[2] if len(sys.argv) > 2 else "auto"
if language in ("", "auto", "ml"):
    language = "en"
model = ASRModel.from_pretrained(model_name="nvidia/canary-1b-v2")
out = model.transcribe([audio], source_lang=language, target_lang=language)
first = out[0] if out else ""
text = getattr(first, "text", first)
print(json.dumps({"text": str(text)}, ensure_ascii=False))
"""


class _ExternalNvidiaEngine(STTEngine):
    worker: str
    model_ref: str

    def __init__(self, model: CatalogModel) -> None:
        self._model = model
        self._python = external_runtime_python(model)
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        if not self._python.exists():
            raise EngineUnavailable(
                f"{self.name} runtime is not installed",
                hint=(
                    "Install the optional NVIDIA runtime from the Models page, "
                    "or run:\n\n" + nvidia_setup_command(self._model)
                ),
            )
        self._loaded = True

    def unload(self) -> None:
        self._loaded = False

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        if not self._loaded:
            raise EngineNotLoaded("call load() first")
        wav = _write_wav(audio)
        try:
            proc = subprocess.run(
                [str(self._python), "-c", self.worker, str(wav), language or "auto"],
                check=False,
                capture_output=True,
                text=True,
                timeout=1800,
                **no_console_subprocess_kwargs(),
            )
        finally:
            wav.unlink(missing_ok=True)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise EngineUnavailable(
                f"{self.name} failed",
                hint=detail[-1600:] if detail else "Check the NVIDIA runtime setup.",
            )
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise EngineUnavailable(
                f"{self.name} returned invalid output",
                hint=(proc.stdout or proc.stderr)[-1600:],
            ) from exc
        text = str(payload.get("text", "")).strip()
        segment = Segment(text, 0, int(audio.size / 16)) if text else Segment("", 0, 0)
        if on_segment is not None and text:
            on_segment(segment)
        return TranscribeResult(segments=[segment], language=language)


class ParakeetEngine(_ExternalNvidiaEngine):
    id = "parakeet"
    name = "NVIDIA Parakeet"
    model_ref = PARAKEET_MODEL
    worker = PARAKEET_WORKER


class CanaryEngine(_ExternalNvidiaEngine):
    id = "canary"
    name = "NVIDIA Canary"
    model_ref = CANARY_MODEL
    worker = CANARY_WORKER
