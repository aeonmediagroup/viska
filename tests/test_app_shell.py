"""S0-1: app shell — controller state, single instance, QML window, tray."""

import json
import sys
import uuid

import pytest
from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from test_dictation import FakeRecorder

from viska.app import MAIN_QML, ViskaShell
from viska.core.inject.router import DeliveryContext
from viska.core.ipc import SingleInstance
from viska.core.settings import SettingsService
from viska.core.state import AppController, AppState
from viska.tray import TrayIcon, make_tray_icon

_shells: list[ViskaShell] = []


@pytest.fixture(autouse=True)
def clean_up_shells():
    yield
    for shell in _shells:
        shell.shutdown()
    _shells.clear()


def make_shell(qapp, tmp_path) -> ViskaShell:
    settings = SettingsService(tmp_path / "config.json")
    settings.language = "en"  # hermetic: a Swedish host locale must not flip the UI
    settings.hotkeysEnabled = False  # unit tests must not capture the host keyboard
    settings.soundCues = False
    shell = ViskaShell(qapp, settings=settings, with_tray=False)
    _shells.append(shell)
    return shell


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
    def test_recent_segment_actions_stay_clear_of_scrollbar(
        self, qapp, tmp_path, qtbot
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        shell.recentSegments.record("Test transcript", "Long model name " * 20)
        dialog = window.findChild(QObject, "recentSegmentsDialog")
        assert dialog is not None
        dialog.open()
        qtbot.waitUntil(lambda: bool(dialog.property("visible")))
        view = window.findChild(QQuickItem, "recentSegmentsList")
        scrollbar = window.findChild(QQuickItem, "recentSegmentsScrollBar")
        assert view is not None and scrollbar is not None
        qtbot.waitUntil(lambda: view.height() > 0)

        def find_action(item):
            # ListView delegates have a visual parent, not necessarily a QObject parent.
            if item.objectName() == "insertRecentSegmentButton":
                return item
            for child in item.childItems():
                found = find_action(child)
                if found is not None:
                    return found
            return None

        qtbot.waitUntil(lambda: find_action(view) is not None)
        button = find_action(view)
        assert button is not None
        qtbot.waitUntil(lambda: button.width() > 0)
        right = button.mapToItem(view, QPointF(button.width(), 0)).x()
        assert right <= scrollbar.x() - 4
        assert button.width() >= button.implicitWidth()

    def test_shutdown_stops_workers_and_mic_before_qml_and_stores(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        calls = []

        def track(obj, method, label):
            original = getattr(obj, method)

            def tracked():
                calls.append(label)
                original()

            monkeypatch.setattr(obj, method, tracked)

        for obj, method, label in (
            (shell.finalization, "shutdown", "finalization"),
            (shell.proofread, "shutdown", "proofread"),
            (shell.dictation, "shutdown", "dictation"),
            (shell.micTester, "stop", "mic"),
            (shell.downloads, "shutdown", "downloads"),
            (shell, "_destroy_qml", "qml"),
            (shell.history, "close", "history"),
            (shell.usage_tracker, "close", "usage"),
        ):
            track(obj, method, label)
        shell.shutdown()
        shell.shutdown()
        assert calls == ["finalization", "proofread", "dictation", "mic", "downloads",
                         "qml", "history", "usage"]

    def test_recording_folder_selection_does_not_override_dialog_accepted(
        self, qapp, tmp_path, qtlog
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        dialog = window.findChild(QObject, "recordingFileDialog")
        assert dialog is not None
        target = (tmp_path / "saved audio").as_uri()
        dialog.setProperty("mode", "folder")
        dialog.setProperty("selectedUrl", target)
        dialog.acceptCurrent()
        assert shell.settings.recordingSaveDir == target
        assert not any("Duplicate signal name" in message.message for message in qtlog.records)

    def test_qml_window_loads(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        assert window.title() == "Viska"

    def test_language_switch_restores_saved_language_and_tracks_changes(self, qapp, tmp_path):
        settings = SettingsService(tmp_path / "config.json")
        settings.activeLanguage = "en"
        settings.hotkeysEnabled = False
        shell = ViskaShell(qapp, settings=settings, with_tray=False, data_dir=tmp_path)
        _shells.append(shell)
        window = shell.window
        picker = window.findChild(QObject, "dictationLanguage")
        qapp.processEvents()
        assert picker.property("currentValue") == "en"
        settings.activeLanguage = "sv"
        qapp.processEvents()
        assert picker.property("currentValue") == "sv"

    def test_language_switch_cycles_from_globe_text_and_arrows(self, qapp, tmp_path, monkeypatch):
        shell = make_shell(qapp, tmp_path)
        shell.settings.onboardingDone = True
        shell.settings.welcomeSeen = True
        shell.settings.activeLanguage = "sv"
        choices = ["sv", "en", "de"]
        monkeypatch.setattr(shell.languages, "available_codes", lambda: choices)
        shell.languages.refresh()
        window = shell.window
        button = window.findChild(QQuickItem, "dictationLanguage")
        qapp.processEvents()
        assert button.property("text") == "Svenska"
        for fraction, code in [(0.12, "en"), (0.5, "de"), (0.88, "sv")]:
            point = button.mapToScene(QPointF(button.width() * fraction, button.height() / 2))
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point.toPoint())
            qapp.processEvents()
            assert shell.settings.activeLanguage == button.property("currentValue") == code
        choices[:] = ["sv"]
        shell.languages.refresh()
        assert not button.isEnabled()
        shell.settings.activeLanguage = "en"
        assert button.isEnabled()
        button.click()
        assert shell.settings.activeLanguage == "sv"

    def test_taskbar_icon_restores_the_app_icon_after_recording(self, qapp, tmp_path):
        shell = make_shell(qapp, tmp_path)
        shell._updateWindowIcon()
        idle = shell.window.icon().pixmap(32).toImage()
        assert not idle.isNull()
        shell.controller.startListening()
        shell._updateWindowIcon()
        assert shell.window.icon().pixmap(32).toImage() != idle
        shell.controller.startTranscribing()
        shell._updateWindowIcon()
        assert shell.window.icon().pixmap(32).toImage() == idle

    def test_workspace_switch_preserves_edit_and_transcript(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.onboardingDone = True
        shell.settings.welcomeSeen = True
        window = shell.window
        editor = window.findChild(QObject, "editor")
        editor.setProperty("text", "Keep this draft.")
        for width, height in [(780, 580), (560, 420)]:
            window.resize(width, height)
            qapp.processEvents()
            window.findChild(QObject, "meetingTab").click()
            assert window.property("meetingPage")
            page = window.findChild(QObject, "meetingDialog")
            assert page.property("visible")
            page.setProperty("documentTitle", "Interview.mp4")
            window.findChild(QObject, "dictationTab").click()
            assert not page.property("visible")
            assert editor.property("text") == "Keep this draft."
            window.findChild(QObject, "meetingTab").click()
            assert page.property("documentTitle") == "Interview.mp4"
            shell.controller.startListening()
            assert not window.property("meetingPage")
            shell.controller.stopListening()

    def test_models_dialog_opens_with_list_model(self, qapp, tmp_path, qtbot) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        dialog = window.findChild(QObject, "modelsDialog")
        assert dialog is not None
        dialog.open()
        qtbot.waitUntil(lambda: bool(dialog.property("visible")))

    def test_secondary_windows_clamp_and_persist_resizes(self, qapp, tmp_path, qtbot) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        models = window.findChild(QObject, "modelsDialog")
        settings = window.findChild(QObject, "settingsDialog")
        assert models is not None and settings is not None

        models.open()
        settings.open()
        qtbot.waitUntil(lambda: bool(models.property("visible")))
        qtbot.waitUntil(lambda: bool(settings.property("visible")))
        available = qapp.primaryScreen().availableGeometry()
        assert models.property("width") <= available.width() - 32
        assert models.property("height") <= available.height() - 32
        assert settings.property("width") <= available.width() - 32
        assert settings.property("height") <= available.height() - 32

        models.setProperty("width", 700)
        models.setProperty("height", 600)
        settings.setProperty("width", 680)
        settings.setProperty("height", 560)
        qtbot.waitUntil(lambda: shell.settings.modelsWindowWidth == 700)
        qtbot.waitUntil(lambda: shell.settings.settingsWindowHeight == 560)
        assert shell.settings.modelsWindowHeight == 600
        assert shell.settings.settingsWindowWidth == 680

    def test_settings_window_renders_english_light_and_dark(self, qapp, tmp_path, qtbot) -> None:
        for theme_name in ("light", "dark"):
            settings = SettingsService(tmp_path / theme_name / "config.json")
            settings.language = "en"
            settings.theme = theme_name
            settings.hotkeysEnabled = False
            settings.soundCues = False
            settings.onboardingDone = True
            settings.welcomeSeen = True
            settings.recordingSaveDir = "/tmp/viska-screenshot-recordings"
            shell = ViskaShell(qapp, settings=settings, with_tray=False)
            _shells.append(shell)
            window = shell.window
            assert window is not None
            dialog = window.findChild(QObject, "settingsDialog")
            assert dialog is not None
            dialog.open()
            qtbot.waitUntil(lambda dialog=dialog: bool(dialog.property("visible")))
            qtbot.waitUntil(lambda dialog=dialog: dialog.contentItem().width() > 0)
            assert dialog.contentItem().childItems()
            image = dialog.grabWindow()
            screenshot = tmp_path / f"settings-en-{theme_name}.png"
            assert not image.isNull()
            assert image.save(str(screenshot))
            assert screenshot.stat().st_size > 1_000

    def test_models_window_renders_english_light_and_dark(self, qapp, tmp_path, qtbot) -> None:
        for theme_name in ("light", "dark"):
            config_path = tmp_path / theme_name / "config.json"
            config_path.parent.mkdir()
            models_dir = tmp_path / theme_name / "models"
            config_path.write_text(json.dumps({"models_dir": str(models_dir)}))
            settings = SettingsService(config_path)
            settings.language = "en"
            settings.theme = theme_name
            settings.hotkeysEnabled = False
            settings.soundCues = False
            settings.onboardingDone = True
            settings.welcomeSeen = True
            shell = ViskaShell(qapp, settings=settings, with_tray=False)
            _shells.append(shell)
            window = shell.window
            assert window is not None
            dialog = window.findChild(QObject, "modelsDialog")
            assert dialog is not None
            dialog.open()
            dialog.setProperty("showAllModels", True)
            dialog.setProperty("activeModelsExpanded", False)
            dialog.setProperty("accelerationExpanded", False)
            qtbot.waitUntil(lambda dialog=dialog: bool(dialog.property("visible")))
            qtbot.waitUntil(lambda dialog=dialog: dialog.contentItem().width() > 0)
            image = dialog.grabWindow()
            screenshot = tmp_path / f"models-en-{theme_name}.png"
            assert not image.isNull()
            assert image.save(str(screenshot))
            assert screenshot.stat().st_size > 1_000

    def test_recent_segments_dialog_and_controller_are_available(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        assert shell.recentSegments.rows == []
        source = MAIN_QML.read_text(encoding="utf-8")
        assert 'objectName: "recentSegmentsDialog"' in source
        assert "recentSegmentsController" in source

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
        shell.finalization.finalize("effective final")
        assert QGuiApplication.clipboard().text() == "effective final"

    def test_clipboard_output_works_when_auto_copy_is_off(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "clipboard"
        shell.settings.autoCopy = False
        shell.finalization.finalize("explicit clipboard output")
        assert QGuiApplication.clipboard().text() == "explicit clipboard output"

    def test_file_import_is_delivered_to_editor_even_when_viska_is_inactive(
        self, qapp, tmp_path
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "type"
        shell.router.own_window_active = lambda: False
        editor_texts = []
        shell.router.editorReady.connect(editor_texts.append)

        shell._finalizeDictationText("long file result", False)

        assert editor_texts == ["long file result"]

    def test_external_delivery_leaves_prefilled_editor_unchanged(
        self, qapp, tmp_path
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "clipboard"
        window = shell.window
        assert window is not None
        editor = window.findChild(QObject, "editor")
        assert editor is not None
        editor.setProperty("text", "existing Viska text")
        shell._delivery_contexts.append(DeliveryContext(external=True))

        shell._finalizeDictationText("latest external segment", True)
        qapp.processEvents()

        assert editor.property("text") == "existing Viska text"
        assert QGuiApplication.clipboard().text() == "latest external segment"

    def test_external_type_delivery_copies_even_with_auto_copy_disabled(
        self, qapp, tmp_path
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "type"
        shell.settings.autoCopy = False
        shell._delivery_contexts.append(DeliveryContext(external=True))

        shell._finalizeDictationText("background result", True)
        qapp.processEvents()

        assert QGuiApplication.clipboard().text() == "background result"

    def test_original_text_reaches_history_and_can_be_restored(
        self, qapp, tmp_path, monkeypatch
    ):
        import viska.app as app_mod
        from viska.core.delivery import _Outcome

        shell = make_shell(qapp, tmp_path)
        shell.settings.historyEnabled = True
        copied: list[str] = []
        monkeypatch.setattr(app_mod, "set_clipboard", lambda text: copied.append(text) or True)
        injected: list[str] = []
        monkeypatch.setattr(shell.router.ladder, "inject", lambda *a, **k: injected.append(a))
        editor_texts: list[str] = []
        shell.router.editorReady.connect(editor_texts.append)

        shell.finalization._deliver("Hej världen.", None, outcome=_Outcome(True, "hej varlden"))
        rows = shell.history._get_rows()
        assert [(r["text"], r["raw"]) for r in rows] == [("Hej världen.", "hej varlden")]
        assert shell.finalization.lastRawText == "hej varlden"

        assert shell.finalization.restoreOriginal() is True
        assert editor_texts == ["hej varlden"]
        assert copied == ["hej varlden"]
        assert injected == []  # never typed into another application

    @pytest.mark.parametrize("existing", ["", "Gammal text\nÅäö\n"])
    @pytest.mark.parametrize("auto_copy", [True, False])
    @pytest.mark.parametrize("injection_succeeds", [True, False])
    def test_two_background_segments_ignore_editor_and_publish_once(
        self, qapp, tmp_path, monkeypatch, existing, auto_copy, injection_succeeds
    ):
        import viska.app as app_mod
        from viska.core.inject.base import InjectionLadder, InjectorBackend
        from viska.core.status import BackendStatus

        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "type"
        shell.settings.autoCopy = auto_copy
        shell.router.own_window_active = lambda: False
        window = shell.window
        assert window is not None
        editor = window.findChild(QObject, "editor")
        assert editor is not None
        editor.setProperty("text", existing)
        published = []
        attempts = []
        system_clipboard = {"text": "old system clipboard"}

        def publish(text):
            system_clipboard["text"] = text
            published.append(text)
            return True

        class Target(InjectorBackend):
            id = "test-target"

            def probe(self):
                return BackendStatus("ready", "test target")

            def inject(self, text):
                assert system_clipboard["text"] == text
                attempts.append(text)
                return injection_succeeds

        monkeypatch.setattr(shell.router, "_prepare_external_clipboard", publish)
        redundant_copies = []
        monkeypatch.setattr(app_mod, "set_clipboard", lambda text: redundant_copies.append(text))
        shell.router._ladder = InjectionLadder([Target()], reprobe_cooldown=0)
        expected = ["Ny transkribering ett", "Ny transkribering två\n"]
        for text in expected:
            shell._captureDeliveryContext()
            shell._finalizeDictationText(text, True)
            qapp.processEvents()
            assert system_clipboard["text"] == text
            assert editor.property("text") == existing

        assert attempts == expected
        assert published == expected
        assert redundant_copies == []

    def test_clipboard_failure_is_visible_and_keeps_latest_segment(
        self, qapp, tmp_path, monkeypatch
    ):
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "type"
        shell.router.own_window_active = lambda: False
        monkeypatch.setattr(shell.router, "_prepare_external_clipboard", lambda text: False)
        window = shell.window
        assert window is not None
        shell._captureDeliveryContext()
        shell._finalizeDictationText("recoverable segment", True)
        qapp.processEvents()

        assert "Could not update the system clipboard" in window.property("lastError")
        assert shell.recentSegments.rows[0]["text"] == "recoverable segment"

    def test_editor_copy_uses_all_accumulated_text(self, qapp, tmp_path):
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "in_app"
        shell.settings.autoCopy = False
        window = shell.window
        assert window is not None
        shell._finalizeDictationText("Första stycket.", False)
        shell._finalizeDictationText("Andra stycket.", False)
        qapp.processEvents()

        assert QMetaObject.invokeMethod(window, "copyEditorText")
        assert QGuiApplication.clipboard().text() == "Första stycket. Andra stycket."

    def test_in_app_delivery_appends_to_prefilled_editor_once(
        self, qapp, tmp_path
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "type"
        window = shell.window
        assert window is not None
        editor = window.findChild(QObject, "editor")
        assert editor is not None
        editor.setProperty("text", "existing Viska text")
        shell._delivery_contexts.append(DeliveryContext(external=False))

        shell._finalizeDictationText("new in-app segment", True)
        qapp.processEvents()

        assert editor.property("text") == "existing Viska text new in-app segment"

    def test_editor_swaps_proofread_text_for_the_original_in_place(
        self, qapp, tmp_path
    ) -> None:
        from viska.core.delivery import _Outcome

        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "in_app"
        window = shell.window
        assert window is not None
        editor = window.findChild(QObject, "editor")
        assert editor is not None
        editor.setProperty("text", "Earlier text.")
        shell.finalization._deliver(
            "Hello, world.", DeliveryContext(external=False),
            outcome=_Outcome(proofread=True, original="hello world"),
        )
        qapp.processEvents()
        assert editor.property("text") == "Earlier text. Hello, world."
        assert window.property("originalOfferValid") is True

        assert QMetaObject.invokeMethod(window, "swapOriginal")
        assert editor.property("text") == "Earlier text. hello world"
        assert QGuiApplication.clipboard().text() == "hello world"
        assert QMetaObject.invokeMethod(window, "swapOriginal")
        assert editor.property("text") == "Earlier text. Hello, world."

        # Once the user edits the end, the offer no longer applies and nothing is swapped.
        editor.setProperty("text", "Earlier text. Hello, world. More.")
        assert window.property("originalOfferValid") is False
        assert QMetaObject.invokeMethod(window, "swapOriginal")
        assert editor.property("text") == "Earlier text. Hello, world. More."

    def test_unproofread_delivery_offers_no_original(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.outputMode = "in_app"
        window = shell.window
        assert window is not None
        shell.finalization._deliver("plain text", DeliveryContext(external=False))
        qapp.processEvents()
        assert window.property("originalOfferValid") is False

    def test_aborted_recording_context_is_not_reused_for_a_file_import(
        self, qapp, tmp_path
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.router.own_window_active = lambda: False
        shell._captureDeliveryContext()
        assert len(shell._delivery_contexts) == 1
        shell._discardLatestDeliveryContext(True)
        assert shell._delivery_contexts == []

        editor_texts = []
        shell.router.editorReady.connect(editor_texts.append)
        shell._finalizeDictationText("import after empty recording", False)
        assert editor_texts == ["import after empty recording"]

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
        assert actions == [
            "Idle", "Start dictation", "Show window", "Support the developer…", "Quit",
        ]
        controller.startListening()
        actions = [a.text() for a in tray.contextMenu().actions()
                   if not a.isSeparator() and a.isVisible()]
        assert actions == [
            "Listening", "Stop dictation", "Show window", "Support the developer…", "Quit",
        ]

    def test_icon_renders_per_state(self, qapp) -> None:
        for state in AppState:
            assert not make_tray_icon(state).isNull()


class TestHostMode:
    """B3a: the shell owns a HostController that follows the host_enabled setting."""

    @staticmethod
    def free_port() -> int:
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def test_host_controller_is_registered_and_idle_by_default(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        assert shell.engine.rootContext().contextProperty("hostController") is shell.host
        assert shell.host.running is False and shell.host.lastError == ""

    def test_setting_starts_and_stops_a_server_sharing_the_engines(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        import httpx

        monkeypatch.setenv("VISKA_HOST_TOKEN", "shell-test-token-0123456789")
        shell = make_shell(qapp, tmp_path)
        port = self.free_port()
        shell.settings.hostPort = port
        shell.settings.hostEnabled = True
        assert shell.host.running and shell.host.url == f"http://127.0.0.1:{port}"
        assert shell.host._server._engines is shell.engines  # one shared manager
        assert httpx.get(f"{shell.host.url}/health", timeout=5).status_code == 200
        shell.settings.hostEnabled = False
        assert shell.host.running is False
        with pytest.raises(httpx.TransportError):
            httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)

    def test_enabled_at_startup_and_busy_port_is_reported(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        import socket

        monkeypatch.setenv("VISKA_HOST_TOKEN", "shell-test-token-0123456789")
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        try:
            settings = SettingsService(tmp_path / "config.json")
            settings.hostPort = blocker.getsockname()[1]
            settings.hostEnabled = True
            settings.language = "en"
            settings.hotkeysEnabled = False
            settings.soundCues = False
            shell = ViskaShell(qapp, settings=settings, with_tray=False)
            _shells.append(shell)
            assert shell.host.running is False
            assert "used by another program" in shell.host.lastError
        finally:
            blocker.close()


class TestWindowsQpaPlatform:
    @pytest.mark.parametrize(("current", "expected"), [
        (None, "windows:menus=none"),
        ("", "windows:menus=none"),
        ("windows", "windows:menus=none"),
        ("windows:darkmode=2", "windows:darkmode=2,menus=none"),
        ("windows:menus=native", None),
        ("windows:darkmode=2,menus=none", None),
        ("offscreen", None),
        ("minimal", None),
    ])
    def test_win32(self, current, expected) -> None:
        from viska.app import windows_qpa_platform

        assert windows_qpa_platform(current, "win32") == expected

    @pytest.mark.parametrize("platform", ["linux", "darwin"])
    def test_other_platforms_untouched(self, platform) -> None:
        from viska.app import windows_qpa_platform

        assert windows_qpa_platform(None, platform) is None
        assert windows_qpa_platform("windows", platform) is None


def test_model_descriptions_follow_the_interface_language_live(qapp, tmp_path) -> None:
    shell = make_shell(qapp, tmp_path)

    def blurbs() -> dict[str, str]:
        return {row["id"]: row["blurb"] for row in shell.models.rows}

    english = blurbs()
    model_id = next(
        model.id for model in shell.models._catalog.models
        if dict(model.blurb).get("sv") and dict(model.blurb)["sv"] != dict(model.blurb)["en"]
    )
    swedish_blurb = dict(
        next(m for m in shell.models._catalog.models if m.id == model_id).blurb)["sv"]
    assert english[model_id] != swedish_blurb
    try:
        shell.settings.language = "sv"
        assert blurbs()[model_id] == swedish_blurb  # no restart needed
        shell.settings.language = "de"  # only en/sv descriptions exist: English
        assert blurbs()[model_id] == english[model_id]
        shell.settings.language = "sv"
        assert blurbs()[model_id] == swedish_blurb
    finally:
        shell.settings.language = "en"
    assert blurbs()[model_id] == english[model_id]
