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


class TestSearch:
    def make_store(self, tmp_path, texts):
        store = HistoryStore(tmp_path / "history.db")
        base = datetime.now(UTC)
        for offset, text in enumerate(texts):
            store.add(text, "m", retention_days=30, ts=base + timedelta(seconds=offset))
        return store

    def test_case_insensitive_substring(self, tmp_path) -> None:
        store = self.make_store(tmp_path, ["Hej Världen", "något annat", "HEJSAN"])
        assert [e.text for e in store.search("hej")] == ["HEJSAN", "Hej Världen"]
        store.close()

    def test_swedish_letters_fold_case(self, tmp_path) -> None:
        store = self.make_store(tmp_path, ["Åsa åt ÄPPLEN", "Örebro", "ingenting"])
        assert [e.text for e in store.search("åsa")] == ["Åsa åt ÄPPLEN"]
        assert [e.text for e in store.search("äpplen")] == ["Åsa åt ÄPPLEN"]
        assert [e.text for e in store.search("ÖREBRO")] == ["Örebro"]
        store.close()

    def test_percent_and_underscore_are_literal(self, tmp_path) -> None:
        store = self.make_store(
            tmp_path, ["rabatt 50% i dag", "rabatt 500 i dag", "file_name.txt", "filename.txt"]
        )
        assert [e.text for e in store.search("50%")] == ["rabatt 50% i dag"]
        assert [e.text for e in store.search("%")] == ["rabatt 50% i dag"]
        assert [e.text for e in store.search("e_n")] == ["file_name.txt"]
        assert [e.text for e in store.search("_")] == ["file_name.txt"]
        store.close()

    def test_backslash_is_literal(self, tmp_path) -> None:
        store = self.make_store(tmp_path, [r"C:\temp", "C:temp"])
        assert [e.text for e in store.search("\\")] == [r"C:\temp"]
        assert [e.text for e in store.search(r":\t")] == [r"C:\temp"]
        store.close()

    def test_empty_query_returns_recent(self, tmp_path) -> None:
        store = self.make_store(tmp_path, ["ett", "två", "tre"])
        assert store.search("") == store.recent()
        assert store.search("   ") == store.recent()
        assert [e.text for e in store.search("", limit=2)] == ["tre", "två"]
        store.close()

    def test_limit_applies_to_matches(self, tmp_path) -> None:
        store = self.make_store(tmp_path, [f"träff {i}" for i in range(5)])
        assert [e.text for e in store.search("träff", limit=2)] == ["träff 4", "träff 3"]
        store.close()

    def test_controller_search_text_filters_rows(self, qapp, tmp_path, qtbot) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.historyEnabled = True
        controller = HistoryController(
            settings, store=HistoryStore(tmp_path / "history.db")
        )
        controller.record("första mötet", "m")
        controller.record("andra raden", "m")
        with qtbot.waitSignal(controller.searchTextChanged):
            controller.searchText = "MÖTE"
        assert [r["text"] for r in controller._get_rows()] == ["första mötet"]
        # A new matching entry shows up without an explicit refresh.
        with qtbot.waitSignal(controller.rowsChanged):
            controller.record("nytt möte", "m")
        assert [r["text"] for r in controller._get_rows()] == ["nytt möte", "första mötet"]
        controller.record("orelaterat", "m")
        assert len(controller._get_rows()) == 2
        controller.searchText = ""
        assert len(controller._get_rows()) == 4
        controller.close()


class TestOriginalText:
    def test_raw_is_stored_only_when_it_differs(self, tmp_path) -> None:
        store = HistoryStore(tmp_path / "history.db")
        base = datetime.now(UTC)
        store.add("Hej världen.", "m", 30, ts=base, raw="hej världen")
        store.add("oförändrad", "m", 30, ts=base + timedelta(seconds=1), raw="oförändrad")
        store.add("utan raw", "m", 30, ts=base + timedelta(seconds=2))
        entries = {e.text: e.raw for e in store.recent()}
        assert entries == {"Hej världen.": "hej världen", "oförändrad": "", "utan raw": ""}
        store.close()

    def test_old_database_is_migrated_and_keeps_its_rows(self, tmp_path) -> None:
        import sqlite3

        path = tmp_path / "history.db"
        old = sqlite3.connect(str(path))
        old.executescript(
            "CREATE TABLE history (id INTEGER PRIMARY KEY, ts TEXT NOT NULL,"
            " source TEXT NOT NULL, text TEXT NOT NULL);"
            "INSERT INTO history (ts, source, text)"
            " VALUES ('2026-12-01T10:00:00+00:00', 'old', 'gammal rad');"
        )
        old.commit()
        old.close()
        store = HistoryStore(path)
        assert [(e.text, e.raw) for e in store.recent()] == [("gammal rad", "")]
        store.add("ny rad.", "m", 36500, raw="ny rad")
        assert store.recent()[0].raw == "ny rad"
        store.close()
        # Opening an already migrated database again must not fail.
        HistoryStore(path).close()

    def test_search_matches_the_original_text(self, tmp_path) -> None:
        store = HistoryStore(tmp_path / "history.db")
        store.add("Vi ses i Örebro.", "m", 30, raw="vi ses i öbro")
        store.add("något annat", "m", 30)
        assert [e.text for e in store.search("ÖBRO")] == ["Vi ses i Örebro."]
        assert [e.text for e in store.search("örebro")] == ["Vi ses i Örebro."]
        assert store.search("saknas") == []
        store.close()

    def test_retention_removes_the_original_with_its_entry(self, tmp_path) -> None:
        import sqlite3

        path = tmp_path / "history.db"
        store = HistoryStore(path)
        old = datetime.now(UTC) - timedelta(days=60)
        store.add("gammal.", "m", 30, ts=old, raw="gammal")
        store.add("ny.", "m", 30, raw="ny")
        store.close()
        rows = sqlite3.connect(str(path)).execute("SELECT raw_text FROM history").fetchall()
        assert rows == [("ny",)]

    def test_purge_removes_the_original(self, tmp_path) -> None:
        import sqlite3

        path = tmp_path / "history.db"
        store = HistoryStore(path)
        store.add("a.", "m", 30, raw="a")
        store.purge()
        store.close()
        assert sqlite3.connect(str(path)).execute("SELECT * FROM history").fetchall() == []

    def test_controller_rows_expose_raw(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.historyEnabled = True
        controller = HistoryController(settings, store=HistoryStore(tmp_path / "history.db"))
        controller.record("Rättad text.", "m", raw="rattad text")
        controller.record("Ingen ändring", "m")
        rows = controller._get_rows()
        assert [(r["text"], r["raw"]) for r in rows] == [
            ("Ingen ändring", ""), ("Rättad text.", "rattad text"),
        ]
        controller.searchText = "rattad"
        assert [r["text"] for r in controller._get_rows()] == ["Rättad text."]
        controller.close()
