# Debian 12+ and Ubuntu packaging

`build_deb.py` builds an **amd64** package with no dpkg tooling required
(pure Python — works on the macOS dev machine too). Release CI supplies
prebuilt Vulkan pywhispercpp wheels for CPython 3.11, 3.12 and 3.13:

```sh
uv build --wheel          # or: python3 -m build --wheel
python3 packaging/deb/build_deb.py dist/viska-*.whl \
  --vulkan-wheel dist/vulkan/pywhispercpp-*-cp311-cp311-linux_x86_64.whl \
  dist/vulkan/pywhispercpp-*-cp312-cp312-linux_x86_64.whl \
  dist/vulkan/pywhispercpp-*-cp313-cp313-linux_x86_64.whl
# → dist/viska_<version>_amd64.deb
```

How the package works:

- Ships the Viska wheel, ABI-specific Vulkan-enabled pywhispercpp wheels,
  desktop file, AppStream metainfo and icon. `postinst` selects only the wheel
  matching the virtualenv's exact CPython ABI; it never installs a cp311 wheel
  into Python 3.12. Vulkan is cross-vendor: Radeon and compatible integrated
  Ryzen graphics use it when Mesa/RADV exposes a working device.
- Uses standard Debian XZ payload compression with a 32 MiB dictionary to
  share repeated native library data across the bundled wheels and keep the
  all-ABI download compact. Wheel contents and checksums are not rewritten.
- Release CI builds every bundled ABI wheel from Debian Bookworm and passes
  `-DGGML_NATIVE=OFF`, so the native CPU code does not assume instruction sets
  from the build machine. Bookworm's libc baseline is compatible with Ubuntu
  24.04. Bookworm's Vulkan headers are too old for the pinned pywhispercpp
  1.5.0 source,
  so CI checksum-verifies and CMake-installs Vulkan-Headers v1.3.280 under
  `/usr/local` for the wheel build only; it explicitly selects those headers
  while retaining the distro `libvulkan1` runtime loader. CI then installs the
  finished package in clean Debian 12 and Ubuntu 24.04 containers, checks
  `viska --version`, and loads the pinned tiny model with GPU use disabled.
  This is a CPU runtime smoke test only; it installs no graphics driver and
  does not validate a physical KDE session or GPU.
- Declares the Qt runtime's system libraries as package dependencies rather
  than relying on a developer machine's existing desktop packages. The clean
  install smoke also imports the app and audio modules, starts offscreen Qt,
  and transcribes synthetic silence without opening a microphone.
- Declares `libgomp1` explicitly: the native whisper.cpp CPU backend links to
  OpenMP even when a Vulkan runtime is bundled. It must not depend on another
  application having installed that library first.
- The wheel also carries the bundled English and Swedish proofreading prompts.
  Optional local automatic proofreading finishes before the editor, history,
  output delivery, clipboard and notification consume a transcript, just as it
  does when running from source.
- `postinst` creates `/opt/viska/venv` and installs the wheel with the
  `[stt,vad,linux,host]` extras from PyPI (PySide6-Essentials, pywhispercpp, sounddevice,
  onnxruntime, evdev, pynput, starlette, uvicorn, segno; `[linux]` and `[host]` are
  best-effort) — **installation needs internet** and downloads roughly 140 MB
  (about 160 MB less than before 0.8.1, when PySide6-Addons came along). After all
  dependency extras finish, the matching bundled Vulkan wheel is force-installed, so user machines do not compile native
  whisper.cpp code. If the system Python ABI has no bundled Vulkan wheel, the
  standard CPU pywhispercpp runtime is kept or requested as a binary-only
  wheel. An unsupported Python ABI needs a published binary CPU wheel; when
  PyPI has none, `pip` fails during package configuration rather than compiling
  native code or leaving an incomplete speech-to-text installation. The distro
  Qt bindings lag too far behind, hence PyPI.
- `/usr/bin/viska` is a thin wrapper around the venv entrypoint.
- `/usr/bin/viska` also adds pip-installed cuBLAS/cuDNN directories to the process library
  path when the optional NVIDIA accelerator is present. CPU-only launch is unchanged.
- `/usr/bin/viska-gpu-setup` provides fixed `status` and `install` operations. `install`
  adds the wheel's `[cuda]` extra to `/opt/viska/venv` and verifies CTranslate2 against a
  real CUDA device; it deliberately never installs an NVIDIA driver.
- `postrm` removes the venv on uninstall/purge.

Install on Debian 12+ or Ubuntu 24.04+:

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
- Arch Linux uses the separate binary package in `packaging/arch/`; Flatpak
  manifest lives in `packaging/flatpak/` for the Flathub route.
- This source and CI configuration expects release CI to build and validate all
  three ABI wheels. It does not retroactively add cp312/cp313 wheels to an
  already published `.deb`; rebuild and clean-target validation are required
  before publishing a fixed release.
