"""Dictate-and-translate regression coverage across settings, routing and providers."""

import json
from types import SimpleNamespace

import httpx
import pytest
from test_delivery import make_pipeline
from test_dictation import service  # noqa: F401
from test_remote_engine import fake_keyring, host, remote_service  # noqa: F401

from viska.cli import _DBUS_METHODS, build_parser, picked_verb
from viska.core.hotkeys.base import BackendStatus, HotkeyBackend
from viska.core.hotkeys.manager import HotkeyManager, _portal_trigger
from viska.core.hotkeys.portal import TRANSLATE_ID, PortalHotkeyBackend
from viska.core.hotkeys.windows import WindowsHotkeyBackend, parse_windows_combo
from viska.core.proofread.ollama import OllamaProofreader
from viska.core.settings import Settings, SettingsService, _coerced
from viska.core.state import AppController, AppState
from viska.core.translate import normalize_translation_language, translation_prompt
from viska.dbusapi import ViskaDBusService


def test_translation_prompt_and_language_normalization() -> None:
    assert normalize_translation_language(" SV ") == "sv"
    assert normalize_translation_language("  ") == "en"
    assert normalize_translation_language("unknown") == "en"
    assert translation_prompt(" DE ").count("German") >= 2
    assert translation_prompt("unknown") == translation_prompt("en")
    assert translation_prompt("en").count("English") >= 2


def test_translation_settings_round_trip(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    settings = SettingsService(path)
    assert Settings().schema_version == 26
    assert settings.hotkeyTranslate == ""
    assert settings.translateTo == "en"
    settings.translateTo = " FR "
    settings.hotkeyTranslate = " ctrl+alt+t "
    assert settings.translate_to_value() == "fr"
    assert settings.hotkey_translate_value() == "ctrl+alt+t"
    reloaded = SettingsService(path)
    assert reloaded.translateTo == "fr"
    assert reloaded.hotkeyTranslate == "ctrl+alt+t"
    reloaded.hotkeyTranslate = "  "
    reloaded.translateTo = "unknown"
    assert SettingsService(path).hotkeyTranslate == ""
    assert SettingsService(path).translateTo == "en"
    assert _coerced({"translate_to": " SV ", "hotkey_translate": " t "}).translate_to == "sv"
    assert _coerced({"translate_to": "xx"}).translate_to == "en"


def test_translate_recording_resets_and_stops(request, qtbot) -> None:
    svc, controller, _settings = request.getfixturevalue("service")
    with qtbot.waitSignal(svc.recordingProofreadChoiceChanged):
        svc.toggleTranslate()
    assert controller.app_state is AppState.LISTENING
    assert svc.recordingTranslates is True
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.toggleTranslate()
    assert svc.translate_for_recording() is True
    svc.startListening()
    assert svc.recordingTranslates is False
    with qtbot.waitSignal(svc.finalText, timeout=5000):
        svc.stopListening()


def test_translation_delivery_success_and_failure(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, "off")
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("raw", translate=True)
    assert proofreader.calls == [("raw", "intuitive", "ollama")]
    assert proofreader.configs[0].custom_prompt == translation_prompt("en")
    assert proofreader.configs[0].level == "intuitive"
    proofreader.automaticReady.emit("raw", "translated")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    assert delivered == ["translated"]
    pipeline.finalize("second", translate=True)
    proofreader.automaticFailed.emit("second", "offline", "retry")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    assert delivered == ["translated", "second"]
    assert statuses[0].startswith("Translation failed; delivered the original text.")
    assert statuses[0].endswith("offline — retry")
    pipeline.finalize("already translated", translate=True, skip_local_proofread=True)
    assert delivered[-1] == "already translated"
    assert len(proofreader.calls) == 2


def test_translation_unavailable_keeps_original(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, "off", start=False)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("original", translate=True)
    assert proofreader.calls == [("original", "intuitive", "ollama")]
    assert delivered == ["original"]
    assert statuses == ["Translation was unavailable; delivered the original text."]


def test_translation_is_the_provider_system_prompt() -> None:
    seen: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.read()))
        return httpx.Response(200, text=json.dumps({
            "message": {"content": "translated"}, "done": True,
        }))

    provider = OllamaProofreader(transport=httpx.MockTransport(handle))
    try:
        result = provider.proofread("original", "intuitive", "en",
                                    system_override=translation_prompt("en"))
    finally:
        provider.close()
    assert result.text == "translated"
    assert seen[0]["messages"][0]["content"].startswith(
        "You translate dictated text into English."
    )


