#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
BUILD=/path/to/builds/linux-dbus-harness
mkdir -p "$BUILD"
# Build context lives on the external volume, never on the Mac's internal disk.
DOCKER_BUILDKIT=1 docker build --platform linux/amd64 -f "$ROOT/scripts/linux-dbus-harness/Dockerfile" -t viska-dbus-harness "$BUILD"
docker run --rm --platform linux/amd64 -v "$ROOT:/work:ro" viska-dbus-harness
