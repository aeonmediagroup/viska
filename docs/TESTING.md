# Testing

## Gate (every commit)

```sh
ruff check . && mypy src && pytest
```

Qt tests run headless: `QT_QPA_PLATFORM=offscreen pytest`.

Tests isolate platformdirs storage per test and use a null keyring; secret-wrapper
tests inject an in-memory backend. They must not read an installed user's API
keys, history, settings or models. QML tests disable native hotkeys and sound cues.
Use a normal local runner with loopback sockets enabled for the HTTP/download
and single-instance tests; sandbox `EPERM` socket errors are not app regressions.

Native smoke tests are explicit opt-ins using already available local files:

```sh
VISKA_TEST_MODEL=/absolute/path/to/tiny-ggml.bin \
VISKA_TEST_VAD_MODEL=/absolute/path/to/silero_vad.onnx \
VISKA_TEST_FFMPEG=1 QT_QPA_PLATFORM=offscreen \
pytest tests/test_engines.py tests/test_vad.py tests/test_audio_io.py
```

No test downloads these models. Native codec tests use generated audio in a
temporary directory. Passing a Metal or codec smoke test does not verify a
physical microphone, TCC permission, or cross-application paste on macOS.

## Translations

`pytest` fails if any `viska_<code>.ts` for a language in `UI_LANGUAGES` (sv, de, es, fr,
pt_BR) has unfinished entries (project rule: complete translations before a milestone ships).
Use the terms in `docs/i18n/GLOSSARY.md`. After adding or changing UI strings:

```sh
pyside6-lupdate $(git ls-files 'src/viska/*.py' 'src/viska/**/*.py' \
    'src/viska/**/*.qml') \
    -ts src/viska/data/i18n/viska_en.ts -ts src/viska/data/i18n/viska_sv.ts \
    -ts src/viska/data/i18n/viska_de.ts -ts src/viska/data/i18n/viska_es.ts \
    -ts src/viska/data/i18n/viska_fr.ts -ts src/viska/data/i18n/viska_pt_BR.ts
```

then fill in the new entries in every language. `python scripts/i18n_length_report.py`
lists translations that may be too long for the layout. Only `.ts` files are committed; `.qm` is compiled on
demand at startup and in tests.

## Platform verification boundaries

The dev machine is macOS. It **can** run: the full unit suite, the QML UI, audio capture,
local whisper engines, model downloads, cloud adapters, proofreading, usage/currency math,
and the native Quartz hotkey pass after Input Monitoring is granted. It **cannot** run:
evdev hotkeys, XDG portals, ydotool/IBus/wtype/xdotool injection, or KWallet. Those are
Linux-only and are verified on a Kubuntu machine or VM before they are called done.

### macOS native pass

Use the checklist in [MACOS.md](MACOS.md). Unit tests cover event interpretation and
failure behavior; a physical-keyboard pass is mandatory for Input Monitoring, modifier
purity, the cross-app status overlay, microphone consent, and clipboard delivery.

### Windows native pass

Unit tests cover `_normalize_windows_key`, the translator+`ModifierGestures` sequence and
multi-id `RegisterHotKey` dispatch with a mocked Win32 layer — none of it touches real
ctypes calls, so it all runs on macOS CI. Not verifiable from there, and still needing a
physical Windows machine before their roadmap box is ticked:

- The opt-in `WH_KEYBOARD_LL` hook actually installs, and its consent screen is honest
  about the keylogging-equivalent capability it grants.
- Double-tap toggle/toggle-alt/language fire correctly from real keystrokes, including
  with an AltGr-equipped international keyboard layout.
- All three `RegisterHotKey` combos (toggle/toggle-alt/language) register and fire; a
  conflict with another application's shortcut leaves the other two combos working.
- The hook is still alive after a long transcription. The callback runs Python; if it
  exceeds `LowLevelHooksTimeout` (for example under GIL contention) Windows removes the
  hook silently and nothing reinstalls it yet.
- Double-tap works immediately after typing a word, and Ctrl+Shift layout switching never
  starts a recording.
- Ctrl+V paste injection is never seen by the hook as a user keystroke.

## Kubuntu test machine or VM

- A clean Kubuntu 24.04 LTS (or current) machine or VM, 8 GB RAM / 4 cores / 40 GB disk.
- Note: a VM on Apple Silicon is aarch64 while most users are x86_64. PySide6 and pywhispercpp publish
  Linux aarch64 wheels (pywhispercpp falls back to an sdist build — needs `build-essential
  cmake`). The CI gate on GitHub Actions covers Linux x86_64 on Python 3.11/3.13; the Windows
  preview job is manual. Neither replaces an actual KDE or GPU hardware test.
- Snapshot the machine or VM after first setup so permission experiments (input group, ydotool udev
  rule, portal consents) can be rolled back to a clean state.
- Test both session types: Wayland (default) and X11 (select at SDDM login).

### Kubuntu verification for 0.7.2

