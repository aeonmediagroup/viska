"""Opt-in: the real CrispASR binary with a real Cohere GGUF on a real WAV.

Skipped unless VISKA_TEST_CRISPASR_BIN (the binary), VISKA_TEST_COHERE_GGUF (the model)
and VISKA_TEST_WAV (an English recording) are all set.
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

import viska.core.engines.cohere as cohere_mod
from viska.core.engines.cohere import CohereEngine
from viska.core.models.catalog import CatalogModel, ModelLicense
from viska.core.models.registry import sidecar_path
from viska.core.runtimes import RuntimePin, runtime_install_dir, runtime_model

BIN = os.environ.get("VISKA_TEST_CRISPASR_BIN", "")
GGUF = os.environ.get("VISKA_TEST_COHERE_GGUF", "")
WAV = os.environ.get("VISKA_TEST_WAV", "")

pytestmark = pytest.mark.skipif(
    not (BIN and GGUF and WAV) or sys.platform == "win32",
    reason="set VISKA_TEST_CRISPASR_BIN, VISKA_TEST_COHERE_GGUF and VISKA_TEST_WAV to run",
)


def _read_wav_16k(path: str) -> np.ndarray:
    """Mono 16 kHz WAV as float32; accepts 16-bit PCM and 32-bit float files."""
    data = Path(path).read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    position, fmt, samples = 12, None, b""
    while position + 8 <= len(data):
        name = data[position:position + 4]
        size = struct.unpack_from("<I", data, position + 4)[0]
        body = data[position + 8:position + 8 + size]
        if name == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", body)
        elif name == b"data":
            samples = body
        position += 8 + size + (size & 1)
    assert fmt is not None
    tag, channels, rate, _bytes_per_second, _align, bits = fmt
    assert channels == 1 and rate == 16_000
    if tag == 3 and bits == 32:
        return np.frombuffer(samples, dtype="<f4").astype(np.float32)
    assert tag == 1 and bits == 16
    return np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0


def test_real_binary_transcribes_english_with_word_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = RuntimePin(
        id="crispasr-local", runtime="crispasr", version="local", platform="",
        requires=(), url="https://example.org/x", sha256="0" * 64, size_bytes=1,
        executable="crispasr", license=ModelLicense("MIT", ""),
    )
    models = tmp_path / "models"
    install = runtime_install_dir(pin, models)
    install.mkdir(parents=True)
    # Copy the real binary and the libraries beside it (they load from their own directory).
    for item in Path(BIN).resolve().parent.iterdir():
        shutil.copy2(item, install / item.name)
    sidecar_path(runtime_model(pin), models).write_text('{"file_count": 1}')
    monkeypatch.setattr(cohere_mod, "runtime_for_model", lambda model: pin)
    model = CatalogModel(
        id="cohere-real", name="Cohere", engine="cohere", format="gguf-q8_0",
        languages=("en",), tier="small", recommended=False, url="https://example.org/m",
        sha256="0" * 64, size_bytes=1, license=ModelLicense("Apache-2.0", ""),
        runtime="crispasr",
    )
    engine = CohereEngine(Path(GGUF), model, models, device="auto")
    try:
        engine.load()
        assert engine.is_loaded
        result = engine.transcribe(_read_wav_16k(WAV), "en")
    finally:
        engine.unload()
    print("TEXT:", result.text)
    print("WORDS:", [(w.text, w.t0_ms, w.t1_ms) for s in result.segments for w in s.words][:12])
    assert result.text.strip()
    words = [w for s in result.segments for w in s.words]
    assert words, "no word timestamps came back"
    assert all(w.t1_ms >= w.t0_ms >= 0 for w in words)
    assert any(w.t1_ms > w.t0_ms for w in words)
    assert not engine.is_loaded
    shutil.rmtree(install, ignore_errors=True)