def test_remote_translation_is_per_recording(request, qtbot) -> None:
    svc, _controller, settings, _tracker = request.getfixturevalue("remote_service")
    remote_host = request.getfixturevalue("host")
    settings.proofreadAuto = False
    settings.remoteProofreadWhere = "host"
    remote_host.health["features"] = ["client_prompt"]
    svc.toggleTranslate()
    assert svc._recording_host_proofreads is True
    assert svc._recording_host_prompt == translation_prompt("en")
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000):
        svc.stopListening()
    assert remote_host.forms[-1]["proofread"] == "intuitive"
    assert (
        b'name="prompt"\r\n\r\nYou translate dictated text into English.'
        in remote_host.requests[-1].content
    )
    svc.startListening()
    assert svc._recording_host_proofreads is False
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000):
        svc.stopListening()
    assert "proofread" not in remote_host.forms[-1]


def _translate_once(svc, qtbot) -> list:
    svc.toggleTranslate()
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000) as blocker:
        svc.stopListening()
    return blocker.args


def _remote_translation_setup(request):
    svc, _controller, settings, _tracker = request.getfixturevalue("remote_service")
    remote_host = request.getfixturevalue("host")
    settings.proofreadAuto = False
    settings.remoteProofreadWhere = "host"
    notices: list[str] = []
    svc.noticeOccurred.connect(lambda message, _hint: notices.append(message))
    return svc, remote_host, notices


def test_host_that_used_the_translation_prompt_finishes_the_recording(request, qtbot) -> None:
    svc, remote_host, notices = _remote_translation_setup(request)
    remote_host.health["features"] = ["client_prompt"]
    remote_host.proofread_response = {"proofread_applied": True, "prompt_source": "client"}
    _text, _live, host_finished, _language = _translate_once(svc, qtbot)
    assert host_finished is True
    assert notices == []


@pytest.mark.parametrize(
    ("features", "response"),
    [
        # An older or locked-down host that does not take client prompts.
        ([], {"proofread_applied": True}),
        # Takes the field but says it used its own prompt.
        (["client_prompt"], {"proofread_applied": True, "prompt_source": "server"}),
        (["client_prompt"], {"proofread_applied": True, "prompt_source": "default"}),
        # Could not proofread at all.
        (["client_prompt"], {"proofread_applied": False, "warning": "proofread_failed"}),
    ],
)
def test_translation_falls_back_to_this_computer_when_the_host_did_not_translate(
    request, qtbot, features, response
) -> None:
    svc, remote_host, notices = _remote_translation_setup(request)
    remote_host.health["features"] = features
    remote_host.proofread_response = response
    _text, _live, host_finished, _language = _translate_once(svc, qtbot)
    # Not finished by the host: the local pipeline translates (or reports why not).
    assert host_finished is False
    assert notices == []


def test_ignored_custom_prompt_stays_silent_for_ordinary_proofreading(request, qtbot) -> None:
    svc, remote_host, notices = _remote_translation_setup(request)
    svc._settings.proofreadAuto = True
    svc._settings.proofreadLevel = "intuitive"
    svc._settings.proofreadCustomPrompt = "Write like a pirate."
    remote_host.health["features"] = ["client_prompt"]
    remote_host.proofread_response = {"proofread_applied": True, "prompt_source": "server"}
    svc.startListening()
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000) as blocker:
        svc.stopListening()
    assert blocker.args[2] is True
    assert notices == []


def test_macos_detector_ignores_an_empty_translate_combo() -> None:
    from viska.core.hotkeys.macos import _EVENT_KEY_DOWN, _MacOSComboDetector

    detector = _MacOSComboDetector("")
    assert detector.feed(_EVENT_KEY_DOWN, 17, 0) is False


