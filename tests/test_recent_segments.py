"""Session-only recent transcription segments."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication

from viska.core.recent_segments import RecentSegmentsController
from viska.core.settings import SettingsService


def test_recent_segments_default_to_enabled_with_five_slots(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    assert settings.recentSegmentsEnabled is True
    assert settings.recentSegmentsLimit == 5


def test_segments_are_newest_first_and_keep_duplicates(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    recent = RecentSegmentsController(settings)
    recent.record("first", "Small")
    recent.record("same", "Medium")
    recent.record("same", "Medium")

    assert [row["text"] for row in recent.rows] == ["same", "same", "first"]
    assert recent.rows[0]["source"] == "Medium"


def test_limit_shrinks_existing_segments_and_is_clamped(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    recent = RecentSegmentsController(settings)
    for index in range(6):
        recent.record(f"segment {index}", "model")
    assert len(recent.rows) == 5

    settings.recentSegmentsLimit = 2
    assert [row["text"] for row in recent.rows] == ["segment 5", "segment 4"]
    settings.recentSegmentsLimit = 99
    assert settings.recentSegmentsLimit == 50
    settings.recentSegmentsLimit = 0
    assert settings.recentSegmentsLimit == 1


def test_disabling_clears_and_never_records(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    recent = RecentSegmentsController(settings)
    recent.record("kept", "model")
    settings.recentSegmentsEnabled = False
    assert recent.rows == []
    recent.record("not kept", "model")
    assert recent.rows == []


def test_recent_segments_are_session_only(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    first = RecentSegmentsController(settings)
    first.record("session text", "model")
    assert first.rows

    second = RecentSegmentsController(SettingsService(tmp_path / "config.json"))
    assert second.rows == []


def test_copy_publishes_exact_segment_to_system_clipboard(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    recent = RecentSegmentsController(settings)
    # The editor's Copy action reuses this controller even when the optional
    # session list itself has been disabled.
    settings.recentSegmentsEnabled = False

    assert recent.copy("corrected final text") is True
    assert QGuiApplication.clipboard().text() == "corrected final text"
