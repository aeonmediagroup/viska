"""Kubuntu startup regressions: diagnostics, teardown, portal connections."""

from __future__ import annotations

import logging
from types import SimpleNamespace

from viska import app, cli
from viska.core import languages, startup
from viska.core.hotkeys.portal import PortalHotkeyBackend
from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense
from viska.core.settings import SettingsService
from viska.core.state import AppController


def test_cli_to_app_logs_one_banner(qapp, monkeypatch, caplog, tmp_path) -> None:
    monkeypatch.setattr(startup, "_logging_initialized", False)
    monkeypatch.setattr(startup, "_log_path", None)
    monkeypatch.setattr("viska.core.log.setup_logging", lambda: tmp_path / "startup.log")
    monkeypatch.setattr(app, "QApplication", lambda _args: qapp)
    monkeypatch.setattr(app, "_monitor_macos_displays", lambda _app: None)
    monkeypatch.setattr(app, "SingleInstance", lambda parent: SimpleNamespace(
        acquire=lambda: False, send=lambda _verb: None,
    ))
    with caplog.at_level(logging.INFO, logger="viska"):
        assert cli.main([]) == 0
    assert sum("Viska " in record.message and " starting " in record.message
               for record in caplog.records) == 1


def test_failed_tray_construction_runs_partial_teardown(qapp, monkeypatch, tmp_path) -> None:
    settings = SettingsService(tmp_path / "settings.json")
    settings.hotkeysEnabled = False
    settings.soundCues = False
    settings.hostEnabled = False
    monkeypatch.setattr(app, "QApplication", lambda _args: qapp)
    monkeypatch.setattr(app, "_monitor_macos_displays", lambda _app: None)
    monkeypatch.setattr(app, "QSystemTrayIcon", SimpleNamespace(isSystemTrayAvailable=lambda: True))
    monkeypatch.setattr(app, "SettingsService", lambda parent: settings)
    monkeypatch.setattr(app, "SingleInstance", lambda parent: SimpleNamespace(
        acquire=lambda: True, release=lambda: None,
    ))
    stopped = []
    original_teardown = app.ViskaShell._teardown_partial

    def teardown(shell):
        original_teardown(shell)
        stopped.append(shell._shutdown_started)

    monkeypatch.setattr(app.ViskaShell, "_teardown_partial", teardown)

    def failing_tray(*_args, **_kwargs):
        raise RuntimeError("tray unavailable")

    monkeypatch.setattr(app, "TrayIcon", failing_tray)
    errors = []
    monkeypatch.setattr(startup, "show_startup_error", errors.append)
    assert app.main(log_path=tmp_path / "startup.log") == 1
    assert stopped == [True]
    assert errors == [tmp_path / "startup.log"]


def test_empty_languages_and_catalog_problems_logged_once(qapp, monkeypatch, caplog, tmp_path):
    settings = SettingsService(tmp_path / "settings.json")
    monkeypatch.setattr(settings, "models_dir_value", lambda: str(tmp_path / "custom-models"))
    model = CatalogModel(
        id="test-model", name="Test", engine="whispercpp", format="ggml",
        languages=("fr",), tier="tiny", recommended=False,
        url="https://example.org/test.bin", sha256="a" * 64, size_bytes=1,
        license=ModelLicense("MIT", ""),
    )
    monkeypatch.setattr(languages, "load_catalog", lambda: Catalog(
        (model,), ("bad model a", "bad model b", "bad model c", "bad model d"),
    ))
    monkeypatch.setattr(languages, "installed_models", lambda _catalog, _directory: (model,))
    with caplog.at_level(logging.INFO, logger="viska.languages"):
        controller = languages.LanguageController(settings, AppController())
        controller.available_codes()
        controller.available_codes()
    warnings = [r.message for r in caplog.records if "model catalog problems" in r.message]
    diagnostics = [r.message for r in caplog.records if "no available languages" in r.message]
    assert len(warnings) == len(diagnostics) == 1
    assert "bad model d" not in warnings[0] + diagnostics[0]
    assert "catalog_problems=4" in diagnostics[0]
    assert "installed_catalog_models=1" in diagnostics[0]
    assert "fr" in diagnostics[0]
    assert str(tmp_path / "custom-models") in diagnostics[0]


def test_catalog_problem_does_not_log_rejected_entry(qapp, monkeypatch, caplog, tmp_path):
    settings = SettingsService(tmp_path / "settings.json")
    secret = "api_key=private-value"
    monkeypatch.setattr(languages, "load_catalog", lambda: Catalog(
        (), (f"models.user.json: entry is not an object: {secret}",),
    ))
    with caplog.at_level(logging.INFO, logger="viska.languages"):
        languages.LanguageController(settings, AppController())
    assert "models.user.json" in caplog.text
    assert secret not in caplog.text


def test_portal_stale_activation_ignored_after_stop(qapp) -> None:
    backend = PortalHotkeyBackend()
    backend._session_handle = "/org/freedesktop/portal/desktop/session/test"
    generation = backend._generation
    events = []
    backend.toggleRequested.connect(lambda: events.append("toggle"))
    backend.stop()
    backend._deliver((generation, "Activated", "toggle-dictation"))
    assert events == []


def test_portal_activation_and_ptt_release(qapp) -> None:
    backend = PortalHotkeyBackend()
    backend._session_handle = "/org/freedesktop/portal/desktop/session/test"
    events = []
    backend.pttPressed.connect(lambda: events.append("pressed"))
    backend.pttReleased.connect(lambda: events.append("released"))
    generation = backend._generation
    backend._deliver((generation, "Activated", "push-to-talk"))
    backend._deliver((generation, "Deactivated", "push-to-talk"))
    assert events == ["pressed", "released"]
