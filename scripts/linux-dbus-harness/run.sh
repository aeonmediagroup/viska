#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
BUILD="${VISKA_BUILD_DIR:-${TMPDIR:-/tmp}}/linux-dbus-harness"
mkdir -p "$BUILD"
# Set VISKA_BUILD_DIR to keep the build context on a volume with room for it.
cp "$ROOT/scripts/linux-dbus-harness/Dockerfile" "$BUILD/Dockerfile"
DOCKER_BUILDKIT=1 docker build --platform linux/amd64 -t viska-dbus-harness "$BUILD"
docker run --rm --platform linux/amd64 -v "$ROOT:/work:ro" viska-dbus-harness
