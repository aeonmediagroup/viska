#!/usr/bin/env bash
# Build the LGPL FFmpeg that ships inside Viska.app (Apple Silicon, static).
#
# Viska uses FFmpeg to decode imported audio and film sound, to extract the sound of films before
# a Viska Server upload, and to export OGG/Opus. This script builds exactly that and nothing else:
# no GPL or non-free parts, no network protocols, no video codecs.
#
# Run it before packaging/macos/build_app.py (see packaging/macos/README.md). The result is
#   build/macos-ffmpeg/out/ffmpeg       the executable
#   build/macos-ffmpeg/out/LICENSE.md   the licence notice that ships next to it
#   build/macos-ffmpeg/build.log        the full log, with `ffmpeg -version` and `-buildconf`
#
# Needs: macOS on Apple Silicon, Xcode command line tools, curl, make, shasum, tar, xz.
set -euo pipefail

FFMPEG_VERSION="9.0.2"
FFMPEG_URL="https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz"
# Checked against the release signature (key FCF986EA15E6E293A5644F10B4322F04D67658D8).
FFMPEG_SHA256="8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e"

# The OGG export uses `-c:a libopus`, so libopus is linked in statically (BSD licence).
OPUS_VERSION="1.5.2"
OPUS_URL="https://downloads.xiph.org/releases/opus/opus-${OPUS_VERSION}.tar.gz"
# From https://downloads.xiph.org/releases/opus/SHA256SUMS.txt
OPUS_SHA256="65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1"

MIN_MACOS="13.0" # LSMinimumSystemVersion in viska.spec

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="${ROOT}/build/macos-ffmpeg"
OUT="${WORK}/out"
LOG="${WORK}/build.log"
PREFIX="${WORK}/prefix"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "build_ffmpeg.sh builds the Apple Silicon FFmpeg and must run on an arm64 Mac." >&2
  exit 1
fi
for tool in curl make shasum tar xz clang strip otool lipo; do
  command -v "$tool" >/dev/null || { echo "Missing tool: $tool" >&2; exit 1; }
done

mkdir -p "${WORK}/downloads" "${WORK}/bin" "${WORK}/tmp" "${OUT}"
export TMPDIR="${WORK}/tmp"
exec > >(tee "${LOG}") 2>&1
echo "== Viska FFmpeg ${FFMPEG_VERSION} + Opus ${OPUS_VERSION} ($(date -u +%Y-%m-%dT%H:%M:%SZ))"

verify() { # file sha256
  [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$2" ]
}

fetch() { # url sha256 destination
  local url="$1" sha="$2" dest="$3"
  if [ -f "$dest" ] && verify "$dest" "$sha"; then
    echo "Using the verified download ${dest##*/}"
    return
  fi
  rm -f "$dest"
  echo "Downloading ${url}"
  curl --fail --location --silent --show-error --retry 3 --output "$dest" "$url"
  if ! verify "$dest" "$sha"; then
    echo "Checksum mismatch for ${dest##*/}: expected ${sha}, got $(shasum -a 256 "$dest" | cut -d' ' -f1)" >&2
    rm -f "$dest"
    exit 1
  fi
}

FFMPEG_TAR="${WORK}/downloads/ffmpeg-${FFMPEG_VERSION}.tar.xz"
OPUS_TAR="${WORK}/downloads/opus-${OPUS_VERSION}.tar.gz"
fetch "$FFMPEG_URL" "$FFMPEG_SHA256" "$FFMPEG_TAR"
fetch "$OPUS_URL" "$OPUS_SHA256" "$OPUS_TAR"

JOBS="$(sysctl -n hw.ncpu)"
COMMON_FLAGS="-arch arm64 -mmacosx-version-min=${MIN_MACOS}"

# -- libopus (static) ---------------------------------------------------------------------
rm -rf "${WORK}/opus-${OPUS_VERSION}" "${PREFIX}"
tar -xf "$OPUS_TAR" -C "$WORK"
(
  cd "${WORK}/opus-${OPUS_VERSION}"
  ./configure --prefix="$PREFIX" --disable-shared --enable-static --disable-doc \
    --disable-extra-programs CC=clang CFLAGS="-O2 ${COMMON_FLAGS}" LDFLAGS="${COMMON_FLAGS}"
  make -j"$JOBS"
  make install
)

# FFmpeg finds libopus through pkg-config, which this Mac does not have. This stand-in answers
# for the one library built above.
cat > "${WORK}/bin/pkg-config" <<SHIM
#!/bin/sh
mode=""; names=""
for arg in "\$@"; do
  case "\$arg" in
    --exists|--cflags|--libs|--modversion) mode="\$arg" ;;
    --print-errors|--static|--short-errors) ;;
    --version) echo "0.29.2"; exit 0 ;;
    -*) ;;
    *) names="\$names \$arg" ;;
  esac
