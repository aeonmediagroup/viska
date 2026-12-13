"""S0-2: settings service — JSON persistence, validation, change signals."""

import json
from pathlib import Path

import pytest

from viska.core.settings import Settings, SettingsService, default_config_path


def service(tmp_path: Path) -> SettingsService:
    return SettingsService(tmp_path / "config.json")


class TestDefaults:
    def test_missing_file_gives_defaults(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        assert s.language == "system"
        assert s.theme == "system"
        assert s.silenceAutostopSeconds == 0.0
        assert s.welcomeSeen is False
        assert s.autoCopy is True
        assert s.autoPaste is False
        assert s.autoProofreadMode == "off"
        assert s.autoProofreadEnabled is False
        assert s.autoProofreadLevel == "grammar"
        assert s.proofreadAuto is False
        assert s.proofreadTarget == "local"
        assert s.proofreadLevel == "grammar"
        assert s.proofreadCloudProvider == "ollama-cloud"
        assert s.macosDoubleTapEnabled is True
        assert s.macosFallbackHotkey == "cmd+shift+d"
        assert s.recentSegmentsEnabled is True
        assert s.recentSegmentsLimit == 5
        assert s.modelsWindowWidth == 900
        assert s.modelsWindowHeight == 700
        assert s.settingsWindowWidth == 820
        assert s.settingsWindowHeight == 680

    def test_default_path_is_viska_config_json(self) -> None:
        path = default_config_path()
        assert path.name == "config.json"
        assert path.parent.name == "viska"


class TestPersistence:
    def test_round_trip(self, qapp, tmp_path) -> None:
        first = service(tmp_path)
        first.theme = "dark"
        first.language = "sv"
        first.activeLanguage = "sv"
        first.welcomeSeen = True
        first.sttDevice = "cpu"
        first.macosDoubleTapEnabled = False
        first.macosFallbackHotkey = "cmd+option+d"
        second = service(tmp_path)
        assert second.theme == "dark"
        assert second.language == "sv"
        assert second.activeLanguage == "sv"
        assert second.welcomeSeen is True
        assert second.sttDevice == "cpu"
        assert second.macosDoubleTapEnabled is False
        assert second.macosFallbackHotkey == "cmd+option+d"

    def test_secondary_window_sizes_round_trip(self, qapp, tmp_path) -> None:
        first = service(tmp_path)
        first.modelsWindowWidth = 1280
        first.modelsWindowHeight = 760
        first.settingsWindowWidth = 920
        first.settingsWindowHeight = 740
        second = service(tmp_path)
        assert second.modelsWindowWidth == 1280
        assert second.modelsWindowHeight == 760
        assert second.settingsWindowWidth == 920
        assert second.settingsWindowHeight == 740

    def test_legacy_ui_language_becomes_active_dictation_language(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 2, "language": "en"}))
        assert SettingsService(path).activeLanguage == "en"

    def test_existing_active_language_survives_migration(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "language": "sv",
                    "active_language": "en",
                }
            )
        )
        assert SettingsService(path).activeLanguage == "en"

    def test_auto_proofread_mode_round_trips(self, qapp, tmp_path) -> None:
        first = service(tmp_path)
        first.autoProofreadMode = "cloud"
        data = json.loads(first.path.read_text())
        assert data["proofread_auto"] is True
        assert data["proofread_target"] == "cloud"
        second = service(tmp_path)
        assert second.autoProofreadMode == "cloud"
        assert second.proofreadAuto is True
        assert second.proofreadTarget == "cloud"

    def test_proofread_auto_target_level_round_trip(self, qapp, tmp_path) -> None:
        first = service(tmp_path)
        first.proofreadAuto = True
        first.proofreadTarget = "cloud"
        first.proofreadLevel = "intuitive"
        second = service(tmp_path)
        assert second.proofreadAuto is True
        assert second.proofreadTarget == "cloud"
        assert second.proofreadLevel == "intuitive"

    def test_recent_segment_preferences_round_trip(self, qapp, tmp_path) -> None:
        first = service(tmp_path)
        first.recentSegmentsEnabled = False
        first.recentSegmentsLimit = 12
        second = service(tmp_path)
        assert second.recentSegmentsEnabled is False
        assert second.recentSegmentsLimit == 12

    def test_file_is_valid_sorted_json(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        s.theme = "light"
        body = s.path.read_text()
        assert body.endswith("\n")
        data = json.loads(body)
        assert list(data) == sorted(data)
        assert data["theme"] == "light"

    def test_no_write_until_a_change(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        assert not s.path.exists()
        s.theme = "dark"
        assert s.path.exists()


class TestValidation:
    def test_corrupt_file_backed_up_and_defaults(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text("{not json")
        s = SettingsService(path)
        assert s.theme == "system"
        assert (tmp_path / "config.json.bak").exists()

    def test_non_object_json_is_rejected(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text('["list"]')
        assert SettingsService(path).theme == "system"

    def test_bad_values_fall_back_per_field(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps(
                {
                    "theme": "neon",
                    "language": "sv",
                    "recording_save_mode": "silent",
                    "recording_format": "mp3",
                    "junk": 1,
                }
            )
        )
        s = SettingsService(path)
        assert s.theme == "system"
        assert s.language == "sv"
        assert s.recordingSaveMode == "ask"
        assert s.recordingFormat == "ogg"

    def test_setter_rejects_unknown_values(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        s.theme = "neon"
        assert s.theme == "system"
        assert not s.path.exists()

    def test_stt_device_rejects_unknown_values(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        s.sttDevice = "banana"
        assert s.sttDevice == "auto"
        assert not s.path.exists()

    def test_secondary_window_sizes_are_bounded(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"models_window_width": 10, "settings_window_height": 99999}))
        loaded = SettingsService(path)
        assert loaded.modelsWindowWidth == 900
        assert loaded.settingsWindowHeight == 680

        loaded.modelsWindowWidth = 99
        loaded.settingsWindowHeight = 99999
        assert loaded.modelsWindowWidth == 320
        assert loaded.settingsWindowHeight == 7680

    def test_recent_segment_limit_is_clamped_when_loading_config(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"recent_segments_limit": 99}))
        assert SettingsService(path).recentSegmentsLimit == 50
        path.write_text(json.dumps({"recent_segments_limit": 0}))
        assert SettingsService(path).recentSegmentsLimit == 1

    def test_active_language_rejects_unknown_values(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        s.activeLanguage = "sv"
        s.activeLanguage = "xx"
        assert s.activeLanguage == "sv"


class TestSignals:
    def test_change_emits(self, qapp, qtbot, tmp_path) -> None:
        s = service(tmp_path)
        with qtbot.waitSignal(s.themeChanged) as blocker:
            s.theme = "dark"
        assert blocker.args == ["dark"]

    def test_same_value_does_not_emit(self, qapp, qtbot, tmp_path) -> None:
        s = service(tmp_path)
        s.theme = "dark"
        with qtbot.assertNotEmitted(s.themeChanged):
            s.theme = "dark"

    def test_language_signal(self, qapp, qtbot, tmp_path) -> None:
        s = service(tmp_path)
        with qtbot.waitSignal(s.languageChanged) as blocker:
            s.language = "en"
        assert blocker.args == ["en"]


def test_schema_version_is_pinned() -> None:
    assert Settings().schema_version == 27


def test_stt_device_accepts_platform_accelerators(qapp, tmp_path) -> None:
    settings = service(tmp_path)
    for device in ("metal", "vulkan", "cuda", "cpu", "auto"):
        settings.sttDevice = device
        assert settings.sttDevice == device


def test_legacy_auto_proofread_enabled_migrates_to_local_mode(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 6, "auto_proofread_enabled": True}))
    settings = SettingsService(path)
    assert settings.autoProofreadMode == "local"
    assert settings.autoProofreadEnabled is True


def test_legacy_disabled_auto_proofread_migrates_to_off_mode(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 6, "auto_proofread_enabled": False}))
    settings = SettingsService(path)
    assert settings.autoProofreadMode == "off"
    assert settings.autoProofreadEnabled is False


