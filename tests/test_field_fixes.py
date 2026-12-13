"""Regression tests for the first Kubuntu field test (0.5.1).

Three classes of bug: a crashing hotkey backend took the app down,
read-only installs silently lost the Swedish translation, and download
progress/failures were invisible.
"""

import os
import stat
import wave

import pytest
from PySide6.QtCore import QObject
from test_i18n import MINI_TS

import viska.core.i18n as i18n_mod
from viska.core.hotkeys.base import BackendStatus, HotkeyBackend
from viska.core.hotkeys.manager import HotkeyManager
from viska.core.hotkeys.portal import PortalHotkeyBackend
from viska.core.i18n import TranslationManager, compile_translations, qm_output_dir
from viska.core.settings import SettingsService


class ExplodingBackend(HotkeyBackend):
    id = "exploding"
    name = "Exploding"

    def __init__(self, explode_in: str, parent=None) -> None:
        super().__init__(parent)
        self._explode_in = explode_in

    def probe(self) -> BackendStatus:
        if self._explode_in == "probe":
            raise RuntimeError("boom in probe")
        status = BackendStatus("ready", "fake")
        self._set_status(status)
        return status

    def start(self) -> bool:
        raise RuntimeError("boom in start")

    def stop(self) -> None:
        pass


class WorkingBackend(HotkeyBackend):
    id = "working"
    name = "Working"

    def probe(self) -> BackendStatus:
        status = BackendStatus("ready", "ok")
        self._set_status(status)
        return status

    def start(self) -> bool:
        return True

    def stop(self) -> None:
        pass