def test_windows_translate_combo_optional_and_registered(monkeypatch, qapp) -> None:
    from test_windows_hotkeys import _FakeKernel32, _FakeUser32

    import viska.core.hotkeys.windows as windows

    user32 = _FakeUser32()
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows, "_user32", lambda: user32)
    monkeypatch.setattr(windows, "_kernel32", lambda: _FakeKernel32())
    backend = WindowsHotkeyBackend()
    assert backend.start()
    backend.stop()
    assert 0x564C not in user32.registered
    assert "translate" not in backend.status.detail
    translated = WindowsHotkeyBackend(translate_combo="ctrl+alt+t")
    mods, key = parse_windows_combo("ctrl+alt+t")
    user32.queue_hotkey(0x564C, mods, key)
    seen: list[bool] = []
    translated.translateRequested.connect(lambda: seen.append(True))
    assert translated.start()
    assert 0x564C in user32.registered
    translated.stop()


def test_portal_translate_shortcut_is_optional(monkeypatch, qapp, qtbot) -> None:
    entries: list[list] = []

    def capture(self, generation, stop, shortcuts):
        entries.append(shortcuts)

    monkeypatch.setattr(PortalHotkeyBackend, "probe",
                        lambda self: BackendStatus("ready", "test"))
    monkeypatch.setattr(PortalHotkeyBackend, "_run", capture)
    empty = PortalHotkeyBackend()
    assert empty.start()
    assert TRANSLATE_ID not in [item[0] for item in entries[-1]]
    assert _portal_trigger("") == ""
    empty.stop()
    configured = PortalHotkeyBackend(translate_trigger="CTRL+ALT+t")
    assert configured.start()
    assert next(item[1]["preferred_trigger"] for item in entries[-1]
                if item[0] == TRANSLATE_ID) == ("s", "CTRL+ALT+t")
    configured._session_handle = "session"
    configured._set_status(BackendStatus("ready", "test"))
    with qtbot.waitSignal(configured.translateRequested):
        configured._deliver((configured._generation, "Activated", TRANSLATE_ID))
    configured.stop()


def test_manager_forwards_translation_except_while_muted(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    backend = HotkeyBackend()
    manager = HotkeyManager(settings, backends=[backend])
    seen: list[bool] = []
    manager.translateRequested.connect(lambda: seen.append(True))
    backend.translateRequested.emit()
    manager.set_muted(True)
    backend.translateRequested.emit()
    assert seen == [True]


def test_cli_translate_maps_to_running_instance(qapp) -> None:
    assert picked_verb(build_parser().parse_args(["--translate"])) == "translate"
    assert _DBUS_METHODS["translate"] == "Translate"
    seen: list[bool] = []
    dbus = ViskaDBusService(
        AppController(), actions=SimpleNamespace(toggleTranslate=lambda: seen.append(True))
    )
    dbus.Translate()
    assert seen == [True]


def test_translate_settings_in_the_real_ui(qapp, tmp_path) -> None:
    from PySide6.QtCore import QMetaObject, QObject
    from test_app_shell import make_shell

    shell = make_shell(qapp, tmp_path)
    try:
        window = shell.engine.rootObjects()[0]
        dialog = window.findChild(QObject, "settingsDialog")
        QMetaObject.invokeMethod(dialog, "open")
        qapp.processEvents()
        field = window.findChild(QObject, "translateShortcut")
        box = window.findChild(QObject, "translateToBox")
        assert field is not None and box is not None
        assert field.property("combo") == ""
        assert box.property("currentValue") == "en"

        shell.settings.translateTo = "de"
        shell.settings.hotkeyTranslate = "ctrl+alt+shift+t"
        qapp.processEvents()
        assert box.property("currentValue") == "de"
        assert field.property("combo") == "ctrl+alt+shift+t"

        # "Clear" emits an empty combination, which removes the shortcut.
        field.comboEdited.emit("")
        qapp.processEvents()
        assert shell.settings.hotkey_translate_value() == ""
        assert field.property("combo") == ""
    finally:
        shell.shutdown()
