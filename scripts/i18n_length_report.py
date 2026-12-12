#!/usr/bin/env python3
"""List translations that are much longer than the English source.

Long translations (German especially) can overflow buttons, tabs and menus, so
the interface should be reviewed for the messages listed here. A translation is
reported when it is more than 40 % *and* more than 12 characters longer than
the English source (both thresholds can be changed).

Usage (from the repo root):
    python scripts/i18n_length_report.py                 # top 20 per language
    python scripts/i18n_length_report.py --lang de --top 50
    python scripts/i18n_length_report.py --ratio 0.5 --min-extra 20
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

I18N_DIR = Path(__file__).resolve().parents[1] / "src" / "viska" / "data" / "i18n"
SOURCE_LANGUAGE = "en"


@dataclass(frozen=True)
class LongMessage:
    context: str
    source: str
    translation: str

    @property
    def extra(self) -> int:
        return len(self.translation) - len(self.source)

    @property
    def ratio(self) -> float:
        return self.extra / max(len(self.source), 1)


def language_codes(i18n_dir: Path = I18N_DIR) -> list[str]:
    codes = sorted(p.stem.removeprefix("viska_") for p in i18n_dir.glob("viska_*.ts"))
    return [code for code in codes if code != SOURCE_LANGUAGE]


def long_messages(
    ts_path: Path, ratio: float = 0.4, min_extra: int = 12
) -> list[LongMessage]:
    """Messages whose translation is >ratio and >min_extra characters longer."""
    found: dict[tuple[str, str], LongMessage] = {}
    for context in ET.parse(ts_path).getroot().iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            source = message.findtext("source") or ""
            translation = message.find("translation")
            if translation is None or translation.get("type") in ("unfinished", "vanished"):
                continue
            text = translation.text or ""
            if not source or not text:
                continue
            item = LongMessage(name, source, text)
            if item.extra > min_extra and item.ratio > ratio:
                found.setdefault((name, source), item)
    return sorted(found.values(), key=lambda item: (-item.extra, item.source))


def shown(text: str, limit: int = 90) -> str:
    flat = text.replace("\n", "⏎")
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--lang", action="append", help="language code (repeatable); default: all")
    parser.add_argument("--top", type=int, default=20, help="rows per language (default 20)")
    parser.add_argument(
        "--ratio", type=float, default=0.4, help="min relative growth (0.4 = 40 %%)"
    )
    parser.add_argument("--min-extra", type=int, default=12, help="min extra characters")
    parser.add_argument("--dir", type=Path, default=I18N_DIR, help="directory with viska_*.ts")
    args = parser.parse_args(argv)

    codes = args.lang or language_codes(args.dir)
    for code in codes:
        ts_path = args.dir / f"viska_{code}.ts"
        if not ts_path.exists():
            print(f"{ts_path}: not found", file=sys.stderr)
            return 1
        items = long_messages(ts_path, args.ratio, args.min_extra)
        print(f"\n== {code}: {len(items)} long message(s); top {min(args.top, len(items))} ==")
        for item in items[: args.top]:
            print(
                f"+{item.extra:>4} chars ({item.ratio:>4.0%})  [{item.context}]\n"
                f"    en: {shown(item.source)}\n"
                f"    {code}: {shown(item.translation)}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
