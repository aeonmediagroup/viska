#!/usr/bin/env python3
"""Build the Linux amd64 Viska .deb, optionally bundling Vulkan wheels.

Release CI passes ``--vulkan-wheel`` with one pinned pywhispercpp build for
each supported CPython ABI. The post-install script never compiles native
code: it installs only the wheel matching its virtualenv after the regular
Python dependencies. The optional argument preserves source-package tests
while release packages must supply the wheels.
"""

from __future__ import annotations

import io
import re
import sys
import tarfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
EXTRAS = "stt,vad"  # required; [linux] remains best-effort in postinst
DEPS_MARKER = "stt-vad-linux-host-v11-sherpa-tls"
VULKAN_WHEEL_RE = re.compile(
    r"^pywhispercpp-[0-9][A-Za-z0-9_.+]*-"
    r"(?P<python>cp\d+)-(?P<abi>cp\d+)-(?P<platform>linux_x86_64)\.whl$"
)

CONTROL_TEMPLATE = """\
Package: viska
Version: {version}
Architecture: amd64
Maintainer: Ideal Vision <info@aeonmedia.se>
Installed-Size: {installed_size_kb}
Depends: python3 (>= 3.11), python3-venv, python3-dev, gcc, libc6-dev, libportaudio2,
 libvulkan1, libgomp1, libegl1, libgl1, libopengl0, libxkbcommon0, libxkbcommon-x11-0,
 libdbus-1-3, libfontconfig1, libglib2.0-0, libxcb-cursor0
Recommends: xdg-desktop-portal, ydotool, ibus, wl-clipboard, pipewire,
 pipewire-bin | pulseaudio-utils | alsa-utils, ffmpeg, mesa-vulkan-drivers, vulkan-tools
Section: sound
Priority: optional
Homepage: https://github.com/aeonmediagroup/viska
Description: System-wide speech-to-text dictation
 Dictate into any focused window with local Whisper models. Swedish-first
 (KBLab kb-whisper), cloud strictly opt-in, no telemetry.
 .
 This package installs Python dependencies from PyPI into /opt/viska/venv
 during first configuration and includes Viska's Vulkan-enabled whisper.cpp
 wheel matching the installed CPython ABI for AMD Radeon and compatible
 integrated Ryzen graphics. Upgrades reuse the existing virtualenv when the
 dependency set has not changed.
"""

