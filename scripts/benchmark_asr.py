#!/usr/bin/env python3
"""Benchmark local ASR candidates without adding them to Viska's runtime.

Examples:
  python scripts/benchmark_asr.py --audio sample.wav --reference "known text" \
    --engine viska-whisper --model ~/.local/share/viska/models/whisper-small-en-ggml-q5.bin

  /tmp/viska-asr-bench-venv/bin/python scripts/benchmark_asr.py --audio sample.wav \
    --engine parakeet --reference "known text"

  python scripts/benchmark_asr.py --audio sample.wav --engine canary --language sv
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

PARAKEET_MODEL = "nvidia/parakeet-tdt-0.6b-v3"
CANARY_MODEL = "nvidia/canary-1b-v2"


@dataclass
class BenchResult:
    engine: str
    model: str
    audio: str
    language: str
    load_s: float
    transcribe_s: float
    text: str
    wer: float | None = None
    error: str = ""


def read_wav_16k_mono(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        if rate != 16_000 or channels != 1 or width != 2:
            raise SystemExit(
                f"{path} must be 16 kHz mono 16-bit WAV "
                f"(got {rate} Hz, {channels} ch, {width * 8}-bit)"
            )
        frames = wf.readframes(wf.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def maybe_wer(reference: str, text: str) -> float | None:
    if not reference:
        return None
    try:
        from jiwer import wer
    except ImportError:
        return None
    return float(wer(reference, text))


def bench_viska_whisper(
    audio_path: Path, model_path: Path, language: str
) -> tuple[float, float, str]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from viska.core.engines.whispercpp import WhisperCppEngine

    audio = read_wav_16k_mono(audio_path)
    engine = WhisperCppEngine(model_path)
    t0 = time.perf_counter()
    engine.load()
    t1 = time.perf_counter()
    result = engine.transcribe(audio, language=language)
    t2 = time.perf_counter()
    engine.unload()
    return t1 - t0, t2 - t1, result.text


def bench_viska_nemotron(
    audio_path: Path, model_path: Path, language: str
) -> tuple[float, float, str]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from viska.core.engines.nemotron import NemotronAsrEngine

    audio = read_wav_16k_mono(audio_path)
    engine = NemotronAsrEngine(model_path)
    t0 = time.perf_counter()
    engine.load()
    t1 = time.perf_counter()
    result = engine.transcribe(audio, language=language)
    t2 = time.perf_counter()
    engine.unload()
    return t1 - t0, t2 - t1, result.text


def bench_parakeet(audio_path: Path) -> tuple[float, float, str]:
    from transformers import pipeline

    t0 = time.perf_counter()
    pipe = pipeline("automatic-speech-recognition", model=PARAKEET_MODEL, device=-1)
    t1 = time.perf_counter()
    out: Any = pipe(str(audio_path))
    t2 = time.perf_counter()
    return t1 - t0, t2 - t1, str(out.get("text", "") if isinstance(out, dict) else out)


def bench_canary(audio_path: Path, language: str) -> tuple[float, float, str]:
    from nemo.collections.asr.models import ASRModel

    t0 = time.perf_counter()
    model = ASRModel.from_pretrained(model_name=CANARY_MODEL)
    t1 = time.perf_counter()
    out = model.transcribe([str(audio_path)], source_lang=language, target_lang=language)
    t2 = time.perf_counter()
    first = out[0] if out else ""
    return t1 - t0, t2 - t1, str(getattr(first, "text", first))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--reference", default="")
    parser.add_argument("--language", default="auto")
    parser.add_argument(
        "--engine",
        choices=("viska-whisper", "viska-nemotron", "parakeet", "canary"),
        required=True,
    )
    parser.add_argument("--model", type=Path, help="Path for Viska local engines")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    model_label = ""
    try:
        if args.engine == "viska-whisper":
            if not args.model:
                raise SystemExit("--model is required for viska-whisper")
            model_label = str(args.model)
            load_s, transcribe_s, text = bench_viska_whisper(args.audio, args.model, args.language)
        elif args.engine == "viska-nemotron":
            if not args.model:
                raise SystemExit("--model is required for viska-nemotron")
            model_label = str(args.model)
            load_s, transcribe_s, text = bench_viska_nemotron(args.audio, args.model, args.language)
        elif args.engine == "parakeet":
            model_label = PARAKEET_MODEL
            load_s, transcribe_s, text = bench_parakeet(args.audio)
        else:
            model_label = CANARY_MODEL
            lang = "en" if args.language in ("", "auto") else args.language
            load_s, transcribe_s, text = bench_canary(args.audio, lang)
        result = BenchResult(
            engine=args.engine,
            model=model_label,
            audio=str(args.audio),
            language=args.language,
            load_s=round(load_s, 3),
            transcribe_s=round(transcribe_s, 3),
            text=text,
            wer=maybe_wer(args.reference, text),
        )
    except Exception as exc:
        result = BenchResult(
            engine=args.engine,
            model=model_label,
            audio=str(args.audio),
            language=args.language,
            load_s=0.0,
            transcribe_s=0.0,
            text="",
            wer=None,
            error=f"{type(exc).__name__}: {exc}",
        )
    if args.json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    else:
        print(f"{result.engine}: {result.model}")
        print(f"load: {result.load_s}s, transcribe: {result.transcribe_s}s")
        if result.wer is not None:
            print(f"wer: {result.wer:.3f}")
        if result.error:
            print(f"error: {result.error}")
        print(result.text)
    return 1 if result.error else 0


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    raise SystemExit(main())