- [ ] Start with no models: no crash; inspect the single `no available languages` diagnostic.
- [ ] Start with installed catalog models in a custom `models_dir`: no crash; check detected model/language diagnostics if no favourite is available.
- [ ] On Plasma 6 Wayland, activate portal hotkeys; check `CreateSession handle source` and any `portal connect` log lines, then exercise toggle and push-to-talk.
- [ ] Simulate a failed startup (for example, tray construction): exit code 1 and no Qt shutdown warnings.

## Debian and Arch packaging containers

- Release CI installs the finished `.deb` in clean Debian 12 and Ubuntu 24.04
  containers. These checks cover package dependencies, CLI startup, Qt imports
  and CPU Whisper loading; they do not claim desktop-session integration.
- Release CI builds the Arch package inside the current `archlinux:base-devel`
  image and installs it in a separate clean Arch container. This intentionally
  tracks Arch's rolling Python ABI instead of reusing Debian native wheels.
- A physical Arch/Omarchy Hyprland tester must still verify microphone capture,
  the XDG GlobalShortcuts consent flow, background focus retention, `wtype`
  insertion and the `wl-clipboard` fallback before support loses its
  experimental label.

## E2E checklist (run per milestone on the VM; full matrix at M2/M5)

Standard test phrase (covers Swedish characters):
**"Åsa äter en räksmörgås på fjärde våningen — fungerar Viska?"**

### App shell (M0)
- [ ] CLI verbs against a running instance: `viska --toggle | --start | --stop | --settings`;
      D-Bus path verified with `dbus-send --session --dest=se.idealvision.viska \
      /se/idealvision/viska se.idealvision.viska.Toggle`
- [ ] Second `viska` launch focuses the running window (no second instance)
- [ ] Tray menu follows the dictation state; icon contrast OK in dark and light
- [ ] Plasma sv_SE locale → Swedish UI automatically; manual override to English works
- [ ] Theme follows the KDE color scheme incl. accent color; dark/light/system switch live

### Dictation core (M1)
- [ ] Download kb-whisper-tiny from the catalog; progress, cancel, resume, checksum pass
- [ ] Dictate the test phrase in-app (sv), then in English; partials and final text are visible
- [ ] Mic device switch + level meter; silence auto-stop

### Hotkeys (M2)
- [ ] Portal shortcut toggle + push-to-talk (Plasma consent dialog appears once, persists)
- [ ] evdev opt-in flow: consent screen → input-group guide → double-tap Ctrl works
- [ ] Double-tap purity: Ctrl+C then Ctrl+V quickly does NOT trigger recording
- [ ] Unplug/replug keyboard (hotplug rescan); suspend/resume; works after both

### Injection ladder (M2), on Wayland and X11
Targets: Kate, Firefox (textarea), Konsole (expect Ctrl+Shift+V note), LibreOffice Writer.
- [ ] Test phrase lands correctly (åäö intact) in each target
- [ ] Stop ydotoold → ladder falls to next backend, settings page shows live status
- [ ] All backends unavailable → clipboard fallback + notification, text not lost
- [ ] Viska's own window focused → no self-injection loop

### Models & GPU (S5-7) — needs NVIDIA hardware for the CUDA row
- [ ] Models dialog distinguishes a detected NVIDIA driver from a verified CTranslate2
      runtime; `sudo viska-gpu-setup install` ends in a `ready` JSON status
- [ ] Download kb-whisper-small-ct2 on an NVIDIA box; `nvidia-smi` shows GPU usage during
      transcription; missing/broken CUDA libs produce a clean CPU fallback
- [ ] RTX 50-series/Blackwell: probe exposes `float16`, dictation does not request disabled
      `int8_float16`, and a same-file benchmark is recorded against CPU and Apple Metal
- [ ] The bundled Vulkan wheel starts on AMD hardware; software-only
      lavapipe/llvmpipe is not shown as hardware GPU acceleration
- [ ] Tray icon SV/EN letters legible at panel size (22 px), dark and light panels

### Language switching (S5-8)
- [ ] Ctrl+L + footer chip + tray menu all toggle; tray icon letter follows instantly
- [ ] Blind toggle (window closed) shows the confirmation notification
- [ ] sv phrase transcribed by the sv-mapped model, en phrase by the en-mapped model

### Cloud + costs (M3)
- [ ] Groq key via keyring (KWallet on Plasma); test-connection button
- [ ] Cloud dictation shows "moln" badge; usage row appears with µUSD cost
- [ ] Currency switch USD→SEK uses cached daily rate and shows rate date
- [ ] Network down → graceful error, no crash, no lost audio

### Proofreading (M4)
- [ ] Ollama local: level Standard fixes injected grammar errors in sv and en
- [ ] Diff preview accept/reject; reject leaves editor untouched

### i18n & theming (every milestone)
- [ ] Plasma locale sv_SE → Swedish UI automatically; override to English works
- [ ] Dark/light/system switching live, incl. tray icon contrast
