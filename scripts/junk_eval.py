#!/usr/bin/env python3
"""Measure stray words at the edges of short dictations (macOS dev helper).

Builds a small synthetic set with the system `say` voices: speech surrounded by
silence, low room noise, a leaked start cue, key clicks and breath-like noise.
Each case runs through Viska's own edge trim and a local whisper.cpp model, and
the script prints the text next to the reference so edge junk is visible.

  .venv/bin/python scripts/junk_eval.py --sv-model PATH --en-model PATH [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RATE = 16_000
CUE = ROOT / "src" / "viska" / "data" / "sounds" / "start.wav"

PHRASES = {
    "sv": ("Alva", "Hej, jag hinner inte till mötet i morgon men skickar anteckningarna."),
    "en": ("Samantha", "Hi, I can't make the meeting tomorrow but I will send my notes."),
}


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        rate, channels = wf.getframerate(), wf.getnchannels()
        data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    audio = data.astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != RATE:
        idx = np.arange(0, audio.size, rate / RATE)
        audio = np.interp(idx, np.arange(audio.size), audio).astype(np.float32)
    return audio


def synth(voice: str, text: str, tmp: Path) -> np.ndarray:
    aiff, wav = tmp / f"{voice}.aiff", tmp / f"{voice}.wav"
    try:
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    except subprocess.CalledProcessError:
        subprocess.run(["say", "-o", str(aiff), text], check=True)
    subprocess.run(
        ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)],
        check=True,
    )
    return read_wav(wav)


def silence(seconds: float, noise: float, rng: np.random.Generator) -> np.ndarray:
    return (rng.standard_normal(int(seconds * RATE)) * noise).astype(np.float32)


def click(rng: np.random.Generator) -> np.ndarray:
    burst = np.zeros(int(0.06 * RATE), dtype=np.float32)
    burst[:200] = rng.standard_normal(200) * 0.25 * np.exp(-np.arange(200) / 40)
    return burst


def breath(rng: np.random.Generator) -> np.ndarray:
    n = int(0.45 * RATE)
    env = np.sin(np.linspace(0, np.pi, n)) ** 2
    return (rng.standard_normal(n) * 0.02 * env).astype(np.float32)


def cases(speech: np.ndarray, cue: np.ndarray) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(7)
    leaked_cue = np.concatenate([cue * 0.35, silence(0.3, 0.002, rng)])
    return {
        "clean": np.concatenate([silence(0.3, 0.0005, rng), speech, silence(0.3, 0.0005, rng)]),
        "long_silence": np.concatenate(
            [silence(2.0, 0.002, rng), speech, silence(2.5, 0.002, rng)]
        ),
        "cue_leak": np.concatenate([leaked_cue, silence(0.4, 0.002, rng), speech,
                                    silence(1.0, 0.002, rng)]),
        "clicks": np.concatenate([click(rng), silence(0.8, 0.002, rng), speech,
                                  silence(0.8, 0.002, rng), click(rng), click(rng)]),
        "breath": np.concatenate([breath(rng), silence(0.5, 0.003, rng), speech,
                                  silence(0.6, 0.003, rng), breath(rng),
                                  silence(1.2, 0.003, rng)]),
        "noisy_room": np.concatenate([silence(1.5, 0.012, rng), speech + silence(
            speech.size / RATE, 0.012, rng)[: speech.size], silence(4.0, 0.012, rng)]),
        "trailing_mumble": np.concatenate([silence(0.5, 0.004, rng), speech,
                                           silence(1.5, 0.004, rng), speech[-4000:] * 0.08,
                                           silence(2.0, 0.004, rng)]),
        "long_pause": np.concatenate([silence(0.5, 0.004, rng), speech,
                                      silence(8.0, 0.004, rng), speech,
                                      silence(1.0, 0.004, rng)]),
        "long_dictation": np.concatenate(
            [np.concatenate([speech, silence(3.0 + (i % 4) * 2.0, 0.004, rng)])
             for i in range(18)]
        ),
        "cue_only": np.concatenate([leaked_cue, silence(1.5, 0.002, rng)]),
        "silence_only": silence(3.0, 0.003, rng),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sv-model", type=Path, required=True)
    parser.add_argument("--en-model", type=Path, required=True)
    parser.add_argument("--no-trim", action="store_true", help="skip Viska's edge trim")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    from viska.core.engines.whispercpp import WhisperCppEngine
    from viska.core.vad import create_silero_vad, trim_silence_edges

    cue = read_wav(CUE)
    results = []
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        for lang, (voice, text) in PHRASES.items():
            engine = WhisperCppEngine(args.sv_model if lang == "sv" else args.en_model)
            engine.load()
            speech = synth(voice, text, tmp)
            for name, audio in cases(speech, cue).items():
                detector = "off"
                if not args.no_trim:
                    trimmed, detector = trim_silence_edges(audio, create_silero_vad())
                    if trimmed is None:
                        results.append({"lang": lang, "case": name, "detector": detector,
                                        "text": "", "reference": text})
                        print(f"[{lang}] {name:13} ({detector}) -> <no speech>")
                        continue
                    audio = trimmed
                from viska.core.dictation import _transcribe_with_long_form_chunks

                result, _chunks = _transcribe_with_long_form_chunks(engine, audio, lang)
                from viska.core.engines.base import strip_non_speech

                out = strip_non_speech(" ".join(s.text for s in result.segments)).strip()
                results.append({"lang": lang, "case": name, "detector": detector,
                                "text": out, "reference": text})
                print(f"[{lang}] {name:13} ({detector}) -> {out!r}")
            engine.unload()
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
