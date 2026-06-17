# ASR benchmark notes

Use `scripts/benchmark_asr.py` to compare candidate local speech-to-text models before
adding them to the app catalog. The benchmark intentionally lives outside Viska's runtime
dependencies so experimental Torch/Transformers/NeMo stacks do not inflate the normal package.

## Temporary environment

```bash
python3 -m venv /tmp/viska-asr-bench-venv
/tmp/viska-asr-bench-venv/bin/python -m pip install --upgrade pip
/tmp/viska-asr-bench-venv/bin/python -m pip install torch torchaudio transformers accelerate soundfile datasets jiwer librosa
```

Canary additionally requires:

```bash
/tmp/viska-asr-bench-venv/bin/python -m pip install "nemo_toolkit[asr]"
```

## Baseline sample

NVIDIA's Nemotron package includes a small English sample at:

```text
~/.local/share/viska/models/nemotron-3.5-asr-streaming-0.6b/test_wavs/en.wav
```

Reference text used for smoke tests:

```text
The tribal chieftain called for the boy and presented him with fifty pieces of gold.
```

## Example commands

```bash
/opt/viska/venv/bin/python scripts/benchmark_asr.py \
  --engine viska-whisper \
  --model ~/.local/share/viska/models/whisper-small-en-ggml-q5.bin \
  --audio ~/.local/share/viska/models/nemotron-3.5-asr-streaming-0.6b/test_wavs/en.wav \
  --language en \
  --reference "The tribal chieftain called for the boy and presented him with fifty pieces of gold."

/tmp/viska-asr-bench-venv/bin/python scripts/benchmark_asr.py \
  --engine parakeet \
  --audio ~/.local/share/viska/models/nemotron-3.5-asr-streaming-0.6b/test_wavs/en.wav \
  --reference "The tribal chieftain called for the boy and presented him with fifty pieces of gold."

/tmp/viska-asr-bench-venv/bin/python scripts/benchmark_asr.py \
  --engine canary \
  --language en \
  --audio ~/.local/share/viska/models/nemotron-3.5-asr-streaming-0.6b/test_wavs/en.wav \
  --reference "The tribal chieftain called for the boy and presented him with fifty pieces of gold."
```

## First results, 2026-06-17

| Engine/model | Result on `en.wav` | Notes |
|---|---|---|
| Whisper Small EN GGML | Correct | Existing English recommendation. |
| Distil-Whisper Large v3 GGML | Correct | Slower on CPU for this short clip. |
| Nemotron 3.5 sherpa-onnx | Incomplete | Dropped the final phrase after "fifty pieces of". Removed from the bundled catalog in 0.5.20. |
| Parakeet-TDT-0.6B-v3 | Correct except punctuation | First load 82.6 s, transcription 1.0 s in the temporary Transformers environment. |
| Canary-1B-v2 | Correct except punctuation | Python 3.11 NeMo environment required. First load 174.8 s, transcription 0.6 s. Python 3.14 failed because ONNX built from source and failed to link against static protobuf. |

Before integrating a new backend, run Swedish and English clips with known references and
compare WER, load time, transcription time, memory/VRAM use, punctuation and long-form stability.
