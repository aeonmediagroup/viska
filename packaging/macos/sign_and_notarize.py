#!/usr/bin/env python3
"""Sign, notarise and package dist/macos/Viska.app as a Developer ID DMG.

Run after build_app.py. Signing needs a code-signing identity in the login
keychain; notarisation uses an App Store Connect API key, so no Apple ID is
signed in on the build machine.

  VISKA_SIGN_IDENTITY="Developer ID Application: Aeon Media Group AB (TEAMID)" \\
  VISKA_NOTARY_KEY=~/.viska-signing/AuthKey_XXXX.p8 \\
  VISKA_NOTARY_KEY_ID=XXXX VISKA_NOTARY_ISSUER=xxxxxxxx-... \\
  .venv/bin/python packaging/macos/sign_and_notarize.py --version 0.7.7

Without the notary variables the script signs and packages only (useful for
testing the hardened runtime with an Apple Development identity).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "dist" / "macos" / "Viska.app"
ENTITLEMENTS = Path(__file__).with_name("viska.entitlements")


def run(*args: str | Path) -> str:
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"failed: {' '.join(str(a) for a in args[:3])} …")
    return result.stdout + result.stderr


def is_mach_o(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as handle:
        magic = handle.read(4)
    return magic in {
        b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe",  # thin 64/32-bit, little endian
        b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",  # universal
    }


def sign(path: Path, identity: str, entitlements: bool = False) -> None:
    args: list[str | Path] = [
        "codesign", "--force", "--timestamp", "--options", "runtime", "--sign", identity,
    ]
    if identity == "-":
        args.remove("--timestamp")
    if entitlements:
        args += ["--entitlements", ENTITLEMENTS]
    run(*args, path)


def sign_app(identity: str) -> None:
    contents = APP / "Contents"
    # Inside-out: every loose Mach-O first, deepest paths first, then nested
    # frameworks, then the main executable and the bundle itself.
    binaries = sorted(
        (p for p in contents.rglob("*") if is_mach_o(p)),
        key=lambda p: len(p.parts),
        reverse=True,
    )
    main_executable = contents / "MacOS" / "Viska"
    for binary in binaries:
        if binary != main_executable:
            sign(binary, identity)
    frameworks = sorted(contents.rglob("*.framework"), key=lambda p: len(p.parts), reverse=True)
    for framework in frameworks:
        if framework.is_dir() and not framework.is_symlink():
            sign(framework, identity)
    sign(main_executable, identity, entitlements=True)
    sign(APP, identity, entitlements=True)
    run("codesign", "--verify", "--deep", "--strict", "--verbose=2", APP)


def notarise(path: Path) -> None:
    key = os.environ["VISKA_NOTARY_KEY"]
    output = run(
        "xcrun", "notarytool", "submit", path,
        "--key", os.path.expanduser(key),
        "--key-id", os.environ["VISKA_NOTARY_KEY_ID"],
        "--issuer", os.environ["VISKA_NOTARY_ISSUER"],
        "--wait",
    )
    print(output.strip().splitlines()[-1])
    if "status: Accepted" not in output:
        raise SystemExit("notarisation was not accepted; see notarytool log")


def build_dmg(version: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    dmg = out_dir / f"Viska_{version}_macos-arm64.dmg"
    with tempfile.TemporaryDirectory() as staging:
        stage = Path(staging)
        run("ditto", APP, stage / "Viska.app")
        (stage / "Applications").symlink_to("/Applications")
        dmg.unlink(missing_ok=True)
        run("hdiutil", "create", "-volname", "Viska", "-srcfolder", stage, "-format", "UDZO", dmg)
    return dmg


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "macos")
    args = parser.parse_args()
    identity = os.environ.get("VISKA_SIGN_IDENTITY", "")
    if not identity:
        raise SystemExit("Set VISKA_SIGN_IDENTITY to a code-signing identity (or '-' for ad hoc).")
    if not APP.exists():
        raise SystemExit(f"{APP} not found; run build_app.py first")
    notarising = all(os.environ.get(k) for k in (
        "VISKA_NOTARY_KEY", "VISKA_NOTARY_KEY_ID", "VISKA_NOTARY_ISSUER"))

    sign_app(identity)
    print(f"signed {APP}")
    if notarising:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Viska.zip"
            run("ditto", "-c", "-k", "--keepParent", APP, archive)
            notarise(archive)
        run("xcrun", "stapler", "staple", APP)
    dmg = build_dmg(args.version, args.out)
    run("codesign", "--force", "--timestamp", "--sign", identity, dmg)
    if notarising:
        notarise(dmg)
        run("xcrun", "stapler", "staple", dmg)
        print(run("spctl", "--assess", "--type", "open", "--context",
                  "context:primary-signature", "--verbose=2", dmg).strip())
    print(f"packaged {dmg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
