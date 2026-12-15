# Release checklist

Run top to bottom for every release; nothing ships with an unchecked box.

## Gate

- [ ] `ruff check . && mypy src && pytest` green on Python 3.11 and 3.13
- [ ] CI green on GitHub Actions (both matrix legs)
- [ ] Every `viska_<code>.ts` (sv, de, es, fr, pt_BR) has zero unfinished entries
      (enforced by pytest; after any string change use the full extraction command in
      `docs/TESTING.md`, including top-level `src/viska/*.py`, then check for
      unfinished entries)

## Clean Kubuntu machine or VM (docs/TESTING.md — full E2E)

- [ ] M0 checklist: D-Bus verbs, single instance, tray, sv UI, KDE theme pick-up
- [ ] M1 checklist: model download (progress/cancel/resume/checksum), dictation sv+en
- [ ] M2 checklist: portal + evdev hotkeys, injection ladder targets (Kate, Firefox,
      Konsole, LibreOffice), åäö intact, ydotoold stop → fallback, Wayland **and** X11
- [ ] M3 checklist: Groq key via KWallet, "moln" badge, µUSD row, currency rate date
- [ ] M4 checklist: Ollama Standard fixes sv+en errors, diff accept/reject
- [ ] Flatpak builds and runs (`flatpak-builder`), ydotool socket override documented
- [ ] deb installs cleanly on stock Kubuntu
- [ ] deb install smoke-tested on Debian or Ubuntu GNOME before claiming broader
      Debian-family support

## Versioning & docs

- [ ] `pyproject.toml` version bumped; `viska.__version__` matches
- [ ] CHANGELOG: `[Unreleased]` → `[x.y.z] - YYYY-MM-DD`
- [ ] metainfo.xml `<release>` entry added
- [ ] README screenshots current (Plasma 6, dark + light)
- [ ] `src/viska/data/pricing.json` re-verified against the providers' pricing pages if prices changed

## Publish

- [ ] `git tag -s vX.Y.Z && git push --tags`
- [ ] GitHub release with CHANGELOG section + flatpak/deb artifacts
- [ ] Flathub PR (once accepted there)