done
for name in \$names; do
  [ "\$name" = "opus" ] || { echo "Package \$name was not found" >&2; exit 1; }
done
case "\$mode" in
  --exists) ;;
  --cflags) echo "-I${PREFIX}/include/opus" ;;
  --libs) echo "-L${PREFIX}/lib -lopus -lm" ;;
  --modversion) echo "${OPUS_VERSION}" ;;
esac
SHIM
chmod +x "${WORK}/bin/pkg-config"

# -- FFmpeg -------------------------------------------------------------------------------
rm -rf "${WORK}/ffmpeg-${FFMPEG_VERSION}"
tar -xf "$FFMPEG_TAR" -C "$WORK"

DEMUXERS="mov,matroska,avi,asf,mpegts,mpegps,ogg,wav,mp3,aac,flac,flv"
DECODERS="aac,aac_latm,mp3,mp3float,mp2,mp2float,opus,vorbis,flac,alac,ac3,ac3_fixed,eac3,wmav1,wmav2"
DECODERS="${DECODERS},pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8,pcm_alaw,pcm_mulaw,pcm_s16be"
PARSERS="aac,aac_latm,ac3,flac,mpegaudio,opus,vorbis"
# pcm_f32le is the raw f32le output the decoder reads from a pipe.
MUXERS="pcm_f32le,wav,flac,ogg,opus"
ENCODERS="pcm_f32le,pcm_s16le,flac,libopus"
FILTERS="aresample,aformat,anull,atrim"
PROTOCOLS="file,pipe"

(
  cd "${WORK}/ffmpeg-${FFMPEG_VERSION}"
  ./configure \
    --prefix="${WORK}/ffmpeg-prefix" \
    --cc=clang --arch=arm64 --target-os=darwin \
    --pkg-config="${WORK}/bin/pkg-config" --pkg-config-flags=--static \
    --extra-cflags="${COMMON_FLAGS} -I${PREFIX}/include" \
    --extra-ldflags="${COMMON_FLAGS} -L${PREFIX}/lib" \
    --disable-everything --disable-autodetect --disable-network \
    --disable-shared --enable-static \
    --disable-doc --disable-debug \
    --disable-ffplay --disable-ffprobe --enable-ffmpeg \
    --disable-avdevice --disable-swscale \
    --enable-libopus \
    --enable-protocol="${PROTOCOLS}" \
    --enable-demuxer="${DEMUXERS}" \
    --enable-parser="${PARSERS}" \
    --enable-decoder="${DECODERS}" \
    --enable-encoder="${ENCODERS}" \
    --enable-muxer="${MUXERS}" \
    --enable-filter="${FILTERS}"
  make -j"$JOBS" ffmpeg
)

BUILT="${WORK}/ffmpeg-${FFMPEG_VERSION}/ffmpeg"
cp "$BUILT" "${OUT}/ffmpeg"
strip -x "${OUT}/ffmpeg"

