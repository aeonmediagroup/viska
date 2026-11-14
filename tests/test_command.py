"""Rewrite-selection regression tests, including native clipboard safety."""

from types import SimpleNamespace

import pytest
from test_delivery import make_pipeline
from test_dictation import service as dictation_fixture  # noqa: F401

from viska.cli import _DBUS_METHODS, build_parser, picked_verb
from viska.core.hotkeys.base import BackendStatus, HotkeyBackend
from viska.core.hotkeys.manager import HotkeyManager
from viska.core.hotkeys.portal import COMMAND_ID, PortalHotkeyBackend
from viska.core.hotkeys.windows import WindowsHotkeyBackend
from viska.core.inject.router import DeliveryContext
from viska.core.proofread.base import command_prompt
from viska.core.settings import Settings, SettingsService
from viska.core.state import AppController, AppState
from viska.dbusapi import ViskaDBusService
from viska.tray import TrayIcon


def test_settings_round_trip_and_conflicts(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    settings = SettingsService(path)
    assert Settings().schema_version == 25
    assert settings.hotkeyCommand == ""
    settings.hotkeyCommand = " ctrl+alt+shift+r "
    assert SettingsService(path).hotkeyCommand == "ctrl+alt+shift+r"
    settings.hotkeyToggle = "alt+ctrl+shift+r"
    assert SettingsService(path).hotkeyToggle != "alt+ctrl+shift+r"
    settings.hotkeyTranslate = "alt+ctrl+shift+r"
    assert SettingsService(path).hotkeyTranslate == ""
    settings.hotkeyCommand = settings.hotkeyToggle
    assert SettingsService(path).hotkeyCommand == "ctrl+alt+shift+r"
    settings.hotkeyCommand = " "
    assert settings.hotkeyCommand == ""


def test_delivery_rewrites_selection_without_dictation_rules(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, "off")
    pipeline._settings.voiceSubmit = True
    pipeline._settings.spokenPunctuation = True
    pipeline._settings._settings.replacements = [{"from": "Name", "to": "Changed"}]
    pipeline._settings._settings.app_modes = [{"app": "Slack", "style": "off"}]
    delivered = []
    pipeline.finalText.connect(delivered.append)
    context = DeliveryContext(external=True, app_id="Slack", command_selection="Name send")
    pipeline.finalize("  shorten {this}  ", context, skip_local_proofread=True, translate=True)
    assert proofreader.calls == [("Name send", "intuitive", "ollama")]
    assert "shorten {this}" in proofreader.configs[0].custom_prompt
    assert proofreader.configs[0].level == "intuitive"
    proofreader.automaticReady.emit("Name send", "Name")
    assert delivered == ["Name"]
    assert command_prompt("{instruction}", "sv").count("{instruction}") == 1


@pytest.mark.parametrize(
    "failure", ["empty", "unavailable", "request", "response", "failed", "shutdown"]
)
def test_rewrite_never_delivers_when_model_fails(qapp, tmp_path, failure) -> None:
    pipeline, model = make_pipeline(qapp, tmp_path, "local", start=failure != "request")
    delivered = []
    statuses = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    if failure == "unavailable":
        original = model.automatic_config
        model.automatic_config = lambda override=None: __import__("dataclasses").replace(
            original(override), mode="off")
    pipeline.finalize(" " if failure == "empty" else "shorten", DeliveryContext(
        external=True, command_selection="Original"))
    if failure == "response":
        model.automaticReady.emit("Original", "")
    elif failure == "failed":
        model.automaticFailed.emit("Original", "offline", "retry")
        assert "offline" in statuses[-1]
    elif failure == "shutdown":
        pipeline.shutdown()
    assert not delivered
    assert statuses
    assert ("Rewrite needs a proofreading model" if failure == "unavailable" else
            "Rewrite failed; nothing was changed.") in statuses[-1]


def test_dictation_command_capture_and_host_flag(request, qtbot, monkeypatch) -> None:
    svc, controller, settings = request.getfixturevalue("dictation_fixture")
    settings.engine = "remote-host"
    settings.remoteProofreadWhere = "host"
    errors = []
    svc.errorOccurred.connect(lambda message, hint: errors.append((message, hint)))
    counter = [0]

    def fake_request() -> int:
        counter[0] += 1
        return counter[0]

    monkeypatch.setattr(svc.selection_grabber, "request", fake_request)
    svc.toggleCommand()
    svc.selection_grabber.finished.emit(1, "", "empty")
    assert controller.app_state is not AppState.LISTENING
    assert errors[0][0] == "No text was selected"
    svc.toggleCommand()
    svc.selection_grabber.finished.emit(2, "Original", "")
    assert controller.app_state is AppState.LISTENING
    assert svc.recordingCommands
    assert svc.command_for_recording() == "Original"
    assert not svc._recording_host_proofreads
    assert not svc._recording_host_owns_proofread
    assert svc._recording_host_prompt == ""
    svc.cancel()
    settings.engine = "local"
    svc.startListening()
    assert svc.command_for_recording() == ""
    assert not svc.recordingCommands
    svc.cancel()


def test_command_shortcut_stops_recording(request, qtbot, monkeypatch) -> None:
    svc, controller, _settings = request.getfixturevalue("dictation_fixture")
    monkeypatch.setattr(svc.selection_grabber, "request", lambda: 1)
    svc.toggleCommand()
    svc.selection_grabber.finished.emit(1, "Selected", "")
    assert controller.app_state is AppState.LISTENING
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000):
        svc.toggleCommand()
    assert controller.app_state is AppState.IDLE
    assert svc.command_for_recording() == "Selected"


