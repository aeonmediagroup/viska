# Viska Flatpak

This directory contains the first CPU/local-first Flatpak packaging path for
Viska. It targets the KDE 6.10 runtime with `io.qt.PySide.BaseApp`, builds
PortAudio, installs the Python dependencies under `/app`, and packages the app
as `se.idealvision.viska`. The build script writes both a versioned bundle and
`dist/viska-latest.flatpak`.

Build the bundle from the repository root:

```bash
packaging/flatpak/build_flatpak.sh
```

Install and smoke-test the local bundle:

```bash
flatpak install --user dist/viska-latest.flatpak
flatpak run se.idealvision.viska --version
flatpak run --command=viska se.idealvision.viska --help
```

The default bundle does not include CUDA/NVIDIA experimental runtimes. It is
intended for the default local engines and optional cloud providers.

The ydotool injection socket is outside the sandbox. Users who explicitly need
that fallback can expose it with:

```bash
flatpak override --user --filesystem=xdg-run/.ydotool_socket se.idealvision.viska
```
