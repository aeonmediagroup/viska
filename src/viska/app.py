"""Application entrypoint.

Pre-alpha scaffold: prints a banner and exits. The Qt application shell
(window, tray, settings, D-Bus service) lands in milestone M0 — see
docs/ROADMAP.md.
"""

from viska import __version__


def main() -> int:
    print(f"Viska {__version__} — pre-alpha scaffold. See docs/ROADMAP.md for what comes next.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
