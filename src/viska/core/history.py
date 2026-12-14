"""Dictation history (S5-3): opt-in, local SQLite, retention + purge.

Privacy rule: nothing is persisted unless the user enables history.
The store is only written when the setting is on; retention pruning
runs on every insert; purge deletes everything immediately.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import platformdirs
from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.settings import SettingsService

_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    text TEXT NOT NULL,
    raw_text TEXT
);
CREATE INDEX IF NOT EXISTS idx_history_ts ON history (ts);
"""

_LIKE_ESCAPE = "\\"


def _casefold(value: object) -> str:
    # SQLite's own LIKE folds ASCII only; "Åsa" must also match "åsa".
    return str(value).casefold() if value is not None else ""


def like_pattern(query: str) -> str:
    """Substring LIKE pattern for *query* with ``\\``, ``%`` and ``_`` escaped."""
    escaped = (
        query.casefold()
        .replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    ts: str
    source: str
    text: str
    # The text as it was before proofreading; "" when proofreading changed nothing
    # or never ran (and for entries written before this was recorded).
    raw: str = ""


_COLUMNS = "id, ts, source, text, COALESCE(raw_text, '')"


def default_history_path() -> Path:
    return Path(platformdirs.user_data_dir("viska")) / "history.db"


class HistoryStore:
    def __init__(self, db_path: Path | None = None) -> None:
        path = db_path or default_history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.create_function("viska_casefold", 1, _casefold, deterministic=True)
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Bring a database created by an older version up to the current schema."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(history)")}
        if "raw_text" not in columns:
            self._conn.execute("ALTER TABLE history ADD COLUMN raw_text TEXT")

    def add(self, text: str, source: str, retention_days: int,
            ts: datetime | None = None, raw: str = "") -> None:
        """Store *text*; *raw* (the text before proofreading) only if it differs."""
        stamp = (ts or datetime.now(UTC)).isoformat(timespec="seconds")
        cutoff = (
            (ts or datetime.now(UTC)) - timedelta(days=max(1, retention_days))
        ).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT INTO history (ts, source, text, raw_text) VALUES (?, ?, ?, ?)",
                (stamp, source, text, raw if raw and raw != text else None),
            )
            self._conn.execute("DELETE FROM history WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def recent(self, limit: int = 200) -> list[HistoryEntry]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_COLUMNS} FROM history ORDER BY ts DESC, id DESC"
                " LIMIT ?",
                (limit,),
            ).fetchall()
        return [HistoryEntry(*row) for row in rows]

    def search(self, query: str, limit: int = 200) -> list[HistoryEntry]:
        """Case-insensitive substring search in the text or the original, newest first."""
        if not query.strip():
            return self.recent(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_COLUMNS} FROM history"
                " WHERE viska_casefold(text) LIKE ?1 ESCAPE ?2"
                " OR viska_casefold(raw_text) LIKE ?1 ESCAPE ?2"
                " ORDER BY ts DESC, id DESC LIMIT ?3",
                (like_pattern(query), _LIKE_ESCAPE, limit),
            ).fetchall()
        return [HistoryEntry(*row) for row in rows]

    def purge(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM history")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class HistoryController(QObject):
    rowsChanged = Signal()
    searchTextChanged = Signal()
    # Emitted after a write; AutoConnection makes the refresh run on the
    # controller's (GUI) thread even if a transcript arrives from a worker.
    _entryAdded = Signal()

    def __init__(
        self,
        settings: SettingsService,
        store: HistoryStore | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._store = store or HistoryStore()
        self._rows: list[dict[str, Any]] = []
        self._search_text = ""
        self._entryAdded.connect(self.refresh)

    def record(self, text: str, source: str, raw: str = "") -> None:
        """Called on every final transcript; writes only when opted in.

        *raw* is the text before proofreading; it is kept only if it differs."""
        if not text or not self._settings.history_enabled_value():
            return
        self._store.add(
            text, source, self._settings.history_retention_days_value(), raw=raw
        )
        self._entryAdded.emit()

    @Slot()
    def refresh(self) -> None:
        self._rows = [
            {
                "ts": e.ts.replace("T", " ")[:16],
                "source": e.source,
                "text": e.text,
                "raw": e.raw,
            }
            for e in self._store.search(self._search_text)
        ]
        self.rowsChanged.emit()

    @Slot()
    def purge(self) -> None:
        self._store.purge()
        self.refresh()

    def close(self) -> None:
        self._store.close()

    def _get_rows(self) -> list[dict[str, Any]]:
        return self._rows

    def _get_search_text(self) -> str:
        return self._search_text

    def _set_search_text(self, value: str) -> None:
        value = value or ""
        if value == self._search_text:
            return
        self._search_text = value
        self.searchTextChanged.emit()
        self.refresh()

    searchText = Property(str, _get_search_text, _set_search_text, notify=searchTextChanged)

    rows = Property("QVariantList", _get_rows, notify=rowsChanged)  # type: ignore[arg-type]
