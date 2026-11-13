"""Machine-specific ydotool setup commands for the System-wide dialog."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from viska.core.inject.backends import YdotoolBackend

UNIT = Path("/usr/lib/systemd/user/ydotool.service")
UINPUT = Path("/dev/uinput")
OS_RELEASE = Path("/etc/os-release")
ENABLE = "systemctl --user enable --now ydotool.service"
# The Viska packages ship this rule. It gives the user at the local seat write
# access to /dev/uinput (create a virtual keyboard for pasting) through
# logind's uaccess ACL. Unlike the input group it never allows reading a
# keyboard, and it needs no new login.
UINPUT_RULE = (
    'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"'
)
PACKAGED_RULE = Path("/usr/lib/udev/rules.d/60-viska-uinput.rules")
TRIGGER = "sudo udevadm trigger --action=change --sysname-match=uinput"
UDEV = (
    f"echo '{UINPUT_RULE}' | sudo tee /etc/udev/rules.d/60-viska-uinput.rules"
    f" && sudo udevadm control --reload-rules && {TRIGGER}"
)


def _os_release(path: Path | None = None) -> dict[str, str]:
    try:
        lines = (path or OS_RELEASE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key in ("ID", "ID_LIKE", "VERSION_ID"):
            values[key] = value.strip().strip('"').strip("'").lower()
    return values


def setup_guide() -> dict[str, object]:
    """All strings here are shell commands, never user-facing copy."""
    found = shutil.which("ydotool") is not None
    daemon = shutil.which("ydotoold") is not None
    socket = YdotoolBackend().socket_path().exists()
    unit = UNIT.exists()
    writable = os.access(UINPUT, os.W_OK)
    can_enable = daemon and unit and not socket
    info = _os_release()
    identity = {info.get("ID", ""), *info.get("ID_LIKE", "").split()}
    commands: list[str] = []
    # Without write access to /dev/uinput, apply the packaged rule or add it.
    access = [] if writable else [TRIGGER] if PACKAGED_RULE.exists() else [UDEV]
    if found and not daemon:
        state = "too-old"
    elif found and socket and writable:
        state = "ready"
    elif can_enable:
        state = "enable-service"
        commands = [*access, ENABLE]
    elif found or info.get("ID") == "debian":
        state = "unsupported"
    elif "ubuntu" in identity:
        try:
            major, minor = (int(part) for part in info.get("VERSION_ID", "").split(".")[:2])
            supported = (major, minor) >= (26, 4)
        except ValueError:
            supported = False
        state = "install" if supported else "too-old"
        if state == "install":
            commands = ["sudo apt install ydotool", *access, ENABLE]
    elif "arch" in identity:
        state = "install"
        commands = ["sudo pacman -S ydotool", *access, ENABLE]
    elif "fedora" in identity:
        state = "install"
        commands = ["sudo dnf install ydotool", *access, ENABLE]
    else:
        state = "unsupported"
    return {"state": state, "commands": commands, "canEnableService": can_enable}