def test_cli_dbus_and_manager(qapp, tmp_path) -> None:
    assert picked_verb(build_parser().parse_args(["--command"])) == "command"
    assert _DBUS_METHODS["command"] == "Command"
    seen = []
    dbus = ViskaDBusService(AppController(), actions=SimpleNamespace(
        toggleCommand=lambda: seen.append("dbus")))
    dbus.Command()
    backend = HotkeyBackend()
    manager = HotkeyManager(SettingsService(tmp_path / "config.json"), backends=[backend])
    manager.commandRequested.connect(lambda: seen.append("hotkey"))
    backend.commandRequested.emit()
    manager.set_muted(True)
    backend.commandRequested.emit()
    assert seen == ["dbus", "hotkey"]


def test_portal_command_optional(qapp, monkeypatch, qtbot) -> None:
    entries = []
    monkeypatch.setattr(PortalHotkeyBackend, "probe", lambda self: BackendStatus("ready"))
    monkeypatch.setattr(PortalHotkeyBackend, "_run",
                        lambda self, generation, stop, value: entries.extend(value))
    empty = PortalHotkeyBackend()
    assert empty.start()
    assert COMMAND_ID not in [entry[0] for entry in entries]
    empty.stop()
    configured = PortalHotkeyBackend(command_trigger="CTRL+ALT+r")
    assert configured.start()
    assert next(entry[1]["preferred_trigger"] for entry in entries
                if entry[0] == COMMAND_ID) == ("s", "CTRL+ALT+r")
    configured._session_handle = "session"
    configured._set_status(BackendStatus("ready"))
    with qtbot.waitSignal(configured.commandRequested):
        configured._deliver((configured._generation, "Activated", COMMAND_ID))
    configured.stop()


def test_windows_command_optional(qapp, monkeypatch) -> None:
    from test_windows_hotkeys import _FakeKernel32, _FakeUser32

    import viska.core.hotkeys.windows as windows

    user32 = _FakeUser32()
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows, "_user32", lambda: user32)
    monkeypatch.setattr(windows, "_kernel32", lambda: _FakeKernel32())
    backend = WindowsHotkeyBackend()
    assert backend.start()
    assert 0x564D not in user32.registered
    backend.stop()
    configured = WindowsHotkeyBackend(command_combo="ctrl+alt+r")
    assert configured.start()
    assert 0x564D in user32.registered
    configured.stop()


def test_macos_command_combo_emits(qapp) -> None:
    from viska.core.hotkeys.macos import _EVENT_KEY_DOWN, MacOSHotkeyBackend

    backend = MacOSHotkeyBackend(command_combo="cmd+alt+r")
    seen = []
    backend.commandRequested.connect(lambda: seen.append(True))
    backend._handle_key_event(_EVENT_KEY_DOWN, 15, 0x100000 | 0x80000, 1.0)
    assert seen == [True]


def test_tray_rewrite_action(qapp, tmp_path) -> None:
    seen = []
    actions = SimpleNamespace(toggle=lambda: None, toggleCommand=lambda: seen.append(True))
    tray = TrayIcon(AppController(), actions=actions, settings=SettingsService(
        tmp_path / "config.json"))
    assert tray._command_action.text() == "Rewrite selection"
    assert tray._command_action.isVisible()
    tray._command_action.trigger()
    assert seen == [True]
