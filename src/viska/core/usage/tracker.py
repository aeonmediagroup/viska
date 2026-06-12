"""SQLite usage events — opt-in, local only, no telemetry (decision D8)."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import platformdirs

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    audio_ms INTEGER NOT NULL DEFAULT 0,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_uusd INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_day ON events (provider, model, ts);
"""


@dataclass(frozen=True)
class UsageRow:
    day: str
    provider: str
    model: str
    events: int
    audio_ms: int
    tokens_in: int
    tokens_out: int
    cost_uusd: int | None  # sum of exact costs; None when no event had one


def default_db_path() -> Path:
    return Path(platformdirs.user_data_dir("viska")) / "usage.db"


class UsageTracker:
    """Thread-safe append + aggregate; callers honour the opt-in setting."""

    def __init__(self, db_path: Path | None = None) -> None:
        path = db_path or default_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def record(
        self,
        provider: str,
        model: str,
        audio_ms: int = 0,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_uusd: int | None = None,
        ts: datetime | None = None,
    ) -> None:
        stamp = (ts or datetime.now(UTC)).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (ts, provider, model, audio_ms, tokens_in,"
                " tokens_out, cost_uusd) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (stamp, provider, model, audio_ms, tokens_in, tokens_out, cost_uusd),
            )
            self._conn.commit()

    def daily_summary(self, limit_days: int = 90) -> list[UsageRow]:
        """Aggregates per provider/model/day, newest first."""
        query = """
            SELECT substr(ts, 1, 10) AS day, provider, model, COUNT(*),
                   SUM(audio_ms), SUM(tokens_in), SUM(tokens_out),
                   SUM(cost_uusd), COUNT(cost_uusd)
            FROM events
            GROUP BY day, provider, model
            ORDER BY day DESC, provider, model
            LIMIT ?
        """
        with self._lock:
            rows = self._conn.execute(query, (limit_days * 32,)).fetchall()
        return [
            UsageRow(
                day=r[0], provider=r[1], model=r[2], events=r[3],
                audio_ms=r[4] or 0, tokens_in=r[5] or 0, tokens_out=r[6] or 0,
                cost_uusd=r[7] if r[8] else None,
            )
            for r in rows
        ]

    def purge(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM events")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
