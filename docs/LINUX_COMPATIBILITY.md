# Linux compatibility

Viska is built and tested KDE Plasma-first, but the code is not tied to Kubuntu
only. Packaging support should expand in layers so the main app remains stable.

## Current release target

| Platform | Status | Install path | Notes |
| --- | --- | --- | --- |
| Kubuntu / Ubuntu KDE, Wayland | Primary target | `.deb` | Reference desktop for tray, shortcuts, file dialogs, sound cues and text injection. |
| Ubuntu GNOME, Wayland / X11 | Expected, needs full QA | `.deb` | Portal shortcuts and clipboard fallback should work; global hotkey and injection behavior need desktop-specific passes. |
| Debian stable/testing | Expected, needs install QA | `.deb` | Requires Python 3.11+, `python3-venv`, PortAudio, FFmpeg for import/export and the usual desktop portal packages. |
| Fedora KDE / GNOME | Planned via Flatpak first | Flatpak | RPM is possible later, but Flatpak is the lower-risk route because Python/Qt/STT dependencies stay bundled. |
| Other Linux desktops | Best effort after Flatpak | Flatpak | Core dictation should travel better than desktop integration; shortcuts and injection remain desktop-specific. |

## Distribution strategy

1. Keep the `.deb` as the fastest path for Kubuntu, Ubuntu and likely Debian.
2. Finish the Flatpak build before offering Fedora or "all Linux" downloads.
3. Add RPM only if we need a native Fedora package after Flatpak is verified.

The repository already contains `packaging/flatpak/se.idealvision.viska.yml`.
This environment currently does not have `flatpak-builder`,
`flatpak-pip-generator` or `rpmbuild` installed, so this release does not ship a
new Flatpak or RPM artifact. The next packaging task is to build the manifest on
a Linux builder with those tools, install it on Fedora/KDE and Ubuntu/GNOME, and
record the desktop integration gaps before exposing it on the public website.

## Desktop integration notes

- Recording and local transcription are regular app features and should work on
  any distribution with the required Python, Qt, audio and model dependencies.
- Push-to-talk/global shortcuts depend on desktop portals or low-level input
  backends. KDE Plasma and GNOME need separate verification because Wayland
  deliberately restricts global key capture.
- Text insertion uses a fallback ladder. Native injection is best on KDE, while
  other desktops may fall back to clipboard paste if portals or input tools are
  unavailable.
- AMD and Intel GPU acceleration should be documented as a separate build path
  for whisper.cpp/Vulkan. The default `.deb` still falls back to CPU when GPU
  acceleration is unavailable.