def test_legacy_auto_proofread_level_migrates_to_local_mode(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 5, "proofread_auto_level": "light"}))
    settings = SettingsService(path)
    assert settings.autoProofreadMode == "local"
    assert settings.autoProofreadLevel == "grammar"
    assert settings.proofreadLevel == "grammar"


def test_legacy_disabled_auto_proofread_stays_disabled(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 5, "proofread_auto_level": "off"}))
    settings = SettingsService(path)
    assert settings.autoProofreadMode == "off"
    assert settings.autoProofreadEnabled is False
    assert settings.autoProofreadLevel == "grammar"


def test_legacy_migration_never_enables_cloud_mode(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 6,
                "auto_proofread_enabled": True,
                "proofread_cloud_provider": "anthropic",
            }
        )
    )
    assert SettingsService(path).autoProofreadMode == "local"


def test_existing_macos_double_tap_opt_out_is_preserved(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 4,
                "macos_double_tap_enabled": False,
            }
        )
    )
    assert SettingsService(path).macosDoubleTapEnabled is False


def test_legacy_silence_autostop_default_migrates_off(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "silence_autostop_seconds": 2.0,
            }
        )
    )
    assert SettingsService(path).silenceAutostopSeconds == 0.0


def test_legacy_custom_silence_autostop_is_kept(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "silence_autostop_seconds": 4.0,
            }
        )
    )
    assert SettingsService(path).silenceAutostopSeconds == 4.0


