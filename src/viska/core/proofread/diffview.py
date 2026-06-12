"""Word-level diff rendered as rich text for the accept/reject preview."""

from __future__ import annotations

import difflib
import html


def diff_html(original: str, corrected: str) -> str:
    """Deletions struck through in red, insertions bold in green."""
    a = original.split()
    b = corrected.split()
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    out: list[str] = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op in ("equal",):
            out.append(html.escape(" ".join(a[i1:i2])))
            continue
        if op in ("delete", "replace") and i2 > i1:
            out.append(
                f'<s style="color:#c62828">{html.escape(" ".join(a[i1:i2]))}</s>'
            )
        if op in ("insert", "replace") and j2 > j1:
            out.append(
                f'<b style="color:#2e7d32">{html.escape(" ".join(b[j1:j2]))}</b>'
            )
    return " ".join(out)
