"""Small system probes used for model recommendations."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_FALLBACK_GB = 8.0  # a sane middle-class assumption when probing fails


def system_ram_gb() -> float:
    try:
        if sys.platform == "linux":
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 / 1024
        elif sys.platform == "darwin":
            out = subprocess.run(
                ["sysctl", "-n", "hw.memsize"], capture_output=True, check=True, text=True
            )
            return int(out.stdout.strip()) / 1024**3
    except Exception:
        pass
    return _FALLBACK_GB