# -- proofread switch/target/level migration matrix (S089, schema 12) --------


class TestProofreadMigration:
    def test_legacy_auto_proofread_mode_off_is_kept(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 11, "auto_proofread_mode": "off"}))
        settings = SettingsService(path)
        assert settings.proofreadAuto is False
        assert settings.proofreadTarget == "local"

    def test_legacy_auto_proofread_mode_local_migrates(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 11, "auto_proofread_mode": "local"}))
        settings = SettingsService(path)
        assert settings.proofreadAuto is True
        assert settings.proofreadTarget == "local"

    def test_legacy_auto_proofread_mode_cloud_migrates(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 11, "auto_proofread_mode": "cloud"}))
        settings = SettingsService(path)
        assert settings.proofreadAuto is True
        assert settings.proofreadTarget == "cloud"

    def test_legacy_bool_enabled_migrates_to_local(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 6, "auto_proofread_enabled": True}))
        settings = SettingsService(path)
        assert settings.proofreadAuto is True
        assert settings.proofreadTarget == "local"

    def test_legacy_bool_disabled_migrates_to_off(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 6, "auto_proofread_enabled": False}))
        settings = SettingsService(path)
        assert settings.proofreadAuto is False
        assert settings.proofreadTarget == "local"

    @pytest.mark.parametrize(
        "legacy_level,expected",
        [("light", "grammar"), ("standard", "grammar"), ("rewrite", "intuitive")],
    )
    def test_legacy_level_names_map_to_new_levels(
        self, qapp, tmp_path, legacy_level, expected
    ) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"schema_version": 5, "proofread_auto_level": legacy_level}))
        assert SettingsService(path).proofreadLevel == expected

    def test_new_keys_round_trip_unchanged_by_migration(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps(
                {
                    "schema_version": 12,
                    "proofread_auto": True,
                    "proofread_target": "cloud",
                    "proofread_level": "intuitive",
                    # A stale legacy key must not override the new ones.
                    "auto_proofread_mode": "local",
                    "proofread_auto_level": "light",
                }
            )
        )
        settings = SettingsService(path)
        assert settings.proofreadAuto is True
        assert settings.proofreadTarget == "cloud"
        assert settings.proofreadLevel == "intuitive"

    def test_invalid_new_target_falls_back_to_default(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps({"proofread_auto": True, "proofread_target": "carrier-pigeon"})
        )
        settings = SettingsService(path)
        assert settings.proofreadAuto is True
        assert settings.proofreadTarget == "local"

    def test_invalid_new_level_falls_back_to_default(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"proofread_level": "extreme"}))
        assert SettingsService(path).proofreadLevel == "grammar"

    def test_setter_rejects_legacy_and_unknown_level_names_via_proofread_level(
        self, qapp, tmp_path
    ) -> None:
        s = service(tmp_path)
        s.proofreadLevel = "nonsense"
        assert s.proofreadLevel == "grammar"

    def test_auto_proofread_level_setter_still_accepts_legacy_names(
        self, qapp, tmp_path
    ) -> None:
        s = service(tmp_path)
        s.autoProofreadLevel = "rewrite"
        assert s.autoProofreadLevel == "intuitive"
        assert s.proofreadLevel == "intuitive"


class TestHostSettings:
    def test_defaults_are_off_and_suggesting(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        assert s.hostEnabled is False
        assert s.hostPort == 8765
        assert s.hostAllowProofread is True
        assert s.host_models_value() == {}

    def test_round_trip_and_signals(self, qapp, qtbot, tmp_path) -> None:
        s = service(tmp_path)
        with qtbot.waitSignal(s.hostEnabledChanged) as enabled:
            s.hostEnabled = True
        assert enabled.args == [True]
        with qtbot.waitSignal(s.hostPortChanged) as port:
            s.hostPort = 9001
        assert port.args == [9001]
        s.hostAllowProofread = False
        with qtbot.waitSignal(s.hostModelsChanged):
            s.set_host_model("sv", "kb-whisper-large-ct2")
        again = service(tmp_path)
        assert again.hostEnabled is True and again.hostPort == 9001
        assert again.hostAllowProofread is False
        assert again.host_models_value() == {"sv": "kb-whisper-large-ct2"}

    def test_clearing_a_model_slot(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        s.set_host_model("en", "whisper-large-v3-turbo-ct2")
        s.set_host_model("en", "")
        assert s.host_models_value() == {}

    def test_invalid_port_is_rejected_and_coerced(self, qapp, tmp_path) -> None:
        s = service(tmp_path)
        for bad in (0, 70000, -1):
            s.hostPort = bad
            assert s.hostPort == 8765
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"host_port": 99999, "host_models": {"sv": 3}}))
        loaded = SettingsService(path)
        assert loaded.hostPort == 8765 and loaded.host_models_value() == {}


