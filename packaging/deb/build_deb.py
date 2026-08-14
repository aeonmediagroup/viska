#!/usr/bin/env python3
"""Build the Viska .deb — pure Python, no dpkg needed (runs on macOS too).

The package is Architecture: all. It ships the pure-Python wheel plus the
desktop integration files; postinst creates a virtualenv under /opt/viska
and installs the wheel with the [stt,vad,linux] extras from PyPI (the
native pieces — PySide6, pywhispercpp, sounddevice — arrive as wheels for
the target architecture). Installation therefore needs internet.

Usage:  python3 packaging/deb/build_deb.py dist/viska-*.whl
Output: dist/viska_<version>_all.deb
"""

from __future__ import annotations

import io
import re
import sys
import tarfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
EXTRAS = "stt,vad"  # required; [linux] remains best-effort in postinst
DEPS_MARKER = "stt-vad-linux-v2"

CONTROL_TEMPLATE = """\
Package: viska
Version: {version}
Architecture: all
Maintainer: Ideal Vision <info@aeonmedia.se>
Installed-Size: {installed_size_kb}
Depends: python3 (>= 3.11), python3-venv, python3-dev, libportaudio2
Recommends: xdg-desktop-portal, ydotool, ibus, wl-clipboard, pipewire,
 pipewire-bin | pulseaudio-utils | alsa-utils, ffmpeg
Section: sound
Priority: optional
Homepage: https://github.com/aeonmediagroup/viska
Description: System-wide speech-to-text dictation
 Dictate into any focused window with local Whisper models. Swedish-first
 (KBLab kb-whisper), cloud strictly opt-in, no telemetry.
 .
 This package installs Python dependencies from PyPI into /opt/viska/venv
 during first configuration. Upgrades reuse the existing virtualenv when
 the dependency set has not changed.
"""

POSTINST = f"""\
#!/bin/sh
set -e
case "$1" in
  configure)
    marker=/opt/viska/venv/.viska-deps
    if [ -x /opt/viska/venv/bin/python ] && [ -f "$marker" ] \\
      && [ "$(cat "$marker")" = "{DEPS_MARKER}" ]; then
      echo "Viska: reusing existing Python environment"
      echo "Viska: installing updated app wheel only"
      /opt/viska/venv/bin/pip install --no-deps --upgrade "/opt/viska/{{wheel_name}}"
    else
      echo "Viska: creating /opt/viska/venv and installing Python dependencies"
      echo "Viska: (PySide6 etc. — a few hundred MB from PyPI, this takes a while)"
      python3 -m venv /opt/viska/venv
      /opt/viska/venv/bin/pip install --upgrade pip
      /opt/viska/venv/bin/pip install "/opt/viska/{{wheel_name}}[{EXTRAS}]"
      # evdev/pynput power the opt-in double-tap hotkey; they compile C and
      # must never block the install (first VM run: missing Python.h).
      /opt/viska/venv/bin/pip install "/opt/viska/{{wheel_name}}[linux]" \\
        || echo "Viska: optional [linux] hotkey extra failed — the app works without it"
      echo "{DEPS_MARKER}" > "$marker"
    fi
    if ! /opt/viska/venv/bin/python - <<'PY'
from viska.core.i18n import compile_translations

raise SystemExit(0 if compile_translations() else 1)
PY
    then
      echo "Viska: translation compilation failed — falling back to source language"
    fi
    echo "Viska: installed. Start it with 'viska' or from the application menu."
    ;;
esac
exit 0
"""

POSTRM = """\
#!/bin/sh
set -e
case "$1" in
  remove|purge)
    rm -rf /opt/viska/venv
    rmdir /opt/viska 2>/dev/null || true
    ;;
esac
exit 0
"""

LAUNCHER = """\
#!/bin/sh
venv=/opt/viska/venv
cuda_libs=
for cuda_lib in "$venv"/lib/python*/site-packages/nvidia/cublas/lib \\
                "$venv"/lib/python*/site-packages/nvidia/cudnn/lib; do
  if [ -d "$cuda_lib" ]; then
    cuda_libs="${cuda_libs:+$cuda_libs:}$cuda_lib"
  fi
done
if [ -n "$cuda_libs" ]; then
  export LD_LIBRARY_PATH="$cuda_libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
exec /opt/viska/venv/bin/viska "$@"
"""

