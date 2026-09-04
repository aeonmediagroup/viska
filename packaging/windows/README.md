# Windows x64 preview build

This produces an unsigned, per-user Inno Setup installer and a portable
PyInstaller **one-folder** ZIP. Build on a 64-bit Windows host with Python
3.11. The build tooling is pinned in `requirements-build.txt`.

```powershell
py -3.11 -m pip install -c packaging/windows/constraints.txt -e ".[dev,vad,windows]"
$env:CMAKE_ARGS = "-DGGML_NATIVE=OFF -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF"
py -3.11 -m pip install -c packaging/windows/constraints.txt --no-binary pywhispercpp pywhispercpp sounddevice numpy
py -3.11 -m pip install -c packaging/windows/constraints.txt -r packaging/windows/requirements-build.txt
choco install innosetup --version=6.5.4 -y --no-progress
./packaging/windows/build.ps1
```

The output is `dist/windows/Viska/Viska.exe`, a versioned
`dist/windows/Viska-*-windows-x64-setup.exe`, and
`dist/windows/Viska-windows-x64.zip`. The installer runs without elevation,
adds a Start-menu shortcut, offers an unchecked desktop shortcut, and installs
to `%LocalAppData%\\Programs\\Viska`. It never owns the user settings or model
directories, so both update and uninstall preserve them. Keep every file in
the `Viska` folder together when using the ZIP.

FFmpeg is the exact checksum-verified BtbN LGPL static build declared in
`build_windows.py`. The frozen package includes its `LICENSE.txt` and a source
notice next to `_internal/ffmpeg/ffmpeg.exe`.

The package deliberately excludes Linux input/portal code and macOS bridges.
It includes QML, icons, model/pricing metadata, sound data and bundled
proofreading prompts. The build refuses to archive a bundle missing Qt's
Windows/QML plugins, ONNX Runtime, QML/data, or FFmpeg. Windows runtime
validation is performed by the hosted Windows CI job; this source build path
is not evidence of a tested release.
