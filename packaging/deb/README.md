# Debian/Ubuntu packaging (S5-2)

Built and verified on the Kubuntu VM (not on the macOS dev machine).

Approach: a native `.deb` that installs the wheel into a private virtualenv
under `/opt/viska` (PySide6 from PyPI — the distro Qt bindings lag too far),
plus the desktop file and metainfo from `packaging/`.

```sh
# on the VM / CI:
python3 -m build --wheel
./packaging/deb/build-deb.sh dist/viska-*.whl
```

`control` template:

```
Package: viska
Version: <from pyproject>
Architecture: amd64
Maintainer: Ideal Vision <info@aeonmedia.se>
Depends: python3 (>= 3.11), libportaudio2, xdg-desktop-portal
Recommends: ydotool, ibus, pipewire
Section: sound
Priority: optional
Homepage: https://github.com/aeonmediagroup/viska
Description: System-wide speech-to-text dictation
 Dictate into any focused window with local Whisper models.
 Swedish-first (KBLab kb-whisper), cloud strictly opt-in, no telemetry.
```

Notes:

- `libportaudio2` backs the sounddevice wheel; `xdg-desktop-portal` provides
  GlobalShortcuts on Plasma 6 / GNOME 48+.
- `ydotool` is only Recommends: the injection ladder degrades to IBus or the
  clipboard without it, and the app explains how to enable `ydotoold`.
- AUR comes later (roadmap: "AUR later").