# -- Checks -------------------------------------------------------------------------------
echo "== ffmpeg -version"
"${OUT}/ffmpeg" -version
echo "== ffmpeg -buildconf"
"${OUT}/ffmpeg" -hide_banner -buildconf
echo "== ffmpeg -L"
"${OUT}/ffmpeg" -hide_banner -L | head -n 8
echo "== otool -L (libavutil also pulls in CoreFoundation/CoreVideo/CoreMedia; all ship with macOS)"
otool -L "${OUT}/ffmpeg"
echo "== lipo -archs: $(lipo -archs "${OUT}/ffmpeg")"

fail() { echo "Build check failed: $1" >&2; exit 1; }
conf="$("${OUT}/ffmpeg" -hide_banner -buildconf)"
case "$conf" in *--enable-gpl*|*--enable-nonfree*|*--enable-version3*) fail "not an LGPL v2.1 build" ;; esac
licence="$("${OUT}/ffmpeg" -hide_banner -L)"
case "$licence" in *"GNU Lesser General Public"*) ;; *) fail "ffmpeg -L is not LGPL" ;; esac
[ "$(lipo -archs "${OUT}/ffmpeg")" = "arm64" ] || fail "not arm64"
if otool -L "${OUT}/ffmpeg" | tail -n +2 | grep -v -E '^\s+(/usr/lib/|/System/Library/)'; then
  fail "links a library outside the system"
fi
encoders="$("${OUT}/ffmpeg" -hide_banner -encoders 2>/dev/null)"
case "$encoders" in *libopus*) ;; *) fail "libopus encoder missing" ;; esac
muxers="$("${OUT}/ffmpeg" -hide_banner -muxers 2>/dev/null)"
for name in f32le wav flac ogg; do
  case "$muxers" in *" ${name} "*) ;; *) fail "muxer ${name} missing" ;; esac
done

# -- Licence notice that ships next to the binary ------------------------------------------
BINARY_SHA="$(shasum -a 256 "${OUT}/ffmpeg" | cut -d' ' -f1)"
SOURCE_DIR="${WORK}/ffmpeg-${FFMPEG_VERSION}"
{
  cat <<NOTICE
# FFmpeg licence and source notice

Viska.app includes an FFmpeg ${FFMPEG_VERSION} executable (\`ffmpeg\`) that Viska runs as a
separate program to decode audio and film sound and to write OGG/Opus files. It is built for
Apple Silicon (arm64, macOS ${MIN_MACOS} or newer) as a static LGPL v2.1-or-later build, without
any GPL or non-free components, and contains only the decoders, demuxers, filters and encoders
Viska needs. The Opus encoder is libopus ${OPUS_VERSION}, linked statically (BSD licence, below).

FFmpeg is a trademark of Fabrice Bellard. FFmpeg is copyright the FFmpeg developers.

## Source and rebuilding

- FFmpeg source: ${FFMPEG_URL}
  SHA-256 ${FFMPEG_SHA256}
- Opus source: ${OPUS_URL}
  SHA-256 ${OPUS_SHA256}
- Build script and configuration: \`packaging/macos/build_ffmpeg.sh\` in the Viska source
  tree (https://getviska.app). The configuration is listed below.
- SHA-256 of this executable: ${BINARY_SHA}

To replace this FFmpeg with your own build of the same sources, put your executable at
\`Viska.app/Contents/Frameworks/ffmpeg/ffmpeg\`, or install FFmpeg through Homebrew and remove
this one. The source files above and the script are all that is needed to reproduce it.

## Build configuration

\`\`\`
$(printf '%s\n' "$conf")
\`\`\`

## GNU Lesser General Public License, version 2.1

NOTICE
  cat "${SOURCE_DIR}/COPYING.LGPLv2.1"
  printf '\n## Opus (BSD licence)\n\n'
  cat "${WORK}/opus-${OPUS_VERSION}/COPYING"
} > "${OUT}/LICENSE.md"

echo "== Done"
ls -l "${OUT}"
echo "ffmpeg ${FFMPEG_VERSION}, sha256 ${BINARY_SHA}"
