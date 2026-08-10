"""S0-1: app shell — controller state, single instance, QML window, tray."""

import sys
import uuid

import pytest
from PySide6.QtCore import QObject
from PySide6.QtGui import QGuiApplication
from test_dictation import FakeRecorder

from viska.app import ViskaShell
from viska.core.ipc import SingleInstance
from viska.core.settings import SettingsService
from viska.core.state import AppController, AppState
from viska.tray import TrayIcon, make_tray_icon


def make_shell(qapp, tmp_path) -> ViskaShell:
    settings = SettingsService(tmp_path / "config.json")
    settings.language = "en"  # hermetic: a Swedish host locale must not flip the UI
    return ViskaShell(qapp, settings=settings, with_tray=False)


class TestAppController:
    def test_initial_state_is_idle(self, qapp) -> None:
        controller = AppController()
        assert controller.app_state is AppState.IDLE
        assert controller.state == "idle"

    def test_toggle_flips_listening(self, qapp) -> None:
        controller = AppController()
        controller.toggle()
        assert controller.app_state is AppState.LISTENING
        assert controller.listening
        controller.toggle()
        assert controller.app_state is AppState.IDLE

    def test_state_change_emits_signal(self, qapp, qtbot) -> None:
        controller = AppController()
        with qtbot.waitSignal(controller.stateChanged) as blocker:
            controller.startListening()
        assert blocker.args == ["listening"]

    def test_redundant_transition_does_not_emit(self, qapp, qtbot) -> None:
        controller = AppController()
        with qtbot.assertNotEmitted(controller.stateChanged):
            controller.stopListening()


class TestSingleInstance:
    def test_second_instance_is_not_primary(self, qapp, qtbot) -> None:
        name = f"viska-test-{uuid.uuid4().hex}"
        first = SingleInstance(name)
        second = SingleInstance(name)
        try:
            assert first.acquire()
            assert first.is_primary
            assert not second.acquire()
            assert not second.is_primary
        finally:
            first.release()

    def test_verb_reaches_primary(self, qapp, qtbot) -> None:
        if sys.platform == "win32":
            pytest.skip("same-thread QLocalServer blocks Windows named-pipe acceptance")
        name = f"viska-test-{uuid.uuid4().hex}"
        first = SingleInstance(name)
        second = SingleInstance(name)
        try:
            assert first.acquire()
            with qtbot.waitSignal(first.verbReceived, timeout=2000) as blocker:
                assert second.send("focus")
            assert blocker.args == ["focus"]
        finally:
            first.release()

    def test_send_without_primary_fails(self, qapp) -> None:
        lone = SingleInstance(f"viska-test-{uuid.uuid4().hex}")
        assert not lone.send("focus")

    def test_release_frees_the_socket(self, qapp) -> None:
        name = f"viska-test-{uuid.uuid4().hex}"
        first = SingleInstance(name)
        assert first.acquire()
        first.release()
        second = SingleInstance(name)
        try:
            assert second.acquire()
        finally:
            second.release()


class TestShell:
    def test_qml_window_loads(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        assert window.title() == "Viska"

    def test_models_dialog_opens_with_list_model(self, qapp, tmp_path, qtbot) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        dialog = window.findChild(QObject, "modelsDialog")
        assert dialog is not None
        dialog.open()
        qtbot.waitUntil(lambda: bool(dialog.property("visible")))

    def test_focus_verb_shows_window(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        window.hide()
        shell.handleVerb("focus")
        assert window.isVisible()

    def test_dictation_verbs_drive_controller(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        # The shell routing test must not depend on a CI runner having a model
        # or physical microphone. A zero-length fake also makes stop return to
        # idle without starting an asynchronous transcription.
        shell.settings.engine = "groq"
        shell.dictation._recorder = FakeRecorder(utterance_seconds=0)
        shell.handleVerb("toggle")
        assert shell.controller.app_state is AppState.LISTENING
        shell.handleVerb("stop")
        assert shell.controller.app_state is AppState.IDLE
        shell.handleVerb("start")
        assert shell.controller.app_state is AppState.LISTENING
        shell.handleVerb("stop")

    def test_settings_verb_shows_window(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        window.hide()
        shell.handleVerb("settings")
        assert window.isVisible()

    def test_dbus_status_is_surfaced(self, qapp, tmp_path) -> None:
        if sys.platform == "win32":
            pytest.skip("D-Bus is not a Windows backend")
        shell = make_shell(qapp, tmp_path)
        assert shell.dbus_status.detail

    def test_effective_final_text_keeps_auto_copy_semantics(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "in_app"
        shell.settings.autoCopy = True
        shell.finalization.finalText.emit("effective final")
        assert QGuiApplication.clipboard().text() == "effective final"

    def test_clipboard_output_works_when_auto_copy_is_off(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "clipboard"
        shell.settings.autoCopy = False
        shell.finalization.finalText.emit("explicit clipboard output")
        assert QGuiApplication.clipboard().text() == "explicit clipboard output"

    def test_shutdown_destroys_qml_before_app_teardown(self, qapp, tmp_path) -> None:
        import shiboken6

        shell = make_shell(qapp, tmp_path)
        engine = shell.engine
        window = shell.window
        assert window is not None
        assert shiboken6.isValid(engine)
        assert shiboken6.isValid(window)

        shell.shutdown()
        shell.shutdown()  # idempotent: aboutToQuit + post-exec can both call it

        assert shell.window is None
        assert not shiboken6.isValid(window)
        assert not shiboken6.isValid(engine)


class TestTray:
    def test_menu_follows_state(self, qapp) -> None:
        controller = AppController()
        tray = TrayIcon(controller)
        # the language action is hidden without a settings service
        actions = [a.text() for a in tray.contextMenu().actions()
                   if not a.isSeparator() and a.isVisible()]
        assert actions == ["Idle", "Start dictation", "Show window", "Quit"]
        controller.startListening()
        actions = [a.text() for a in tray.contextMenu().actions()
                   if not a.isSeparator() and a.isVisible()]
        assert actions == ["Listening", "Stop dictation", "Show window", "Quit"]

    def test_icon_renders_per_state(self, qapp) -> None:
        for state in AppState:
            assert not make_tray_icon(state).isNull()