POSTINST = """\
#!/bin/sh
set -e
case "$1" in
  configure)
    marker=/opt/viska/venv/.viska-deps
    venv_python=/opt/viska/venv/bin/python
    vulkan_wheels="
{vulkan_wheel_paths}
"

    select_matching_vulkan_wheel() {{
      python_tag="$($venv_python - <<'PY'
import sys

print("cp%d%d" % (sys.version_info.major, sys.version_info.minor))
PY
      )"
      VULKAN_WHEEL=
      for wheel in $vulkan_wheels; do
        case "$(basename "$wheel")" in
          *-"$python_tag"-"$python_tag"-linux_x86_64.whl)
            VULKAN_WHEEL=$wheel
            break
            ;;
        esac
      done
      if [ -z "$VULKAN_WHEEL" ]; then
        echo "Viska: no bundled Vulkan whisper.cpp wheel matches $python_tag" >&2
        echo "Viska: keeping the standard CPU runtime" >&2
      fi
    }}

    install_selected_vulkan_wheel() {{
      if [ -n "$VULKAN_WHEEL" ]; then
        echo "Viska: installing bundled Vulkan whisper.cpp runtime for $python_tag"
        "$venv_python" -m pip install --no-deps --force-reinstall "$VULKAN_WHEEL"
      fi
    }}

    if [ -x /opt/viska/venv/bin/python ] && [ -f "$marker" ] \\
      && [ "$(cat "$marker")" = "{deps_marker}" ]; then
      echo "Viska: reusing existing Python environment"
      echo "Viska: installing updated app wheel only"
      "$venv_python" -m pip install --no-deps --upgrade "/opt/viska/{wheel_name}"
      select_matching_vulkan_wheel
      install_selected_vulkan_wheel
      # An earlier install without a C compiler skipped evdev; retry it now.
      if ! "$venv_python" -c "import evdev" >/dev/null 2>&1; then
        "$venv_python" -m pip install "/opt/viska/{wheel_name}[linux]" \\
          || echo "Viska: optional [linux] hotkey extra failed — the app works without it"
      fi
    else
      echo "Viska: creating /opt/viska/venv and installing Python dependencies"
      echo "Viska: PySide6-Essentials and speech runtimes from PyPI"
      echo "Viska: about 160 MB less than before; this takes a while"
      python3 -m venv /opt/viska/venv
      "$venv_python" -m pip install --upgrade pip
      select_matching_vulkan_wheel
      if [ -n "$VULKAN_WHEEL" ]; then
        "$venv_python" -m pip install --only-binary=pywhispercpp \
          "$VULKAN_WHEEL" "/opt/viska/{wheel_name}[{extras}]"
      else
        echo "Viska: requesting the standard binary CPU whisper.cpp runtime" >&2
        "$venv_python" -m pip install --only-binary=pywhispercpp \
          "/opt/viska/{wheel_name}[{extras}]"
      fi
      # evdev/pynput power the opt-in double-tap hotkey; they compile C and
      # must never block the install (first VM run: missing Python.h).
      "$venv_python" -m pip install "/opt/viska/{wheel_name}[linux]" \\
        || echo "Viska: optional [linux] hotkey extra failed — the app works without it"
      # Host mode (pure-Python starlette/uvicorn); optional, off by default.
      "$venv_python" -m pip install "/opt/viska/{wheel_name}[host]" \\
        || echo "Viska: optional [host] extra failed — host mode stays unavailable"
      install_selected_vulkan_wheel
      echo "{deps_marker}" > "$marker"
    fi
    if ! /opt/viska/venv/bin/python - <<'PY'
from viska.core.i18n import compile_translations

raise SystemExit(0 if compile_translations() else 1)
PY
    then
      echo "Viska: translation compilation failed — falling back to source language"
    fi
    # Apply the packaged /dev/uinput rule to the running session, so ydotool
    # can paste without a new login. Never fatal (containers have no udev).
    if command -v udevadm >/dev/null 2>&1; then
      udevadm control --reload-rules 2>/dev/null || true
      udevadm trigger --action=change --sysname-match=uinput 2>/dev/null || true
    fi
    # The icon was replaced in place (hicolor/256x256), so the top-level
    # directory mtime is unchanged and gtk-update-icon-cache would keep a stale
    # cache without -f. Never fatal (containers have no GTK tools).
    command -v update-desktop-database >/dev/null 2>&1 && \\
      update-desktop-database -q /usr/share/applications || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && \\
      gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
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
    command -v update-desktop-database >/dev/null 2>&1 && \\
      update-desktop-database -q /usr/share/applications || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && \\
      gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
    if command -v udevadm >/dev/null 2>&1; then
      udevadm control --reload-rules 2>/dev/null || true
    fi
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
# This helper reports every detected Viska accelerator. `install` deliberately
# adds only the optional CUDA Python extra; graphics drivers stay untouched.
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
    exec "$venv_python" -m viska.core.acceleration_runtime --json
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
    exec "$venv_python" -m viska.core.acceleration_runtime --json --require-cuda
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


def make_tar(
    members: list[tuple[str, bytes, int]], mtime: int, *, compression: str = "gz"
) -> bytes:
    """A compressed archive owned by root, with parent dirs included."""
    buf = io.BytesIO()
    seen_dirs: set[str] = set()
    # A 32 MiB XZ dictionary shares repeated native libraries within and across
    # the ABI wheels; gzip's short window cannot deduplicate these large files.
    options = {"preset": 8} if compression == "xz" else {}
    with tarfile.open(
        fileobj=buf, mode=f"w:{compression}", format=tarfile.GNU_FORMAT, **options
    ) as tar:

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
    header = (f"{name:<16}{mtime:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n").encode("ascii")
    body = data if len(data) % 2 == 0 else data + b"\n"
    return header + body


def validate_vulkan_wheel(wheel: Path) -> None:
    """Reject wheels that cannot be selected safely by the amd64 postinst."""
    match = VULKAN_WHEEL_RE.fullmatch(wheel.name)
    if match is None or match["python"] != match["abi"]:
        raise ValueError(
            "Vulkan wheel must use an exact CPython linux_x86_64 tag, "
            f"got {wheel.name}"
        )
    try:
        with zipfile.ZipFile(wheel) as archive:
            libraries = set(archive.namelist())
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Vulkan wheel is not a valid wheel archive: {wheel}") from exc
    library_names = [Path(name).name for name in libraries]

    def has_library(prefix: str) -> bool:
        return any(
            re.fullmatch(re.escape(prefix) + r"\.so(?:\.\d+)*", name) is not None
            for name in library_names
        )

    required = ("libggml", "libggml-base", "libggml-cpu", "libggml-vulkan", "libwhisper")
    missing = [prefix for prefix in required if not has_library(prefix)]
    if missing:
        raise ValueError(
            f"Vulkan wheel is missing required runtime libraries ({', '.join(missing)}): {wheel}"
        )
    if not any(name.startswith("_pywhispercpp") and name.endswith(".so") for name in library_names):
        raise ValueError(f"Vulkan wheel is missing the pywhispercpp native extension: {wheel}")


def vulkan_wheel_paths(wheels: list[Path]) -> str:
    """Return validated package-local wheel paths for the POSIX postinst list."""
    seen_tags: set[str] = set()
    for wheel in wheels:
        validate_vulkan_wheel(wheel)
        match = VULKAN_WHEEL_RE.fullmatch(wheel.name)
        assert match is not None
        python_tag = match["python"]
        if python_tag in seen_tags:
            raise ValueError(f"Duplicate Vulkan wheel for {python_tag}: {wheel}")
        seen_tags.add(python_tag)
    return "\n".join(f"/opt/viska/{wheel.name}" for wheel in wheels)


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    wheel = Path(args.pop(0)).resolve()
    vulkan_wheels: list[Path] = []
    if args:
        if len(args) < 2 or args[0] != "--vulkan-wheel":
            print(
                "usage: build_deb.py dist/viska-*.whl "
                "[--vulkan-wheel dist/pywhispercpp-*.whl [...]]"
            )
            return 2
        vulkan_wheels = [Path(arg).resolve() for arg in args[1:]]
    if not wheel.exists():
        print(f"wheel not found: {wheel}")
        return 2
    for vulkan_wheel in vulkan_wheels:
        if not vulkan_wheel.exists():
            print(f"Vulkan wheel not found: {vulkan_wheel}")
            return 2
    try:
        packaged_vulkan_paths = vulkan_wheel_paths(vulkan_wheels)
    except ValueError as exc:
        print(exc)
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
        # Keep the app-id icon for existing pins and use a new launcher key
        # for desktop sessions caching the old green artwork.
        (
            "./usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.png",
            (REPO / "packaging/icons/se.idealvision.viska.png").read_bytes(),
            0o644,
        ),
        (
            "./usr/share/icons/hicolor/256x256/apps/se.idealvision.viska.anslag.png",
            (REPO / "packaging/icons/se.idealvision.viska.png").read_bytes(),
            0o644,
        ),
        ("./usr/share/doc/viska/copyright", COPYRIGHT.encode(), 0o644),
        (
            "./usr/lib/udev/rules.d/60-viska-uinput.rules",
            (REPO / "packaging/linux/60-viska-uinput.rules").read_bytes(),
            0o644,
        ),
    ]
    for vulkan_wheel in vulkan_wheels:
        data_members.append((f"./opt/viska/{vulkan_wheel.name}", vulkan_wheel.read_bytes(), 0o644))
    installed_size_kb = sum(len(d) for _, d, _ in data_members) // 1024 + 1
    control = CONTROL_TEMPLATE.format(version=version, installed_size_kb=installed_size_kb)
    control_members = [
        ("./control", control.encode(), 0o644),
        (
            "./postinst",
            POSTINST.format(
                deps_marker=DEPS_MARKER,
                extras=EXTRAS,
                wheel_name=wheel.name,
                vulkan_wheel_paths=packaged_vulkan_paths,
            ).encode(),
            0o755,
        ),
        ("./postrm", POSTRM.encode(), 0o755),
    ]

    deb = b"!<arch>\n"
    deb += ar_member("debian-binary", b"2.0\n", mtime)
    deb += ar_member("control.tar.gz", make_tar(control_members, mtime), mtime)
    deb += ar_member("data.tar.xz", make_tar(data_members, mtime, compression="xz"), mtime)

    out = REPO / "dist" / f"viska_{version}_amd64.deb"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(deb)
    print(f"built {out} ({len(deb) // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
