# Arch Linux packaging

Viska provides a native **x86_64** Arch package for Arch Linux and Arch-based
desktops, including Omarchy/Hyprland. The release artifact is a standard
`.pkg.tar.zst` package built in a clean `archlinux:base-devel` CI container
using Arch's current Python 3.14. The package pins that interpreter ABI and
must be rebuilt for a future Python 3.15 transition.

Install a downloaded release artifact with:

```sh
sudo pacman -U ./viska-<version>-1-x86_64.pkg.tar.zst
```

The package contains Viska, its Python environment and the CPU whisper.cpp
runtime. Package installation does not invoke `pip`, compile native code, or
fetch Viska dependencies. Normal Arch system-library dependencies are resolved
by pacman.

## Wayland and Omarchy

For global shortcuts and automatic background delivery on a Hyprland session,
install the optional desktop components:

```sh
sudo pacman -S xdg-desktop-portal xdg-desktop-portal-hyprland wl-clipboard wtype
```

`xdg-desktop-portal-hyprland` is the official Arch package providing the
Hyprland portal backend. Viska uses the XDG GlobalShortcuts portal where the
desktop exposes it. `wl-clipboard` provides reliable clipboard publication;
`wtype` is used only when the compositor permits synthetic text input. The app
keeps clipboard and notification fallbacks when direct input is unavailable.

`ydotool`, `pipewire`, and `ffmpeg` remain optional integrations for input
fallbacks, audio capture and audio-file import respectively. CUDA is not
bundled in this first Arch package; it runs a CPU whisper.cpp runtime by
default.

## Release build

Release CI first builds the project wheel, places it beside `PKGBUILD`, and
runs `makepkg` as an unprivileged build user. `build()` downloads/builds the
wheelhouse in CI, including the current Arch CPython CPU `pywhispercpp` wheel
with `GGML_NATIVE=OFF`. `package()` installs from that local wheelhouse into
the package image only.

The clean smoke job installs the finished package with `pacman -U`, verifies
`viska --version`, imports the app, starts Qt with the offscreen backend, and
loads/transcribes the pinned tiny Whisper model on CPU. It proves portable
packaging, not Hyprland permissions or physical-GPU performance; those require
field testing on the target desktop.