class TestHotkeyCrashResilience:
    """The portal backend crashed the whole app on KDE Wayland — never again."""

    def test_exploding_probe_does_not_stop_the_ladder(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        exploding = ExplodingBackend("probe")
        working = WorkingBackend()
        manager = HotkeyManager(settings, backends=[exploding, working])
        assert manager.start()
        assert manager.active_backend is working
        assert exploding.status.state == "unavailable"
        assert "crashed" in exploding.status.detail

    def test_exploding_start_does_not_stop_the_ladder(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        manager = HotkeyManager(settings, backends=[ExplodingBackend("start"), WorkingBackend()])
        assert manager.start()

    def test_all_exploding_means_no_hotkeys_but_no_crash(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        manager = HotkeyManager(settings, backends=[ExplodingBackend("start")])
        assert not manager.start()

    def test_portal_start_never_raises_here(self, qapp) -> None:
        backend = PortalHotkeyBackend()
        assert backend.start() is False  # no bus on macOS — and no exception
        assert backend.status.state == "unavailable"


class TestReadOnlyInstallTranslations:
    """/opt/viska is root-owned: .qm must compile into the user cache."""

    def test_qm_output_falls_back_to_cache(self, tmp_path, monkeypatch) -> None:
        src = tmp_path / "i18n"
        src.mkdir()
        (src / "viska_sv.ts").write_text(MINI_TS)
        cache = tmp_path / "cache"
        monkeypatch.setattr(i18n_mod.platformdirs, "user_cache_dir", lambda app: str(cache))
        src.chmod(stat.S_IRUSR | stat.S_IXUSR)  # read-only, like /opt/viska
        # Root inside a CI container can write through mode bits, so chmod is
        # not by itself a hermetic simulation of a root-owned installation.
        monkeypatch.setattr(i18n_mod.os, "access", lambda path, mode: path != src)
        try:
            versioned = qm_output_dir(src)
            assert versioned.parent == cache / "i18n"  # one directory per catalog version
            assert compile_translations(src)
            assert (versioned / "viska_sv.qm").exists()
        finally:
            src.chmod(0o755)

    def test_manager_loads_qm_from_cache(self, qapp, tmp_path, monkeypatch) -> None:
        from PySide6.QtCore import QCoreApplication

        src = tmp_path / "i18n"
        src.mkdir()
        (src / "viska_sv.ts").write_text(MINI_TS)
        cache = tmp_path / "cache"
        monkeypatch.setattr(i18n_mod.platformdirs, "user_cache_dir", lambda app: str(cache))
        src.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            settings = SettingsService(tmp_path / "config.json")
            settings.language = "sv"
            manager = TranslationManager(settings, qapp, i18n_dir=src)
            try:
                assert manager.current == "sv"
                assert QCoreApplication.translate("X", "Hello") == "Hej"
            finally:
                settings.language = "en"
        finally:
            src.chmod(0o755)

    def test_writable_dir_keeps_qm_next_to_ts(self, tmp_path) -> None:
        src = tmp_path / "i18n"
        src.mkdir()
        assert qm_output_dir(src) == src


class TestProgressThrottle:
    """Progress updates are throttled without rebuilding the QML model."""

    def test_same_percent_does_not_emit(self, qapp, tmp_path, monkeypatch) -> None:
        from test_downloader import make_model

        import viska.core.models.controller as controller_mod
        from viska.core.models.controller import ModelsController
        from viska.core.models.downloader import DownloadManager

        fake = make_model("https://example.org/m.bin", model_id="m")

        class FakeCatalog:
            models = (fake,)

            def by_id(self, mid):
                return fake

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        progress_emits = []
        row_emits = []
        controller.progressChanged.connect(progress_emits.append)
        controller.rowsChanged.connect(lambda: row_emits.append(1))

        total = fake.size_bytes
        controller._on_progress("m", 1, total)  # 0 %
        controller._on_progress("m", 2, total)  # still 0 % → no emit
        controller._on_progress("m", total // 2, total)  # 50 %
        controller._on_progress("m", total // 2 + 1, total)  # still 50 %
        assert progress_emits == ["m", "m"]
        assert row_emits == []
        manager.shutdown()

    def test_rows_expose_progress_metadata(self, qapp, tmp_path, monkeypatch) -> None:
        from test_downloader import make_model

        import viska.core.models.controller as controller_mod
        from viska.core.models.controller import ModelsController
        from viska.core.models.downloader import DownloadManager

        fake = make_model("https://example.org/m.bin", model_id="m")

        class FakeCatalog:
            models = (fake,)

            def by_id(self, mid):
                return fake

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)

        controller._on_state("m", "downloading", "")
        row = controller._get_rows()[0]
        assert row["progressKnown"] is False
        assert row["progress"] == 0.0

        controller._on_progress("m", fake.size_bytes // 4, fake.size_bytes)
        row = controller._get_rows()[0]
        assert row["progressKnown"] is True
        assert row["progress"] == 0.25
        assert row["progressPercent"] == 25
        assert row["progressReceivedMb"] > 0
        assert row["progressTotalMb"] > 0
        manager.shutdown()

    def test_failure_is_visible_in_rows(self, qapp, tmp_path, monkeypatch) -> None:
        from test_downloader import make_model

        import viska.core.models.controller as controller_mod
        from viska.core.models.controller import ModelsController
        from viska.core.models.downloader import DownloadManager

        fake = make_model("https://example.org/m.bin", model_id="m")

        class FakeCatalog:
            models = (fake,)

            def by_id(self, mid):
                return fake

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        controller._on_state("m", "failed", "sha256 mismatch — downloaded file deleted")
        row = controller._get_rows()[0]
        assert row["failed"] is True
        assert "sha256" in row["state"]
        manager.shutdown()


def test_logging_setup_is_idempotent(tmp_path, monkeypatch) -> None:
    import viska.core.log as log_mod

    monkeypatch.setattr(log_mod.platformdirs, "user_state_dir", lambda app: str(tmp_path / "state"))
    path1 = log_mod.setup_logging()
    path2 = log_mod.setup_logging()
    assert path1 == path2
    assert path1 is not None and path1.parent.exists()


@pytest.mark.skipif(getattr(os, "getuid", lambda: 1)() == 0, reason="root can write anywhere")
def test_app_icon_is_bundled() -> None:
    from viska.app import APP_ICON

    assert APP_ICON.exists()


class TestCuePlayerTeardown:
    """Audio cues prefer native players and never interrupt dictation."""

    def test_system_player_is_preferred(self, qapp, monkeypatch) -> None:
        import viska.core.sounds as sounds_mod
        from viska.core.sounds import CuePlayer

        calls: list[list[str]] = []
        monkeypatch.setattr(sounds_mod.sys, "platform", "linux")
        monkeypatch.setattr(
            sounds_mod.shutil,
            "which",
            lambda command: "/usr/bin/pw-play" if command == "pw-play" else None,
        )
        monkeypatch.setattr(
            sounds_mod.subprocess,
            "Popen",
            lambda args, **_kw: calls.append(args),
        )
        player = CuePlayer()
        player.play("start")
        assert calls == [["/usr/bin/pw-play", str(sounds_mod.SOUNDS_DIR / "start.wav")]]

    def test_mac_uses_afplay(self, qapp, monkeypatch) -> None:
        import viska.core.sounds as sounds_mod

        calls = []
        monkeypatch.setattr(sounds_mod.sys, "platform", "darwin")
        monkeypatch.setattr(
            sounds_mod.shutil,
            "which",
            lambda cmd: "/usr/bin/afplay" if cmd == "afplay" else None,
        )
        monkeypatch.setattr(sounds_mod.subprocess, "Popen", lambda args, **kw: calls.append(args))
        player = sounds_mod.CuePlayer()
        for cue in sounds_mod.CUES:
            player.play(cue)
        assert [call[0] for call in calls] == ["/usr/bin/afplay"] * 3

    def test_windows_uses_winsound(self, qapp, monkeypatch) -> None:
        import sys
        from types import SimpleNamespace

        import viska.core.sounds as sounds_mod

        calls = []
        monkeypatch.setattr(sounds_mod.sys, "platform", "win32")
        monkeypatch.setattr(sounds_mod.shutil, "which", lambda cmd: None)
        winsound = SimpleNamespace(
            SND_FILENAME=1,
            SND_ASYNC=2,
            SND_NODEFAULT=4,
            PlaySound=lambda path, flags: calls.append((path, flags)),
        )
        monkeypatch.setitem(sys.modules, "winsound", winsound)
        player = sounds_mod.CuePlayer()
        player.play("stop")
        assert calls == [(str(sounds_mod.SOUNDS_DIR / "stop.wav"), 7)]
        assert player._used_sounddevice is False

    def test_sounddevice_fallback_caches_samples_and_stops(self, qapp, monkeypatch) -> None:
        import sys
        from types import SimpleNamespace

        import numpy as np

        import viska.core.sounds as sounds_mod

        calls = []
        stopped = []
        monkeypatch.setattr(sounds_mod.sys, "platform", "linux")
        monkeypatch.setattr(sounds_mod.shutil, "which", lambda cmd: None)
        fake = SimpleNamespace(
            play=lambda data, rate: calls.append((data, rate)), stop=lambda: stopped.append(True)
        )
        monkeypatch.setitem(sys.modules, "sounddevice", fake)
        player = sounds_mod.CuePlayer()
        player.play("error")
        player.play("error")
        assert len(calls) == 2 and calls[0][0] is calls[1][0]
        assert calls[0][1] == 22050
        assert calls[0][0].dtype == np.float32
        assert 0 < np.max(np.abs(calls[0][0])) <= 0.65
        player.shutdown()
        assert stopped == [True] and player._samples == {}

    def test_failed_backends_degrade_to_silence(self, qapp, monkeypatch) -> None:
        import sys
        from types import SimpleNamespace

        import viska.core.sounds as sounds_mod

        monkeypatch.setattr(sounds_mod.sys, "platform", "win32")
        monkeypatch.setitem(
            sys.modules,
            "winsound",
            SimpleNamespace(
                SND_FILENAME=1,
                SND_ASYNC=2,
                SND_NODEFAULT=4,
                PlaySound=lambda *args: (_ for _ in ()).throw(OSError("no device")),
            ),
        )
        monkeypatch.setitem(
            sys.modules,
            "sounddevice",
            SimpleNamespace(play=lambda *args: (_ for _ in ()).throw(OSError("no output"))),
        )
        player = sounds_mod.CuePlayer()
        player.play("start")
        assert player._broken is True
        player.play("stop")  # silent, no repeated error
        player.shutdown()  # no attempted sounddevice.stop after failed play

    def test_recording_cues_are_audible_length(self) -> None:
        from viska.core.sounds import SOUNDS_DIR

        for name in ("start.wav", "stop.wav"):
            with wave.open(str(SOUNDS_DIR / name), "rb") as cue:
                duration = cue.getnframes() / cue.getframerate()
                frames = cue.readframes(cue.getnframes())
                peak = (
                    max(
                        abs(int.from_bytes(frames[i : i + 2], "little", signed=True))
                        for i in range(0, len(frames), 2)
                    )
                    / 32767
                )
                assert 0.35 <= duration <= 0.7
                assert 0.08 <= peak <= 0.25

    def test_shutdown_clears_and_blocks_new_effects(self, qapp) -> None:
        from viska.core.sounds import CuePlayer

        player = CuePlayer()
        player.shutdown()
        assert player._samples == {}
        assert player._broken is True
        player.play("start")
        assert player._samples == {}

    def test_dictation_shutdown_kills_the_cues(self, qapp, tmp_path) -> None:
        from viska.core.dictation import DictationService
        from viska.core.settings import SettingsService
        from viska.core.state import AppController

        svc = DictationService(AppController(), SettingsService(tmp_path / "c.json"))
        svc.shutdown()
        assert svc._cues._broken is True


class TestSelfInjectionGuard:
    """Dictating in-app doubled the text: editor append + ladder typing."""

    def make_router(self, qapp, tmp_path):
        from test_inject import FakeInjector

        from viska.core.inject.base import InjectionLadder
        from viska.core.inject.router import OutputRouter

        settings = SettingsService(tmp_path / "config.json")
        settings.outputMode = "type"
        rung = FakeInjector("rung")
        ladder = InjectionLadder([rung], reprobe_cooldown=0)
        ladder.probe_all()
        return settings, rung, OutputRouter(settings, ladder)

    def test_own_window_focused_skips_typing(self, qapp, tmp_path) -> None:
        settings, rung, router = self.make_router(qapp, tmp_path)
        router.own_window_active = lambda: True
        router.deliver("hej")
        assert rung.calls == []  # the in-app editor already has the text

    def test_other_window_focused_still_types(self, qapp, tmp_path) -> None:
        settings, rung, router = self.make_router(qapp, tmp_path)
        router.own_window_active = lambda: False
        router.deliver("hej")
        assert rung.calls == ["hej"]

    def test_clipboard_part_of_both_still_copies(self, qapp, tmp_path) -> None:
        from PySide6.QtGui import QGuiApplication

        settings, rung, router = self.make_router(qapp, tmp_path)
        settings.outputMode = "both"
        router.own_window_active = lambda: True
        router.deliver("hej kopiera")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "hej kopiera"


class TestDownloadIndicatorFromState:
    """The bar must appear on click, not when the first progress lands."""

    def test_queued_state_marks_row_downloading(self, qapp, tmp_path, monkeypatch) -> None:
        from test_downloader import make_model

        import viska.core.models.controller as controller_mod
        from viska.core.models.controller import ModelsController
        from viska.core.models.downloader import DownloadManager

        fake = make_model("https://example.org/m.bin", model_id="m")

        class FakeCatalog:
            models = (fake,)

            def by_id(self, mid):
                return fake

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        for state in ("queued", "downloading", "verifying"):
            controller._on_state("m", state, "")
            assert controller._get_rows()[0]["downloading"] is True, state
        controller._on_state("m", "done", "")
        assert controller._get_rows()[0]["downloading"] is False
        manager.shutdown()

    def test_recommended_sorts_first_in_group(self, qapp, tmp_path) -> None:
        from viska.core.models.controller import ModelsController
        from viska.core.models.downloader import DownloadManager

        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        sv_rows = [r for r in controller._get_rows() if r["group"] == "sv"]
        assert sv_rows[0]["recommended"] is True
        manager.shutdown()


class TestHotkeySettingsRebuild:
    """Combo edits in Settings must reach the backends on restart."""

    def test_hotkey_properties_persist(self, qapp, tmp_path) -> None:
        s = SettingsService(tmp_path / "config.json")
        s.hotkeyToggle = "ctrl+alt+x"
        s.hotkeyPtt = "ctrl+space"
        s.evdevModifier = "alt"
        s2 = SettingsService(tmp_path / "config.json")
        assert s2.hotkey_toggle_value() == "ctrl+alt+x"
        assert s2.hotkey_ptt_value() == "ctrl+space"
        assert s2.evdev_modifier_value() == "alt"

    def test_evdev_modifier_validated(self, qapp, tmp_path) -> None:
        s = SettingsService(tmp_path / "config.json")
        s.evdevModifier = "banana"
        assert s.evdev_modifier_value() == "ctrl"

    def test_restart_rebuilds_default_backends_with_new_combos(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        from viska.core.hotkeys.x11 import parse_combo

        monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "linux")
        s = SettingsService(tmp_path / "config.json")
        manager = HotkeyManager(s)  # default ladder
        s.hotkeyToggle = "ctrl+alt+x"
        manager.restart()  # never raises on macOS; rebuilds backends
        x11 = next(b for b in manager.backends if b.id == "x11")
        assert x11._toggle == parse_combo("ctrl+alt+x")
        manager.stop()


class TestEvdevDeviceSync:
    """Round 7: the fd-keyed rescan re-opened every device each pass and
    leaked descriptors until pipe2() failed and EGL aborted (field
    coredump). _sync_devices must open only NEW paths and close vanished
    ones."""

    def _harness(self):
        from viska.core.hotkeys.evdev import _sync_devices

        opened: list[str] = []
        closed: list[str] = []
        devices: dict[str, str] = {}

        def open_fn(path: str):
            opened.append(path)
            return f"dev:{path}"

        def close_fn(path: str) -> None:
            closed.append(path)
            devices.pop(path, None)

        return _sync_devices, devices, opened, closed, open_fn, close_fn

    def test_rescan_does_not_reopen_known_devices(self) -> None:
        sync, devices, opened, closed, open_fn, close_fn = self._harness()
        paths = ["/dev/input/event0", "/dev/input/event1"]
        sync(devices, lambda: paths, open_fn, close_fn)
        assert sorted(devices) == paths
        for _ in range(50):  # 50 rescans = 100 leaked fds before the fix
            sync(devices, lambda: paths, open_fn, close_fn)
        assert len(opened) == 2
        assert closed == []

    def test_unplugged_device_is_closed(self) -> None:
        sync, devices, opened, closed, open_fn, close_fn = self._harness()
        sync(devices, lambda: ["/dev/input/event0", "/dev/input/event1"], open_fn, close_fn)
        sync(devices, lambda: ["/dev/input/event0"], open_fn, close_fn)
        assert closed == ["/dev/input/event1"]
        assert list(devices) == ["/dev/input/event0"]

    def test_hotplug_opens_only_the_new_device(self) -> None:
        sync, devices, opened, closed, open_fn, close_fn = self._harness()
        sync(devices, lambda: ["/dev/input/event0"], open_fn, close_fn)
        sync(devices, lambda: ["/dev/input/event0", "/dev/input/event2"], open_fn, close_fn)
        assert opened == ["/dev/input/event0", "/dev/input/event2"]

    def test_failed_open_is_not_registered(self) -> None:
        sync, devices, opened, closed, open_fn, close_fn = self._harness()
        sync(devices, lambda: ["/dev/input/event0"], lambda p: None, close_fn)
        assert devices == {}


class TestTrayRecordingColors:
    """Round 8: transcribing is visible again without pulsing the mic badge."""

    def test_transcribing_is_amber_not_idle(self) -> None:
        from viska.core.state import AppState
        from viska.tray import _STATE_COLORS

        assert _STATE_COLORS[AppState.TRANSCRIBING] == "#f9a825"
        assert _STATE_COLORS[AppState.TRANSCRIBING] != _STATE_COLORS[AppState.IDLE]

    def test_recording_badge_has_a_persistent_dot_and_distinct_silhouette(self, qapp):
        from viska.core.state import AppState
        from viska.tray import make_tray_icon

        idle = make_tray_icon(AppState.IDLE, "SV").pixmap(64).toImage()
        assert idle.pixelColor(8, 8).alpha() == 0
        for pulse in (False, True):
            live = make_tray_icon(AppState.LISTENING, "SV", pulse=pulse).pixmap(64).toImage()
            assert live.pixelColor(8, 8).alpha() == 255
            assert live.pixelColor(32, 16).name() == "#ffffff"
            assert live.pixelColor(32, 7).name() == ("#ce0061" if pulse else "#ffffff")
            other = make_tray_icon(AppState.LISTENING, "EN", pulse=pulse).pixmap(64).toImage()
            assert live.copy(0, 28, 64, 36) != other.copy(0, 28, 64, 36)

    def test_pulse_runs_only_while_listening(self, qapp) -> None:
        from viska.core.state import AppController
        from viska.tray import TrayIcon

        controller = AppController()
        tray = TrayIcon(controller)
        assert not tray._pulse_timer.isActive()
        controller.startListening()
        assert tray._pulse_timer.isActive()
        tray._pulse_tick()  # flips shade without touching state
        controller.startTranscribing()
        assert not tray._pulse_timer.isActive()


class TestProofreadModelSplit:
    """Round 7: one shared model field meant a cloud model name silently
    broke the local Ollama button. The settings are now separate."""

    def test_local_and_cloud_models_route_separately(self, qapp, tmp_path) -> None:
        from viska.core.proofread.controller import ProofreadController

        settings = SettingsService(tmp_path / "config.json")
        settings.proofreadLocalModel = "llama3.2"
        settings.proofreadModel = "deepseek/deepseek-v4-flash"
        controller = ProofreadController(settings)
        assert controller._build_provider("ollama").model == "llama3.2"

    def test_local_default_survives_cloud_model_setting(self, qapp, tmp_path) -> None:
        from viska.core.proofread.controller import ProofreadController

        settings = SettingsService(tmp_path / "config.json")
        settings.proofreadModel = "deepseek/deepseek-v4-flash"  # cloud only
        controller = ProofreadController(settings)
        provider = controller._build_provider("ollama")
        assert "deepseek" not in provider.model

    def test_local_model_persists(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        SettingsService(path).proofreadLocalModel = "  qwen3  "
        assert SettingsService(path).proofreadLocalModel == "qwen3"


class TestDialogsOpenCleanly:
    """Round 7: settings dialog was clipped, unmovable and unscrollable.
    Opening every ViskaDialog offscreen catches binding loops and layout
    errors in the new scroll/drag chrome."""

    def test_all_dialogs_open_and_close(self, qapp, tmp_path) -> None:
        from test_app_shell import make_shell

        shell = make_shell(qapp, tmp_path)
        window = shell.window
        assert window is not None
        for name in (
            "settingsDialog",
            "systemDialog",
            "modelsDialog",
            "micDialog",
            "evdevConsent",
            "welcomeDialog",
            "helpDialog",
            "aboutDialog",
        ):
            dialog = window.findChild(QObject, name)
            if dialog is None:
                continue
            dialog.open()
            qapp.processEvents()
            assert dialog.property("visible") is True
            if name in ("settingsDialog", "modelsDialog"):
                screen_height = qapp.primaryScreen().availableGeometry().height()
                assert dialog.property("height") <= screen_height
            else:
                assert dialog.property("height") <= window.height()
            dialog.close()
            qapp.processEvents()


class TestReplacementEditor:
    """The Settings replacement rows save on leaving a field; drafts wait for content."""

    def test_rows_add_edit_and_remove(self, qapp, tmp_path) -> None:
        from PySide6.QtCore import Q_ARG, QMetaObject
        from test_app_shell import make_shell

        shell = make_shell(qapp, tmp_path)
        settings = shell.settings
        settings.addReplacement("viska", "Viska")
        window = shell.window
        assert window is not None
        dialog = window.findChild(QObject, "settingsDialog")
        dialog.open()
        qapp.processEvents()

        def call(name, *args):
            QMetaObject.invokeMethod(dialog, name, *[Q_ARG("QVariant", value) for value in args])
            qapp.processEvents()

        call("addReplacementRow")
        call("addReplacementRow")  # a second click reuses the empty draft
        call("commitReplacement", 1, "  ", "ignored")
        assert settings.replacements == [{"from": "viska", "to": "Viska"}]
        call("commitReplacement", 1, "kub", "Kubernetes")
        assert settings.replacements[1] == {"from": "kub", "to": "Kubernetes"}
        call("commitReplacement", 0, "viska", "VISKA")
        assert settings.replacements[0] == {"from": "viska", "to": "VISKA"}
        call("removeReplacementRow", 0)
        assert settings.replacements == [{"from": "kub", "to": "Kubernetes"}]
        dialog.close()

    def test_tab_from_heard_as_keeps_one_row(self, qapp, tmp_path) -> None:
        """Leaving "Heard as" with Tab saves the row without duplicating it."""
        from PySide6.QtCore import Q_ARG, QMetaObject
        from test_app_shell import make_shell

        shell = make_shell(qapp, tmp_path)
        settings = shell.settings
        window = shell.window
        assert window is not None
        dialog = window.findChild(QObject, "settingsDialog")
        dialog.open()
        qapp.processEvents()
        repeater = window.findChild(QObject, "replacementRepeater")

        def call(name, *args):
            QMetaObject.invokeMethod(dialog, name, *[Q_ARG("QVariant", value) for value in args])
            qapp.processEvents()

        call("addReplacementRow")
        call("commitReplacement", 0, "gpt", "")  # Tab out of "Heard as"
        assert repeater.property("count") == 1
        assert settings.replacements == [{"from": "gpt", "to": ""}]
        call("commitReplacement", 0, "gpt", "GPT")  # then "Write as" is left
        assert repeater.property("count") == 1
        assert settings.replacements == [{"from": "gpt", "to": "GPT"}]
        call("addReplacementRow")
        assert repeater.property("count") == 2
        dialog.close()
