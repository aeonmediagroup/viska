"""S5-3: history panel — opt-in store, retention, purge."""

from datetime import UTC, datetime, timedelta

from viska.core.history import HistoryController, HistoryStore
from viska.core.settings import SettingsService


class TestStore:
    def test_add_and_recent(self, tmp_path) -> None:
        store = HistoryStore(tmp_path / "history.db")
        store.add("hej världen", "KB-Whisper Tiny", retention_days=30)
        entries = store.recent()
        assert len(entries) == 1
        assert entries[0].text == "hej världen"
        assert entries[0].source == "KB-Whisper Tiny"
        store.close()

    def test_retention_prunes_old_entries(self, tmp_path) -> None:
        store = HistoryStore(tmp_path / "history.db")
        old = datetime.now(UTC) - timedelta(days=60)
        store.add("gammal text", "m", retention_days=30, ts=old)
        store.add("ny text", "m", retention_days=30)
        texts = [e.text for e in store.recent()]
        assert texts == ["ny text"]
        store.close()

    def test_purge(self, tmp_path) -> None:
        store = HistoryStore(tmp_path / "history.db")
        store.add("x", "m", retention_days=30)
        store.purge()
        assert store.recent() == []
        store.close()


class TestController:
    def make(self, qapp, tmp_path):
        settings = SettingsService(tmp_path / "config.json")
        store = HistoryStore(tmp_path / "history.db")
        return settings, HistoryController(settings, store=store)

    def test_disabled_by_default_records_nothing(self, qapp, tmp_path) -> None:
        settings, controller = self.make(qapp, tmp_path)
        controller.record("hemlig text", "m")
        controller.refresh()
        assert controller._get_rows() == []
        controller.close()

    def test_opt_in_records(self, qapp, tmp_path, qtbot) -> None:
        settings, controller = self.make(qapp, tmp_path)
        settings.historyEnabled = True
        controller.record("sparad text", "KB-Whisper")
        with qtbot.waitSignal(controller.rowsChanged):
            controller.refresh()
        rows = controller._get_rows()
        assert len(rows) == 1 and rows[0]["text"] == "sparad text"
        controller.close()

    def test_purge_via_controller(self, qapp, tmp_path) -> None:
        settings, controller = self.make(qapp, tmp_path)
        settings.historyEnabled = True
        controller.record("bort med mig", "m")
        controller.purge()
        assert controller._get_rows() == []
        controller.close()

    def test_retention_setting_clamps(self, qapp, tmp_path) -> None:
        settings, controller = self.make(qapp, tmp_path)
        settings.historyRetentionDays = 0
        assert settings.historyRetentionDays == 1  # clamped to at least one day
        settings.historyRetentionDays = 7
        assert settings.historyRetentionDays == 7
        controller.close()
