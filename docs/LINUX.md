# Viska on Linux

## Linux first

Ubuntu/Kubuntu with KDE Plasma (Wayland) remains the Linux reference target. The native
matrix also covers Debian 12+ through `.deb` and experimental Arch Linux/Omarchy through
`.pkg.tar.zst`. Arch gets its own build because its rolling Python ABI cannot safely use
the Debian payload. Fedora and broader Linux support should go through Flatpak first so
the Python, Qt and speech-model dependencies stay predictable. macOS is a separate
platform adapter over the shared application core and must not weaken Linux behavior.

## NVIDIA accelerator for Debian-family Linux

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

## Tips

> **Terminal tip:** when Viska falls back to the clipboard, terminals usually paste with
> **Ctrl+Shift+V**, not Ctrl+V.

> **KDE Plasma/Wayland:** the Debian package recommends `wl-clipboard`. When it is
> available, Viska verifies the finished text through `wl-copy` and `wl-paste` before
> attempting automatic paste. Viska does not guess that the focused window is a terminal;
> use Ctrl+Shift+V there if automatic paste is unavailable.

> **Arch Linux / Omarchy:** use the native Arch package, not the Debian archive.
> Omarchy's Hyprland portal supplies global shortcuts; `wtype` and
> `wl-clipboard` provide direct insertion and a verified clipboard fallback.
