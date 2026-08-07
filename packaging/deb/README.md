# Debian/Ubuntu packaging (S5-2)

`build_deb.py` builds an **Architecture: all** package with no dpkg tooling
required (pure Python — works on the macOS dev machine too):

```sh
uv build --wheel          # or: python3 -m build --wheel
python3 packaging/deb/build_deb.py dist/viska-*.whl
# → dist/viska_<version>_all.deb
```

How the package works:

- Ships the pure-Python wheel + desktop file, AppStream metainfo and icon.
- The wheel also carries the bundled English and Swedish proofreading prompts.
  Optional local automatic proofreading finishes before the editor, history,
  output delivery, clipboard and notification consume a transcript, just as it
  does when running from source.
- `postinst` creates `/opt/viska/venv` and installs the wheel with the
  `[stt,vad,linux]` extras from PyPI (PySide6, pywhispercpp, sounddevice,
  onnxruntime, evdev, pynput) — **installation needs internet** and pulls a
  few hundred MB. The distro Qt bindings lag too far behind, hence PyPI.
- `/usr/bin/viska` is a thin wrapper around the venv entrypoint.
- `/usr/bin/viska` also adds pip-installed cuBLAS/cuDNN directories to the process library
  path when the optional NVIDIA accelerator is present. CPU-only launch is unchanged.
- `/usr/bin/viska-gpu-setup` provides fixed `status` and `install` operations. `install`
  adds the wheel's `[cuda]` extra to `/opt/viska/venv` and verifies CTranslate2 against a
  real CUDA device; it deliberately never installs an NVIDIA driver.
- `postrm` removes the venv on uninstall/purge.

Install on the target machine:

```sh
sudo apt install ./viska_*_all.deb
```

Optional NVIDIA acceleration after installing a distribution-supported driver:

```sh
sudo viska-gpu-setup install
viska-gpu-setup status
```

Notes:

- `libportaudio2` backs the sounddevice wheel; `xdg-desktop-portal` provides
  GlobalShortcuts on Plasma 6 / GNOME 48+ (Recommends).
- `ydotool`/`ibus` are Recommends only: the injection ladder degrades to the
  clipboard without them and the app explains how to enable each rung.
- If pywhispercpp has no wheel for the target arch, pip builds it from source:
  `sudo apt install build-essential cmake` first.
- AUR comes later (roadmap: "AUR later"); Flatpak manifest lives in
  `packaging/flatpak/` for the Flathub route.