GPU_SETUP = """\
#!/bin/sh
# This helper deliberately installs only Viska's optional CUDA Python extra.
# NVIDIA drivers remain the administrator's responsibility.
set -eu

venv_python=/opt/viska/venv/bin/python
wheel=/opt/viska/{wheel_name}

set_cuda_paths() {{
  cuda_libs=
  for cuda_lib in /opt/viska/venv/lib/python*/site-packages/nvidia/cublas/lib \\
                  /opt/viska/venv/lib/python*/site-packages/nvidia/cudnn/lib; do
    if [ -d "$cuda_lib" ]; then
      cuda_libs="${{cuda_libs:+$cuda_libs:}}$cuda_lib"
    fi
  done
  if [ -n "$cuda_libs" ]; then
    export LD_LIBRARY_PATH="$cuda_libs${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"
  fi
}}

usage() {{
  echo "usage: viska-gpu-setup status|install" >&2
  exit 2
}}

[ "$#" -eq 1 ] || usage
case "$1" in
  status)
    [ -x "$venv_python" ] || {{ echo "Viska is not configured yet." >&2; exit 1; }}
    set_cuda_paths
    exec "$venv_python" -m viska.core.cuda_runtime --json
    ;;
  install)
    [ -x "$venv_python" ] || {{ echo "Viska is not configured yet." >&2; exit 1; }}
    if [ "$(id -u)" -ne 0 ]; then
      echo "Run 'sudo viska-gpu-setup install' to modify /opt/viska/venv." >&2
      exit 1
    fi
    echo "Viska: installing its optional CUDA runtime."
    echo "Viska: NVIDIA drivers are not installed by this helper."
    "$venv_python" -m pip install --upgrade "$wheel[cuda]"
    set_cuda_paths
    exec "$venv_python" -m viska.core.cuda_runtime --json --require-cuda
    ;;
  *) usage ;;
esac
"""

COPYRIGHT = """\
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: viska
Source: https://github.com/aeonmediagroup/viska

Files: *
Copyright: 2026 Ideal Vision <info@aeonmedia.se>
License: GPL-3.0-only
 On Debian systems the full text of the GNU General Public License v3 can
 be found in /usr/share/common-licenses/GPL-3.
"""


def debian_version() -> str:
    # Regex instead of tomllib so the script also runs on Python < 3.11.
    text = (REPO / "pyproject.toml").read_text()
    match = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    assert match, "version not found in pyproject.toml"
    # PEP 440 "0.5.0.dev0" → Debian "0.5.0~dev0" (~ sorts before the release)
    return match.group(1).replace(".dev", "~dev")


def make_tar(members: list[tuple[str, bytes, int]], mtime: int) -> bytes:
    """A gzipped ustar archive owned by root, with parent dirs included."""
    buf = io.BytesIO()
    seen_dirs: set[str] = set()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        def add_dirs(path: str) -> None:
            parts = path.lstrip("./").split("/")[:-1]
            built = "."
            for part in parts:
                built = f"{built}/{part}"
                if built in seen_dirs:
                    continue
                seen_dirs.add(built)
                info = tarfile.TarInfo(built + "/")
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                info.mtime = mtime
                info.uname = info.gname = "root"
                tar.addfile(info)

        for name, data, mode in members:
            add_dirs(name)
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = mtime
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def ar_member(name: str, data: bytes, mtime: int) -> bytes:
    header = (
        f"{name:<16}{mtime:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n"
    ).encode("ascii")
    body = data if len(data) % 2 == 0 else data + b"\n"
    return header + body


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    wheel = Path(sys.argv[1]).resolve()
    if not wheel.exists():
        print(f"wheel not found: {wheel}")
        return 2
    version = debian_version()
    mtime = int(time.time())

    data_members = [
        (f"./opt/viska/{wheel.name}", wheel.read_bytes(), 0o644),
        ("./usr/bin/viska", LAUNCHER.encode(), 0o755),
        ("./usr/bin/viska-gpu-setup", GPU_SETUP.format(wheel_name=wheel.name).encode(), 0o755),
        (
            "./usr/share/applications/se.idealvision.viska.desktop",
            (REPO / "packaging/se.idealvision.viska.desktop").read_bytes(),
            0o644,
        ),
        (
            "./usr/share/metainfo/se.idealvision.viska.metainfo.xml",
            (REPO / "packaging/se.idealvision.viska.metainfo.xml").read_bytes(),
            0o644,
        ),
        (
            "./usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.png",
            (REPO / "packaging/icons/se.idealvision.viska.png").read_bytes(),
            0o644,
        ),
        ("./usr/share/doc/viska/copyright", COPYRIGHT.encode(), 0o644),
    ]
    installed_size_kb = sum(len(d) for _, d, _ in data_members) // 1024 + 1
    control = CONTROL_TEMPLATE.format(
        version=version, installed_size_kb=installed_size_kb
    )
    control_members = [
        ("./control", control.encode(), 0o644),
        ("./postinst", POSTINST.format(wheel_name=wheel.name).encode(), 0o755),
        ("./postrm", POSTRM.encode(), 0o755),
    ]

    deb = b"!<arch>\n"
    deb += ar_member("debian-binary", b"2.0\n", mtime)
    deb += ar_member("control.tar.gz", make_tar(control_members, mtime), mtime)
    deb += ar_member("data.tar.gz", make_tar(data_members, mtime), mtime)

    out = REPO / "dist" / f"viska_{version}_all.deb"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(deb)
    print(f"built {out} ({len(deb) // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
