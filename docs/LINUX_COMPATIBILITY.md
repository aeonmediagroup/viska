# Linux compatibility

Viska is built and tested KDE Plasma-first, but the code is not tied to Kubuntu
only. Packaging support should expand in layers so the main app remains stable.

## Current release target

| Platform | Status | Install path | Notes |
| --- | --- | --- | --- |
| Kubuntu / Ubuntu KDE, Wayland | Primary target | `.deb` | Reference desktop for tray, shortcuts, file dialogs, sound cues and text injection. |
| Ubuntu GNOME, Wayland / X11 | Expected, needs full QA | `.deb` | Portal shortcuts and clipboard fallback should work; global hotkey and injection behavior need desktop-specific passes. |
| Debian stable/testing | Expected, needs install QA | `.deb` | Requires Python 3.11+, `python3-venv`, PortAudio, FFmpeg for import/export and the usual desktop portal packages. |
| Fedora KDE / GNOME | Flatpak build available, needs desktop QA | Flatpak | RPM is possible later, but Flatpak is the lower-risk route because Python/Qt/STT dependencies stay bundled. |
| Other Linux desktops | Best effort through Flatpak | Flatpak | Core dictation should travel better than desktop integration; shortcuts and injection remain desktop-specific. |

## Distribution strategy

1. Keep the `.deb` as the fastest path for Kubuntu, Ubuntu and likely Debian.
2. Use the Flatpak bundle for Fedora and broader Linux testing before claiming
   full cross-desktop support.
3. Add RPM only if we need a native Fedora package after Flatpak is verified.

The repository contains a build-verified Flatpak path:

```bash
packaging/flatpak/build_flatpak.sh
flatpak install --user dist/viska-latest.flatpak
flatpak run se.idealvision.viska --version
```

The current Flatpak is CPU/local-first. It bundles the Python, Qt-facing and
speech dependencies needed for the default local engines, but it does not ship
CUDA/NVIDIA experimental runtimes. The next compatibility task is a desktop QA
pass on Fedora KDE/GNOME and Ubuntu GNOME, focused on global shortcuts, tray
behavior, audio capture and text insertion fallbacks.

## Desktop integration notes

- Recording and local transcription are regular app features and should work on
  any distribution with the required Python, Qt, audio and model dependencies.
- Push-to-talk/global shortcuts depend on desktop portals or low-level input
  backends. KDE Plasma and GNOME need separate verification because Wayland
  deliberately restricts global key capture.
- Text insertion uses a fallback ladder. Native injection is best on KDE, while
  other desktops may fall back to clipboard paste if portals or input tools are
  unavailable.
- The ydotool injection socket lives outside the Flatpak sandbox. Users who need
  that rung can expose it with:

```bash
flatpak override --user --filesystem=xdg-run/.ydotool_socket se.idealvision.viska
```

- AMD and Intel GPU acceleration should be documented as a separate build path
  for whisper.cpp/Vulkan. The default `.deb` still falls back to CPU when GPU
  acceleration is unavailable.
