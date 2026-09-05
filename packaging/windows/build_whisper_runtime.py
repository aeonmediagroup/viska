"""Build the pinned pywhispercpp Windows runtime from a short local path."""

from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

PYWHISPERCPP_URL = (
    "https://files.pythonhosted.org/packages/1c/43/8778f0685a4d32d74efdfa78fc5f745ca9998d96f8121dbf7793db2da5d3/"
    "pywhispercpp-1.5.0.tar.gz"
)
PYWHISPERCPP_SHA256 = "5aa54c73ec96617d97aa519dbbf817e44255eddd9bd52ee1243be61028dbd018"
SHORT_BUILD_ROOT = Path(r"C:\v")
SOURCE_DIR_NAME = "pywhispercpp-1.5.0"
BASELINE_CMAKE_ARGS = (
    "-DGGML_NATIVE=OFF -DGGML_AVX=OFF -DGGML_AVX2=OFF "
    "-DGGML_FMA=OFF -DGGML_F16C=OFF"
)

_WINDOWS_ENV = {
    "ALLUSERSPROFILE",
    "APPDATA",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432",
    "COMSPEC",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "WINDIR",
}


def sha256(path: Path) -> str:
    """Return a file's SHA-256 without loading the archive into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download_pinned_sdist(destination: Path) -> None:
    """Download the exact source distribution and reject unexpected content."""
    urllib.request.urlretrieve(PYWHISPERCPP_URL, destination)  # noqa: S310 - pinned HTTPS asset
    actual = sha256(destination)
    if actual != PYWHISPERCPP_SHA256:
        raise RuntimeError(
            f"pywhispercpp checksum mismatch: expected {PYWHISPERCPP_SHA256}, got {actual}"
        )


def extract_sdist(archive: Path, destination: Path) -> Path:
    """Extract regular archive entries only, rejecting traversal and links."""
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with tarfile.open(archive, "r:gz") as contents:
        members = contents.getmembers()
        for member in members:
            relative = PurePosixPath(member.name)
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or not (member.isfile() or member.isdir())
            ):
                raise RuntimeError(f"Unsafe pywhispercpp archive member: {member.name}")
            target = (destination / Path(*relative.parts)).resolve()
            try:
                target.relative_to(root)
            except ValueError as exc:
                raise RuntimeError(f"Unsafe pywhispercpp archive member: {member.name}") from exc
        # Python 3.11 lacks tarfile's ``filter=`` API. Validation above allows
        # only regular files/directories rooted under our self-created folder.
        if sys.version_info >= (3, 12):
            contents.extractall(destination, members=members, filter="data")
        else:
            contents.extractall(destination, members=members)
    source = destination / SOURCE_DIR_NAME
    if not source.is_dir():
        raise RuntimeError(f"Pinned source archive lacks {SOURCE_DIR_NAME}")
    return source


def build_environment(environ: dict[str, str]) -> dict[str, str]:
    """Pass only essential Windows build context to untrusted setup.py code."""
    environment = {
        key.upper(): value
        for key, value in environ.items()
        if key.upper() in _WINDOWS_ENV
    }
    # Chocolatey's Python installation does not add Scripts to PATH. Use the
    # locked CMake/repairwheel entry points installed for this interpreter.
    environment["PATH"] = sysconfig.get_path("scripts") + os.pathsep + environment.get("PATH", "")
    python_executable = sys.executable.replace("\\", "/")
    python_argument = f"-DPython_EXECUTABLE={python_executable}"
    environment.update(
        CMAKE_ARGS=f"{BASELINE_CMAKE_ARGS} {shlex.quote(python_argument)}",
        CMAKE_BUILD_PARALLEL_LEVEL="2",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        PYTHONUTF8="1",
    )
    return environment


def create_short_build_dir(root: Path = SHORT_BUILD_ROOT) -> Path:
    """Create only a self-owned short path to keep MSBuild paths below MAX_PATH."""
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="pw-", dir=root))


def install_from_source(source: Path, environ: dict[str, str]) -> None:
    """Build/install locally with the current interpreter and visible CI output."""
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-build-isolation",
            "--no-cache-dir",
            "--no-deps",
            str(source),
        ],
        check=True,
        cwd=source,
        env=build_environment(environ),
    )


def verify_installed_runtime(environ: dict[str, str]) -> None:
    """Print the installed wheel's native inventory and prove its imports work."""
    probe = (
        "from importlib import import_module, metadata; "
        "files = metadata.distribution('pywhispercpp').files or (); "
        "native = sorted("
        "str(path) for path in files "
        "if str(path).lower().endswith(('.pyd', '.dll'))"
        "); "
        "print('pywhispercpp native inventory: ' + ', '.join(native)); "
        "import_module('pywhispercpp.model'); import_module('_pywhispercpp')"
    )
    subprocess.run([sys.executable, "-c", probe], check=True, env=build_environment(environ))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-source", action="store_true")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        raise SystemExit("The pywhispercpp Windows runtime must be built on Windows.")

    work = create_short_build_dir()
    try:
        archive = work / "pywhispercpp.tar.gz"
        download_pinned_sdist(archive)
        install_from_source(extract_sdist(archive, work), os.environ)
        verify_installed_runtime(os.environ)
    finally:
        if not args.keep_source:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
