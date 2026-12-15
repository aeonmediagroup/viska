"""Install a nonfunctional video-capture DLL on an ephemeral CI runner only.

The hosted Windows Server image lacks AVICAP32.dll. PyAV's Windows wheel has a
load-time dependency on it although our smoke test only decodes an audio file.
The installer must never include this CI-only DLL.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("ci_avicap_stub")
BUILD = ROOT / "build" / "windows" / "ci_avicap_stub"


def main() -> None:
    if sys.platform != "win32" or not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("The AVICAP32 stub may only be installed on a Windows CI runner.")
    system = Path(os.environ["WINDIR"]) / "System32" / "AVICAP32.dll"
    if system.exists():
        print("Windows already provides AVICAP32.dll; no CI substitute needed.")
        return

    from cmake import CMAKE_BIN_DIR

    cmake = Path(CMAKE_BIN_DIR) / "cmake.exe"
    subprocess.run(
        [
            str(cmake),
            "-S",
            str(SOURCE),
            "-B",
            str(BUILD),
            "-G",
            "Visual Studio 17 2022",
            "-A",
            "x64",
        ],
        check=True,
    )
    subprocess.run([str(cmake), "--build", str(BUILD), "--config", "Release"], check=True)
    stub = BUILD / "Release" / "AVICAP32.dll"
    if not stub.is_file():
        raise SystemExit("CI-only AVICAP32 stub did not build.")
    shutil.copy2(stub, system)
    print("Installed CI-only AVICAP32.dll substitute on the ephemeral runner.")


if __name__ == "__main__":
    main()