def test_deepseek_defaults_move_to_kimi_k3(qapp, tmp_path) -> None:
    # The September build, the 1017 build and "provider default" all end at Kimi K3.
    for schema, model in (
        (15, "deepseek-v4.1-flash"),
        (16, "deepseek-v4.1-flash"),
        (26, "deepseek-v4.1-flash:1017"),
        (26, ""),
    ):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({
            "schema_version": schema,
            "proofread_cloud_provider": "ollama-cloud",
            "proofread_model": model,
        }))
        assert SettingsService(path=path).proofreadModel == "kimi-k3", (schema, model)


def test_other_model_choices_are_kept(qapp, tmp_path) -> None:
    for raw in (
        {"schema_version": 15, "proofread_cloud_provider": "ollama-cloud",
         "proofread_model": "deepseek-v4-pro:0813"},
        {"schema_version": 26, "proofread_cloud_provider": "ollama-cloud",
         "proofread_model": "gpt-oss:120b"},
        {"schema_version": 27, "proofread_cloud_provider": "ollama-cloud",
         "proofread_model": "deepseek-v4.1-flash:1017"},
        {"schema_version": 26, "proofread_cloud_provider": "openrouter",
         "proofread_model": "deepseek-v4.1-flash"},
        {"schema_version": 26, "proofread_cloud_provider": "openrouter",
         "proofread_model": ""},
    ):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(raw))
        assert SettingsService(path=path).proofreadModel == raw["proofread_model"]


def test_fresh_install_has_no_pinned_proofread_model(qapp, tmp_path) -> None:
    # A new install stores "" and the provider default (Kimi K3) applies.
    from viska.core.proofread.ollama import OllamaCloudProofreader

    assert SettingsService(path=tmp_path / "config.json").proofreadModel == ""
    assert OllamaCloudProofreader.default_model == "kimi-k3"


def test_voice_submit_defaults_off_and_round_trips(qapp, tmp_path) -> None:
    settings = service(tmp_path)
    assert settings.voiceSubmit is False
    assert settings.voice_submit_value() is False
    settings.voiceSubmit = True
    assert settings.voice_submit_value() is True
    assert service(tmp_path).voiceSubmit is True
    settings.voiceSubmit = False
    assert service(tmp_path).voiceSubmit is False


def test_app_modes_validate_and_persist(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_modes": [
        {"app": "  SLACK  ", "style": "email", "prompt": "x" * 4001},
        {"app": "bad", "style": "other", "prompt": 7},
        {"app": " ", "style": "off"}, {"app": 42, "style": "off"},
        {"app": "a" * 201, "style": "chat"},
    ]}))
    settings = SettingsService(path)
    assert settings.app_modes_value() == [
        {"app": "SLACK", "style": "email", "prompt": "x" * 4000},
        {"app": "bad", "style": "chat", "prompt": ""},
    ]
    assert Settings().schema_version == 27
    settings.app_modes_value()[0]["app"] = "changed"
    assert settings.app_modes_value()[0]["app"] == "SLACK"


def test_app_modes_slots(qapp, qtbot, tmp_path) -> None:
    settings = service(tmp_path)
    with qtbot.waitSignal(settings.appModesChanged):
        assert settings.addAppMode(" Slack ")
    assert not settings.addAppMode("SLACK")
    assert not settings.addAppMode(" ")
    with qtbot.waitSignal(settings.appModesChanged):
        settings.setAppModeApp(0, " Outlook ")
    with qtbot.waitSignal(settings.appModesChanged):
        settings.setAppModeStyle(0, "off")
    settings.setAppModeStyle(0, "not-a-style")
    with qtbot.waitSignal(settings.appModesChanged):
        settings.setAppModePrompt(0, "p" * 4001)
    assert settings.app_modes_value() == [
        {"app": "Outlook", "style": "off", "prompt": "p" * 4000}
    ]
    assert service(tmp_path).app_modes_value() == settings.app_modes_value()
    with qtbot.waitSignal(settings.appModesChanged):
        settings.removeAppMode(0)
    assert settings.app_modes_value() == []


def test_transcribe_while_speaking_becomes_the_default_once(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"schema_version": 24, "progressive_transcription": False,
                                "host_progressive": False}))
    service = SettingsService(path)
    assert service.progressive_transcription_value()
    assert service.host_progressive_value()

    # Turning it off afterwards sticks: the migration runs only for older files.
    path.write_text(json.dumps({"schema_version": 25, "progressive_transcription": False}))
    assert not SettingsService(path).progressive_transcription_value()
