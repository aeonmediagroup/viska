# Windows x64 preview build

This is an unsigned PyInstaller **one-folder** preview. Build it on a 64-bit
Windows host with Python 3.11:

```powershell
py -3.11 -m pip install -e ".[dev,stt,vad,windows]"
py -3.11 -m pip install "pyinstaller>=6.14"
./packaging/windows/build.ps1
```

The output is `dist/windows/Viska/Viska.exe` and
`dist/windows/Viska-windows-x64.zip`. Keep every file in the `Viska` folder
together. The preview is not code-signed; Windows SmartScreen may show a
warning until signed releases exist.

The package deliberately excludes Linux input/portal code and macOS bridges.
It includes QML, icons, model/pricing metadata, sound data and bundled
proofreading prompts. Windows runtime validation is performed by the hosted
Windows CI job; this source build path is not evidence of a tested release.
