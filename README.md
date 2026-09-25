# Viska

> *Viska* (Swedish: "to whisper") — local-first, system-wide speech-to-text for Linux,
> macOS and Windows.

**Status: pre-alpha, moving fast.** Linux remains the release reference while the macOS
port and Windows x64 preview are under active development. In-app dictation works (M0–M1 done): Qt Quick app
with tray, onboarding that downloads a verified model, whisper.cpp transcription with
live partials, Swedish + English UI. System-wide hotkeys and text injection (M2) are
code-complete and being verified on the Kubuntu VM. See [docs/ROADMAP.md](docs/ROADMAP.md).

> **Terminal tip:** when Viska falls back to the clipboard, terminals usually paste with
> **Ctrl+Shift+V**, not Ctrl+V.

> **KDE Plasma/Wayland:** the Debian package recommends `wl-clipboard`. When it is
> available, Viska verifies the finished text through `wl-copy` and `wl-paste` before
> attempting automatic paste. Viska does not guess that the focused window is a terminal;
> use Ctrl+Shift+V there if automatic paste is unavailable.

> **Arch Linux / Omarchy:** use the native Arch package, not the Debian archive.
> Omarchy's Hyprland portal supplies global shortcuts; `wtype` and
> `wl-clipboard` provide direct insertion and a verified clipboard fallback.

## What Viska will be

- **Local-first dictation.** Curated catalog of downloadable models — KBLab kb-whisper for
  best-in-class Swedish, the OpenAI Whisper family for everything else. One click: download,
  verify, configure, select.
- **Optional NVIDIA acceleration on Linux.** The Debian package can add faster-whisper,
  CUDA 12 libraries and a matching CT2 model through a guided setup, while keeping the
  normal CPU installation small and leaving kernel-bound NVIDIA drivers to the distribution.
- **System-wide.** Dictate into whatever window has focus — a layered injection strategy
  (ydotool → IBus commit → wtype → xdotool → clipboard) chosen by runtime probing, so it
  degrades gracefully instead of failing silently.
- **Real global hotkeys on Wayland and X11.** Push-to-talk (hold a key, speak, release),
  double-tap-a-modifier toggle (opt-in evdev backend), and XDG portal shortcuts on
  KDE Plasma 6 / GNOME 48+.
- **Three quick gestures on every system.** Double-press the left modifier to record,
  hold Shift while doing it to record with the opposite proofreading choice, and
  double-press the right modifier to switch dictation language. Key combinations
  (`Ctrl+Alt+D`, `Ctrl+Alt+Shift+D`, `Ctrl+Alt+Shift+L`; `⌘⇧D`, `⌘⌥⇧D` on macOS) work
  as fallbacks.
- **Native macOS hotkey path.** A passive Quartz listener with explicit Input Monitoring
  guidance. Finished text is copied for Command+V, with a visible recording/transcribing
  overlay.
- **Windows x64 preview.** Native global key combinations, an opt-in keyboard hook for
  double-press Ctrl, and safe clipboard-first `Ctrl+V` output to the external foreground
  window captured when recording stops. See
  [packaging/windows/README.md](packaging/windows/README.md); it is unsigned, and
  microphone, hotkey and paste behaviour still need physical Windows testing.
- **Optional cloud STT.** Bring your own API key for Groq, OpenAI, OpenRouter, Deepgram,
  ElevenLabs, Mistral, xAI or Gemini — with an opt-in usage tracker that shows real costs
  in USD, SEK or EUR.
- **Built-in proofreading.** Two modes — Grammar (minimal corrections) and Intuitive
  (removes filler words, false starts and cut-off sentences) — run on demand with a diff
  preview, or automatically after every recording. Local Ollama stays the default;
  DeepSeek V4.1 Flash on Ollama Cloud is the recommended zero-retention cloud option.
- **Polished UI.** Qt 6 / QML, dark/light/system theme, English base with complete Swedish
  translation (auto-selected from your locale).
- **Privacy by default.** Audio never leaves the machine unless you explicitly pick a cloud
  provider. API keys live in the system keyring. No telemetry, ever.

## Linux-first promise

Ubuntu/Kubuntu with KDE Plasma (Wayland) remains the Linux reference target. The native
matrix also covers Debian 12+ through `.deb` and experimental Arch Linux/Omarchy through
`.pkg.tar.zst`. Arch gets its own build because its rolling Python ABI cannot safely use
the Debian payload. Fedora and broader Linux support should go through Flatpak first so
the Python, Qt and speech-model dependencies stay predictable. macOS is a separate
platform adapter over the shared application core and must not weaken Linux behavior.

### NVIDIA accelerator for Debian-family Linux

Install the normal Viska package first and open **Models → NVIDIA acceleration**. Viska
checks the GPU driver and the actual CTranslate2 runtime separately. When an NVIDIA GPU is
present, copy and run the fixed command shown by the app:

```sh
sudo viska-gpu-setup install
```

The helper changes only `/opt/viska/venv`: it installs Viska's `cuda` extra (faster-whisper,
CTranslate2, cuBLAS and cuDNN), then fails unless a real CUDA device and supported compute
type can be opened. It never installs or changes the NVIDIA driver. Re-open Models, choose
**Re-check NVIDIA**, download a CT2 model and leave the transcription device on **Auto**.
The catalog includes Swedish KB-Whisper Small, Medium and Large CT2 models, plus multilingual
Whisper Large V3 and Large V3 Turbo. Only cards carrying the green **GPU · CT2** badge use
this faster-whisper/CUDA path; GGML models continue to use whisper.cpp on the CPU.

## Documentation

- [docs/ROADMAP.md](docs/ROADMAP.md) — milestones M0–M5 with stage checklists
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — decisions, module map, platform matrix
- [docs/RESEARCH.md](docs/RESEARCH.md) — study of VocaLinux & Speech Note, model and
  cloud-provider landscape with verified prices (2026-06-12)
- [docs/TESTING.md](docs/TESTING.md) — gate commands and the Kubuntu VM E2E checklist
- [docs/LINUX_COMPATIBILITY.md](docs/LINUX_COMPATIBILITY.md) — current Linux support
  matrix and packaging strategy
- [docs/MACOS.md](docs/MACOS.md) — macOS source setup, privacy permissions, limitations,
  and native verification
- [docs/PRODUCT_IMPROVEMENTS.md](docs/PRODUCT_IMPROVEMENTS.md) — prioritized Linux and
  macOS product/engineering backlog

## Credits

Viska is written from scratch but stands on the shoulders of two excellent projects:
[VocaLinux](https://github.com/jatinkrmalik/vocalinux) (GPL-3.0) and
[Speech Note](https://github.com/mkiol/dsnote) (MPL-2.0). Swedish models by
[KBLab](https://huggingface.co/KBLab) at the National Library of Sweden (Apache-2.0).

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE).
