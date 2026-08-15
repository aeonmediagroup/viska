# Debian/Ubuntu packaging (S5-2)

`build_deb.py` builds an **amd64** package with no dpkg tooling required
(pure Python — works on the macOS dev machine too). Release CI supplies the
prebuilt Vulkan pywhispercpp wheel:

```sh
uv build --wheel          # or: python3 -m build --wheel
python3 packaging/deb/build_deb.py dist/viska-*.whl \
  --vulkan-wheel dist/vulkan/pywhispercpp-*.whl
# → dist/viska_<version>_amd64.deb
```

How the package works:

- Ships the Viska wheel, a Vulkan-enabled pywhispercpp wheel, desktop file,
  AppStream metainfo and icon. Vulkan is cross-vendor: Radeon and compatible
  integrated Ryzen graphics use it when Mesa/RADV exposes a working device.
- The wheel also carries the bundled English and Swedish proofreading prompts.
  Optional local automatic proofreading finishes before the editor, history,
  output delivery, clipboard and notification consume a transcript, just as it
  does when running from source.
- `postinst` creates `/opt/viska/venv` and installs the wheel with the
  `[stt,vad,linux]` extras from PyPI (PySide6, pywhispercpp, sounddevice,
  onnxruntime, evdev, pynput) — **installation needs internet** and pulls a
  few hundred MB. The bundled Vulkan wheel is force-installed afterwards, so
  user machines do not compile native whisper.cpp code. The distro Qt bindings
  lag too far behind, hence PyPI.
- `/usr/bin/viska` is a thin wrapper around the venv entrypoint.
- `/usr/bin/viska` also adds pip-installed cuBLAS/cuDNN directories to the process library
  path when the optional NVIDIA accelerator is present. CPU-only launch is unchanged.
- `/usr/bin/viska-gpu-setup` provides fixed `status` and `install` operations. `install`
  adds the wheel's `[cuda]` extra to `/opt/viska/venv` and verifies CTranslate2 against a
  real CUDA device; it deliberately never installs an NVIDIA driver.
- `postrm` removes the venv on uninstall/purge.

Install on the target machine:

```sh
sudo apt install ./viska_*_amd64.deb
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
- The amd64 package depends on `libvulkan1` and recommends
  `mesa-vulkan-drivers` and `vulkan-tools`. Viska never installs or replaces
  graphics drivers. On a Ryzen APU, a working Vulkan device — not the CPU name
  alone — is the compatibility check.
- AUR comes later (roadmap: "AUR later"); Flatpak manifest lives in
  `packaging/flatpak/` for the Flathub route.
