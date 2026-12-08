# Local macOS app bundle

This directory builds an unsigned `Viska.app` for local testing. It is not a release
artifact and must not be distributed. The local bundle uses the product identity
`se.idealvision.viska` so Finder, Launchpad and macOS privacy settings recognize it as
Viska.

From the repository root:

```sh
uv pip install --python .venv/bin/python "pyinstaller>=6.14"
packaging/macos/build_ffmpeg.sh
.venv/bin/python packaging/macos/build_app.py
open "dist/macos/Viska.app"
```

### Bundled FFmpeg

Importing audio and films, extracting the sound for a Viska Server upload and exporting OGG
all run FFmpeg. `Viska.app` carries its own, so it does not depend on Homebrew.
`packaging/macos/build_ffmpeg.sh` downloads the pinned FFmpeg and libopus sources, checks their
SHA-256 sums (and stops on a mismatch), and builds a static arm64 FFmpeg under
`build/macos-ffmpeg/` (git-ignored). It is LGPL only (no `--enable-gpl`, no
`--enable-nonfree`) with `--disable-everything` and then just what Viska uses: the `file` and
`pipe` protocols, the `mov`, `matroska`, `avi`, `asf`, `mpegts`, `mpegps`, `ogg`, `wav`, `mp3`,
`aac`, `flac` and `flv` demuxers, the common audio decoders (AAC, MP3, MP2, Opus, Vorbis, FLAC,
ALAC, AC-3, E-AC-3, WMA, PCM), and the encoders for raw f32le, WAV, FLAC and Opus (libopus,
BSD, built statically for the OGG export). It needs Xcode's command line tools, `curl`, `make`
and `xz`, takes about a minute, and writes the full log (with `ffmpeg -version` and
`-buildconf`) to `build/macos-ffmpeg/build.log`.

`viska.spec` copies the result into the app as `ffmpeg/ffmpeg` with `ffmpeg/LICENSE.md` (the
LGPL text, the source references and the build configuration) and stops with a message when
`build/macos-ffmpeg/out/` is missing. At run time the app uses its own FFmpeg first, then `PATH`
and Homebrew. `sign_and_notarize.py` signs the loose binary with the other Mach-O files.

The app bundle includes Viska's QML, data files, proofreading prompt JSON files, PySide6-Essentials
runtime, Quartz bridge, and local STT runtime from the active virtual environment. Rebuild
it after source or dependency changes.

The Apple Silicon bundle includes ONNX Runtime and the pinned Silero v5.1.2
voice-activity model (MIT; SHA-256
`2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f`).
This lets live dictation trim silent edges even when automatic stopping is off.
Audio stays in memory; no additional model download or cloud request is needed.
Keep the `vad` extra installed in the build environment.

`assets/viska-mint-0548.icns` is the bundle icon, generated from the checked-in
`assets/viska-icon-final.svg`. Its versioned name forces a fresh Finder/Dock resource identity
after replacing the runtime icon. The checked-in SVG is the editable source of truth for the
slightly heavier, flat-ended V mark.
`assets/viska-v-fallback.png` preserves the previous simple V icon
as a clearly named fallback asset.

On first use, macOS can request:

- **Microphone** when recording starts. The development bundle contains the required
  purpose string.
- **Input Monitoring** for the global gesture and fallback shortcut. Enable
  **Viska** under **System Settings → Privacy & Security → Input Monitoring**, quit
  the app completely, and open it again.

Accessibility is not required for the default clipboard path. It is requested
only when the user enables auto-paste into a captured background app.

## Developer ID signing and notarisation

Release builds are signed with `Developer ID Application: Aeon Media Group AB
(TEAMID)` and notarised with an App Store Connect API key, so no Apple ID is
signed in on the build Mac. The private key, certificate and API key live in
`~/.viska-signing/` (mode 700); the identity is in the login keychain.

```sh
.venv/bin/python packaging/macos/build_app.py
VISKA_SIGN_IDENTITY="Developer ID Application: Aeon Media Group AB (TEAMID)" \
VISKA_NOTARY_KEY=~/.viska-signing/AuthKey_XXXXXXXXXX.p8 \
VISKA_NOTARY_KEY_ID=XXXXXXXXXX VISKA_NOTARY_ISSUER=00000000-0000-0000-0000-000000000000 \
.venv/bin/python packaging/macos/sign_and_notarize.py --version X.Y.Z --out dist/macos
```

The script signs every Mach-O inside-out with the hardened runtime and
`viska.entitlements`, notarises and staples the app, then builds, signs,
notarises and staples the DMG, and checks it with `spctl`.
