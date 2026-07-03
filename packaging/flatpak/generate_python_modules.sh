#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${SCRIPT_DIR}"

PYTHON="${PYTHON:-${ROOT}/.venv/bin/python}"
if [[ ! -x "${PYTHON}" ]]; then
  PYTHON="${PYTHON:-python3}"
fi

GENERATOR="${FLATPAK_PIP_GENERATOR:-}"
if [[ -z "${GENERATOR}" ]] && command -v flatpak-pip-generator >/dev/null 2>&1; then
  GENERATOR="$(command -v flatpak-pip-generator)"
fi
if [[ -z "${GENERATOR}" ]]; then
  BUILDER_LOCATION="$(flatpak info --show-location org.flatpak.Builder 2>/dev/null || true)"
  if [[ -n "${BUILDER_LOCATION}" ]]; then
    GENERATOR="${BUILDER_LOCATION}/files/bin/flatpak-pip-generator"
  fi
fi
if [[ ! -x "${GENERATOR}" ]]; then
  echo "flatpak-pip-generator not found. Install org.flatpak.Builder or set FLATPAK_PIP_GENERATOR." >&2
  exit 1
fi

"${PYTHON}" "${GENERATOR}" \
  --runtime=org.kde.Sdk//6.10 \
  --requirements-file=requirements-flatpak.txt \
  --output=python3-requirements \
  --prefer-wheels=numpy,onnxruntime,pywhispercpp,sounddevice,evdev,pynput \
  --wheel-arches=x86_64
