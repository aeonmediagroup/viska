#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
APP_ID="se.idealvision.viska"
MANIFEST="packaging/flatpak/${APP_ID}.yml"
BUILD_DIR="${ROOT}/.flatpak-build"
REPO_DIR="${ROOT}/dist/flatpak/repo"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "${ROOT}/pyproject.toml")"
ARCH="$(uname -m)"
BUNDLE="${ROOT}/dist/viska_${VERSION}_${ARCH}.flatpak"
LATEST_BUNDLE="${ROOT}/dist/viska-latest.flatpak"
RUNTIME_REPO="https://dl.flathub.org/repo/flathub.flatpakrepo"

cd "${ROOT}"

rm -rf "${REPO_DIR}"
mkdir -p "${ROOT}/dist/flatpak"

flatpak run --command=flatpak-builder org.flatpak.Builder \
  --user \
  --force-clean \
  --disable-rofiles-fuse \
  --repo="${REPO_DIR}" \
  "${BUILD_DIR}" \
  "${MANIFEST}"

flatpak build-bundle \
  "${REPO_DIR}" \
  "${BUNDLE}" \
  "${APP_ID}" \
  --runtime-repo="${RUNTIME_REPO}"

cp "${BUNDLE}" "${LATEST_BUNDLE}"

echo "Built ${BUNDLE}"
echo "Built ${LATEST_BUNDLE}"
