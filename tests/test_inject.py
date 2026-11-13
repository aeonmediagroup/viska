"""S2-3/S2-4: injection ladder, backends, output router."""

import sys

import pytest
from PySide6.QtGui import QGuiApplication

import viska.core.inject.backends as backends_mod
import viska.core.inject.router as router_mod
from viska.core.inject.backends import (
    ClipboardBackend,
    IBusBackend,
    WtypeBackend,
    XdotoolBackend,
    YdotoolBackend,
    default_ladder_backends,
)
from viska.core.inject.base import InjectionLadder, InjectorBackend
from viska.core.inject.macos import MacOSPasteBackend, _ax_value
from viska.core.inject.router import OutputRouter
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus


class FakeInjector(InjectorBackend):
    def __init__(self, injector_id: str, usable: bool = True, succeed: bool = True) -> None:
        super().__init__()
        self.id = injector_id
        self.name = injector_id
        self.usable = usable
        self.succeed = succeed
        self.calls: list[str] = []

    def probe(self) -> BackendStatus:
        return BackendStatus("ready" if self.usable else "unavailable", "fake")

    def inject(self, text: str) -> bool:
        self.calls.append(text)
        return self.succeed


class TestLadder:
    def test_first_usable_backend_delivers(self, qapp) -> None:
        a = FakeInjector("a", usable=False)
        b = FakeInjector("b")
        ladder = InjectionLadder([a, b], reprobe_cooldown=0)
        ladder.probe_all()
        ok, used = ladder.inject("hej")
        assert ok and used == "b"
        assert a.calls == [] and b.calls == ["hej"]

    def test_runtime_failure_falls_through_and_demotes(self, qapp) -> None:
        flaky = FakeInjector("flaky", succeed=False)
        solid = FakeInjector("solid")
        ladder = InjectionLadder([flaky, solid], reprobe_cooldown=1e9)
        ladder.probe_all()
        ok, used = ladder.inject("hej")
        assert ok and used == "solid"
        assert flaky.status.state == "unavailable"

    def test_upward_recovery_after_cooldown(self, qapp) -> None:
        top = FakeInjector("top", usable=False)
        bottom = FakeInjector("bottom")
        ladder = InjectionLadder([top, bottom], reprobe_cooldown=0)
        ladder.probe_all()
        assert ladder.inject("x") == (True, "bottom")
        top.usable = True  # daemon came back
        assert ladder.inject("y") == (True, "top")

    def test_total_failure_returns_false(self, qapp) -> None:
        ladder = InjectionLadder([FakeInjector("a", usable=False)], reprobe_cooldown=0)
        ladder.probe_all()
        # the re-probe keeps it unusable
        assert ladder.inject("x") == (False, "")

    def test_adapter_exception_reaches_fallback_without_logging_text(self, qapp, caplog):
        class Broken(FakeInjector):
            def inject(self, text):
                raise RuntimeError(text)

        fallback = FakeInjector("safe-fallback")
        ladder = InjectionLadder([Broken("broken"), fallback])
        assert ladder.inject("private dictated words", clipboard_prepared=True) == (
            True, "safe-fallback"
        )
        assert fallback.calls == ["private dictated words"]
        assert "private dictated words" not in caplog.text
        assert "RuntimeError" in caplog.text


class TestBackends:
    def test_probes_never_raise_here(self, qapp) -> None:
        for backend in (YdotoolBackend(), IBusBackend(), WtypeBackend(), XdotoolBackend()):
            assert isinstance(backend.probe(), BackendStatus)

    def test_clipboard_rung_copies_and_notifies(self, qapp) -> None:
        received = []
        backend = ClipboardBackend(notify=lambda t, b: received.append((t, b)))
        assert backend.probe().usable
        assert backend.inject("hej världen")
        assert QGuiApplication.clipboard().text() == "hej världen"
        shortcut = "Command+V" if sys.platform == "darwin" else "Ctrl+V"
        assert received and shortcut in received[0][1]

    def test_clipboard_fallback_mentions_the_terminal_paste_chord(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr(backends_mod.sys, "platform", "linux")

        assert "Ctrl+Shift+V" in ClipboardBackend._tr_body()

    def test_default_ladder_ends_with_clipboard(self, qapp) -> None:
        rungs = default_ladder_backends()
        assert rungs[-1].id == "clipboard"

    def test_macos_ladder_uses_accessibility_then_clipboard(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.inject.backends.sys.platform", "darwin")
        assert [backend.id for backend in default_ladder_backends()] == ["macos-paste", "clipboard"]

    def test_ydotool_always_pastes_via_clipboard(self, qapp, monkeypatch) -> None:
        """`ydotool type` assumes US layout: "I'm" → "Iäm", "?" → "_" on a
        Swedish keyboard. Every delivery must go clipboard + Ctrl+V."""
        commands = []
        monkeypatch.setattr(
            backends_mod,
            "prepare_clipboard_for_paste",
            lambda text: backends_mod.set_clipboard(text),
        )
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)
        backend = YdotoolBackend()
        for text in ("hello world?", "I'm here", "räksmörgås"):
            commands.clear()
            assert backend.inject(text)
            assert QGuiApplication.clipboard().text() == text
            assert commands[0][:2] == ["ydotool", "key"]
            assert not any(c[:2] == ["ydotool", "type"] for c in commands)

    def test_ydotool_never_pastes_when_clipboard_commit_times_out(
        self, qapp, monkeypatch
    ) -> None:
        commands = []
        monkeypatch.setattr(backends_mod, "prepare_clipboard_for_paste", lambda _text: False)
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)

        assert not YdotoolBackend().inject("new transcript")
        assert commands == []

    def test_wl_clipboard_round_trip_replaces_old_text_with_exact_multiline_utf8(
        self, monkeypatch
    ) -> None:
        old = b"old clipboard"
        text = "ny rad 1\nny rad 2 — r\u00e4ksm\u00f6rg\u00e5s\n"
        encoded = text.encode("utf-8")
        commands: list[tuple[list[str], bytes | None, bool]] = []

        monkeypatch.setattr(
            backends_mod.shutil,
            "which",
            lambda name: {"wl-copy": "/usr/bin/wl-copy", "wl-paste": "/usr/bin/wl-paste"}.get(name),
        )

        def run(
            cmd: list[str], *, input_bytes: bytes | None = None, capture_stdout: bool = False
        ) -> tuple[bool, bytes]:
            commands.append((cmd, input_bytes, capture_stdout))
            if cmd[0].endswith("wl-copy"):
                return True, b""
            assert old != encoded
            return True, encoded

        monkeypatch.setattr(backends_mod, "_run_clipboard_command", run)

        assert backends_mod._publish_wl_clipboard(text) is True
        assert commands == [
            (
                ["/usr/bin/wl-copy", "--type", "text/plain;charset=utf-8"],
                encoded,
                False,
            ),
            (
                ["/usr/bin/wl-paste", "--no-newline", "--type", "text/plain;charset=utf-8"],
                None,
                True,
            ),
        ]

    def test_wl_clipboard_rejects_a_readback_of_the_previous_selection(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            backends_mod.shutil,
            "which",
            lambda name: {"wl-copy": "/usr/bin/wl-copy", "wl-paste": "/usr/bin/wl-paste"}.get(name),
        )

        def run(
            cmd: list[str], *, input_bytes: bytes | None = None, capture_stdout: bool = False
        ) -> tuple[bool, bytes]:
            if cmd[0].endswith("wl-copy"):
                return True, b""
            return True, b"old clipboard"

        monkeypatch.setattr(backends_mod, "_run_clipboard_command", run)

        assert backends_mod._publish_wl_clipboard("new transcript") is False

    def test_wl_copy_discards_child_output_but_wl_paste_captures_readback(
        self, monkeypatch
    ) -> None:
        calls: list[dict[str, object]] = []

        class Result:
            returncode = 0
            stdout = b"readback"

        def run(cmd: list[str], **kwargs: object) -> Result:
            calls.append({"cmd": cmd, **kwargs})
            return Result()

        monkeypatch.setattr(backends_mod.subprocess, "run", run)

        assert backends_mod._run_clipboard_command(
            ["wl-copy"], input_bytes=b"text", capture_stdout=False
        ) == (True, b"")
        assert backends_mod._run_clipboard_command(
            ["wl-paste"], capture_stdout=True
        ) == (True, b"readback")
        assert calls[0]["stdout"] is backends_mod.subprocess.DEVNULL
        assert calls[0]["stderr"] is backends_mod.subprocess.DEVNULL
        assert calls[0]["timeout"] == backends_mod._CLIPBOARD_COMMAND_TIMEOUT_S
        assert calls[1]["stdout"] is backends_mod.subprocess.PIPE

    def test_clipboard_subprocess_timeout_fails_closed(self, monkeypatch) -> None:
        def timeout(*_args: object, **_kwargs: object) -> None:
            raise backends_mod.subprocess.TimeoutExpired("wl-paste", 0.5)

        monkeypatch.setattr(backends_mod.subprocess, "run", timeout)

        assert backends_mod._run_clipboard_command(["wl-paste"], capture_stdout=True) == (
            False,
            b"",
        )

    def test_wayland_preparation_fails_closed_when_external_readback_times_out(
        self, qapp, monkeypatch
    ) -> None:
        QGuiApplication.clipboard().setText("previous clipboard")
        monkeypatch.setattr(backends_mod.sys, "platform", "linux")
        monkeypatch.setattr(backends_mod, "session_type", lambda: "wayland")
        monkeypatch.setattr(backends_mod, "_publish_wl_clipboard", lambda _text: False)
        monkeypatch.setattr(backends_mod, "_wait_for_clipboard_commit", lambda *_args: True)

        assert not backends_mod.prepare_clipboard_for_paste("new transcript")
        # No queued Qt ownership change may compete with the next external
        # publication attempt. The router explicitly reports this failure.
        assert QGuiApplication.clipboard().text() == "previous clipboard"

    def test_wayland_preparation_rejects_qt_only_without_external_owner(
        self, qapp, monkeypatch
    ) -> None:
        QGuiApplication.clipboard().setText("previous clipboard")
        monkeypatch.setattr(backends_mod.sys, "platform", "linux")
        monkeypatch.setattr(backends_mod, "session_type", lambda: "wayland")
        monkeypatch.setattr(backends_mod, "_publish_wl_clipboard", lambda _text: None)
        monkeypatch.setattr(backends_mod, "_wait_for_clipboard_commit", lambda *_args: True)

        assert not backends_mod.prepare_clipboard_for_paste("Qt fallback")
        assert QGuiApplication.clipboard().text() == "previous clipboard"

    def test_clipboard_backend_uses_wayland_preparation(self, qapp, monkeypatch) -> None:
        calls: list[str] = []
        monkeypatch.setattr(backends_mod.sys, "platform", "linux")
        monkeypatch.setattr(backends_mod, "session_type", lambda: "wayland")
        monkeypatch.setattr(
            backends_mod,
            "prepare_clipboard_for_paste",
            lambda text: calls.append(text) or True,
        )

        assert ClipboardBackend().inject("clipboard only")
        assert calls == ["clipboard only"]

    def test_clipboard_backend_reports_unverified_qt_fallback_on_wayland(
        self, qapp, monkeypatch
    ) -> None:
        monkeypatch.setattr(backends_mod.sys, "platform", "linux")
        monkeypatch.setattr(backends_mod, "session_type", lambda: "wayland")
        monkeypatch.setattr(backends_mod.shutil, "which", lambda _name: None)

        status = ClipboardBackend().probe()

        assert status.state == "degraded"
        assert "wl-clipboard" in status.fix_hint

    def test_wtype_is_not_offered_on_kde_wayland(self, qapp, monkeypatch) -> None:
        """KWin lacks wtype's virtual-keyboard protocol and may still exit 0."""
        monkeypatch.setattr(backends_mod, "session_type", lambda: "wayland")
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")

        status = WtypeBackend().probe()

        assert not status.usable
        assert "KWin" in status.detail

    def test_delayed_wayland_clipboard_must_be_stable_before_paste(self) -> None:
        class DelayedClipboard:
            def __init__(self) -> None:
                self.reads = 0

            def text(self) -> str:
                self.reads += 1
                return "old clipboard" if self.reads < 3 else "new transcript"

        class Clock:
            def __init__(self) -> None:
                self.now = -0.02

            def __call__(self) -> float:
                self.now += 0.02
                return self.now

        pumps = []
        clipboard = DelayedClipboard()
        assert backends_mod._wait_for_clipboard_commit(
            clipboard,
            "new transcript",
            timeout_s=0.30,
            stable_s=0.06,
            poll_s=0.0,
            clock=Clock(),
            sleep=lambda _seconds: None,
            process_events=lambda: pumps.append("pump"),
        )
        assert clipboard.reads >= 6
        assert len(pumps) == clipboard.reads

    def test_ydotool_probe_reports_missing_daemon(self, qapp, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(backends_mod.shutil, "which", lambda _: "/usr/bin/ydotool")
        backend = YdotoolBackend()
        monkeypatch.setattr(backend, "socket_path", lambda: tmp_path / "nope")
        status = backend.probe()
        assert not status.usable
        assert "ydotoold" in status.detail
        (tmp_path / "sock").touch()
        monkeypatch.setattr(backend, "socket_path", lambda: tmp_path / "sock")
        assert backend.probe().usable


@pytest.fixture
def router_env(qapp, tmp_path):
    settings = SettingsService(tmp_path / "config.json")
    rung = FakeInjector("rung")
    ladder = InjectionLadder([rung], reprobe_cooldown=0)
    ladder.probe_all()
    notes = []
    router = OutputRouter(settings, ladder, notify=lambda t, b: notes.append((t, b)))
    return settings, rung, router, notes


class TestRouter:
    def test_type_mode_uses_ladder(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        router.deliver("hej")
        assert rung.calls == ["hej"]

    def test_clipboard_mode_copies_only(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "clipboard"
        router.deliver("hej")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "hej"

    def test_both_mode_does_both(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "both"
        router.deliver("hej")
        assert rung.calls == ["hej"]
        assert QGuiApplication.clipboard().text() == "hej"

    def test_macos_self_focused_type_mode_still_copies(self, router_env, monkeypatch) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        router.own_window_active = lambda: True
        monkeypatch.setattr("viska.core.inject.router.sys.platform", "darwin")
        router.deliver("hej från Viska")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "hej från Viska"

    def test_macos_self_focused_both_mode_emits_clipboard_once(
        self, router_env, monkeypatch
    ) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "both"
        router.own_window_active = lambda: True
        monkeypatch.setattr("viska.core.inject.router.sys.platform", "darwin")
        deliveries = []
        router.delivered.connect(lambda mode, backend: deliveries.append((mode, backend)))
        router.deliver("hej från Viska")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "hej från Viska"
        assert deliveries == [("clipboard", ""), ("in-app", "")]

    def test_macos_auto_paste_requires_explicit_opt_in(self, router_env, monkeypatch) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        rung.id = "macos-paste"
        monkeypatch.setattr("viska.core.inject.router.sys.platform", "darwin")
        router.deliver("clipboard only")
        assert rung.calls == []
        settings.autoPaste = True
        router.deliver("paste this")
        assert rung.calls == ["paste this"]

    def test_in_app_mode_does_nothing_extra(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "in_app"
        QGuiApplication.clipboard().setText("untouched")
        router.deliver("hej")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "untouched"

    def test_captured_external_delivery_never_emits_editor_text(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        editor_texts = []
        router.editorReady.connect(editor_texts.append)
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        result = router.deliverFinal("latest external segment", context=context)

        assert result.external is True
        assert result.append_to_editor is False
        assert rung.calls == ["latest external segment"]
        assert editor_texts == []

    def test_external_type_always_publishes_clipboard_before_ladder(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        QGuiApplication.clipboard().setText("old clipboard")
        observed_clipboards: list[str] = []

        def inject(text: str) -> bool:
            observed_clipboards.append(QGuiApplication.clipboard().text())
            rung.calls.append(text)
            return True

        rung.inject = inject  # type: ignore[method-assign]
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        router.deliverFinal("new external transcript", context=context)

        assert observed_clipboards == ["new external transcript"]
        assert rung.calls == ["new external transcript"]
        assert QGuiApplication.clipboard().text() == "new external transcript"

    def test_wayland_external_delivery_verifies_clipboard_before_injection(
        self, router_env, monkeypatch
    ) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        events: list[tuple[str, str]] = []
        monkeypatch.setattr(router_mod.sys, "platform", "linux")
        monkeypatch.setattr(router_mod, "session_type", lambda: "wayland")
        monkeypatch.setattr(
            router_mod,
            "prepare_clipboard_for_paste",
            lambda text: events.append(("clipboard", text)) or True,
        )

        def inject(text: str) -> bool:
            events.append(("inject", text))
            return True

        rung.inject = inject  # type: ignore[method-assign]
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        router.deliverFinal("verified transcript", context=context)

        assert events == [
            ("clipboard", "verified transcript"),
            ("inject", "verified transcript"),
        ]

    def test_wayland_commit_timeout_never_injects_or_claims_clipboard_ready(
        self, router_env, monkeypatch
    ) -> None:
        settings, rung, router, notes = router_env
        settings.outputMode = "type"
        monkeypatch.setattr(router_mod.sys, "platform", "linux")
        monkeypatch.setattr(router_mod, "session_type", lambda: "wayland")
        attempts: list[str] = []
        monkeypatch.setattr(
            router_mod,
            "prepare_clipboard_for_paste",
            lambda text: attempts.append(text) or False,
        )
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        result = router.deliverFinal("cannot verify", context=context)

        assert result.fallback is True
        assert rung.calls == []
        # One initial publication and one verified fallback retry; neither is
        # presented to the user as paste-ready if KWin never commits it.
        assert attempts == ["cannot verify", "cannot verify"]
        assert not result.clipboard_ready
        assert notes and notes[0][0] == "Could not update the system clipboard."
        assert "Text copied" not in str(notes)

    def test_wayland_retry_success_continues_to_injection(self, router_env, monkeypatch):
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        outcomes = iter([False, True])
        monkeypatch.setattr(router, "_prepare_external_clipboard", lambda text: next(outcomes))
        router.own_window_active = lambda: False

        result = router.deliverFinal(
            "recovered publication", context=router.captureExternalTarget()
        )

        assert rung.calls == ["recovered publication"]
        assert not result.fallback

    @pytest.mark.parametrize("injects", [True, False])
    def test_prepared_selection_survives_entire_ladder(self, router_env, monkeypatch, injects):
        settings, _, router, notes = router_env
        settings.outputMode = "type"
        ydotool = YdotoolBackend()
        fallback = ClipboardBackend(notify=lambda t, b: notes.append((t, b)))
        ydotool.status = BackendStatus("ready", "fake daemon")
        fallback.status = BackendStatus("ready", "fake clipboard")
        router._ladder = InjectionLadder([ydotool, fallback])
        publications = []
        monkeypatch.setattr(
            router, "_prepare_external_clipboard",
            lambda text: publications.append(text) or True,
        )
        # Once published, no rung may change ownership again. Simulate an
        # unavailable helper on a second publication (the original regression).
        monkeypatch.setattr(backends_mod, "prepare_clipboard_for_paste", lambda text: False)
        monkeypatch.setattr(backends_mod, "set_clipboard", lambda text: False)
        commands = []
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or injects)
        router.own_window_active = lambda: False

        result = router.deliverFinal("latest exact text", context=router.captureExternalTarget())

        assert publications == ["latest exact text"]
        assert len(commands) == 1
        assert result.fallback is not injects
        assert result.backend_id == ("ydotool" if injects else "clipboard")

    def test_wayland_typing_failure_keeps_the_verified_clipboard_selection(
        self, router_env, monkeypatch
    ) -> None:
        settings, rung, router, notes = router_env
        settings.outputMode = "type"
        rung.succeed = False
        monkeypatch.setattr(router_mod.sys, "platform", "linux")
        monkeypatch.setattr(router_mod, "session_type", lambda: "wayland")
        publications: list[str] = []
        monkeypatch.setattr(
            router_mod,
            "prepare_clipboard_for_paste",
            lambda text: publications.append(text) or True,
        )
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        result = router.deliverFinal("keep verified selection", context=context)

        assert result.fallback is True
        assert publications == ["keep verified selection"]
        assert notes and "Ctrl+Shift+V" in notes[0][1]

    def test_captured_in_app_delivery_appends_once_without_injecting(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        editor_texts = []
        router.editorReady.connect(editor_texts.append)
        router.own_window_active = lambda: True
        context = router.captureExternalTarget()
        # The user can switch away while transcription runs.  The destination
        # remains Viska because that was the focus at recording stop.
        router.own_window_active = lambda: False

        result = router.deliverFinal("in app segment", context=context)

        assert result.append_to_editor is True
        assert rung.calls == []
        assert editor_texts == ["in app segment"]

    def test_external_target_that_returns_to_viska_falls_back_without_editor(
        self, router_env
    ) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        editor_texts = []
        router.editorReady.connect(editor_texts.append)
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()
        # Do not inject an external transcript into Viska if it was focused
        # again while an asynchronous finalization step was running.
        router.own_window_active = lambda: True

        result = router.deliverFinal("new transcript", context=context)

        assert result.external is True
        assert result.fallback is True
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "new transcript"
        assert editor_texts == []

    def test_in_app_mode_appends_even_for_an_external_capture(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "in_app"
        editor_texts = []
        router.editorReady.connect(editor_texts.append)
        router.own_window_active = lambda: False
        context = router.captureExternalTarget()

        assert router.deliverFinal("only in Viska", context=context).append_to_editor
        assert rung.calls == []
        assert editor_texts == ["only in Viska"]

    def test_explicit_context_survives_a_later_capture(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        editor_texts = []
        router.editorReady.connect(editor_texts.append)
        router.own_window_active = lambda: False
        first = router.captureExternalTarget()
        router.own_window_active = lambda: True
        second = router.captureExternalTarget()

        router.own_window_active = lambda: False
        router.deliverFinal("first external", context=first)
        router.deliverFinal("second in app", context=second)

        assert rung.calls == ["first external"]
        assert editor_texts == ["second in app"]

    def test_failed_type_falls_back_to_clipboard_with_note(self, router_env) -> None:
        settings, rung, router, notes = router_env
        settings.outputMode = "type"
        rung.usable = False
        rung.succeed = False
        router.deliver("hej")
        assert QGuiApplication.clipboard().text() == "hej"
        assert notes and "Ctrl+V" in notes[0][1]

    def test_empty_text_ignored(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "type"
        router.deliver("")
        assert rung.calls == []


class TestMacOSPasteBackend:
    def test_target_snapshot_can_be_detached_and_restored(self) -> None:
        backend = MacOSPasteBackend()
        target = ("com.example.target", 42)
        backend._target = target

        assert backend.take_target() == target
        assert backend._target is None
        backend.set_target(target)
        assert backend._target == target

    def test_ax_value_uses_pyobjc_error_value_return_tuple(self) -> None:
        class FakeApplicationServices:
            @staticmethod
            def AXUIElementCopyAttributeValue(element, attribute, out):
                assert (element, attribute, out) == ("element", "attribute", None)
                return 0, "value"

        assert _ax_value(FakeApplicationServices, "element", "attribute") == "value"

    def test_ax_value_rejects_application_services_error(self) -> None:
        class FakeApplicationServices:
            @staticmethod
            def AXUIElementCopyAttributeValue(element, attribute, out):
                return -25204, None

        with pytest.raises(RuntimeError, match="-25204"):
            _ax_value(FakeApplicationServices, "element", "attribute")

    def test_permission_denial_is_reported(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.inject.macos.sys.platform", "darwin")
        monkeypatch.setattr(
            "viska.core.inject.macos._load_quartz",
            lambda: type(
                "Quartz", (), {"CGPreflightPostEventAccess": staticmethod(lambda: False)}
            )(),
        )
        status = MacOSPasteBackend().probe()
        assert not status.usable
        assert "Accessibility" in status.detail

    def test_focus_mismatch_refuses_paste(self, qapp, monkeypatch) -> None:
        backend = MacOSPasteBackend()
        targets = iter([("com.example.one", 1), ("com.example.two", 2)])
        monkeypatch.setattr(backend, "_frontmost_target", lambda: next(targets))
        backend.capture_target()
        assert not backend.inject("do not paste")

    def test_self_focus_and_secure_field_refuse_paste(self, qapp, monkeypatch) -> None:
        backend = MacOSPasteBackend(own_window_active=lambda: True)
        backend._target = ("com.example.target", 1)
        assert not backend.inject("do not paste")
        backend = MacOSPasteBackend()
        target = ("com.example.target", 1)
        backend._target = target
        monkeypatch.setattr(backend, "_frontmost_target", lambda: target)
        monkeypatch.setattr(backend, "_secure_field_focused", lambda: True)
        assert not backend.inject("do not paste")

    def test_runtime_failure_keeps_clipboard_copy(self, qapp, monkeypatch) -> None:
        backend = MacOSPasteBackend()
        backend._target = ("com.example.target", 1)
        monkeypatch.setattr(backend, "_frontmost_target", lambda: backend._target)
        monkeypatch.setattr(backend, "_secure_field_focused", lambda: False)
        monkeypatch.setattr("viska.core.inject.macos.set_clipboard", lambda text: True)
        def broken_quartz():
            raise RuntimeError()

        monkeypatch.setattr("viska.core.inject.macos._load_quartz", broken_quartz)
        assert not backend.inject("copied first")
        assert not backend.should_demote_on_failure()

    def test_auto_paste_copies_before_posting_command_v(self, qapp, monkeypatch) -> None:
        events: list[str] = []

        class FakeQuartz:
            kCGEventFlagMaskCommand = 1
            kCGHIDEventTap = 2

            @staticmethod
            def CGEventCreateKeyboardEvent(source, key, pressed):
                events.append("create")
                return object()

            @staticmethod
            def CGEventSetFlags(event, flags):
                events.append("flags")

            @staticmethod
            def CGEventPost(tap, event):
                events.append("post")

        backend = MacOSPasteBackend()
        target = ("com.example.target", 1)
        backend._target = target
        monkeypatch.setattr(backend, "_frontmost_target", lambda: target)
        monkeypatch.setattr(backend, "_own_process_id", lambda: None)
        monkeypatch.setattr(backend, "_secure_field_focused", lambda: False)
        monkeypatch.setattr(
            "viska.core.inject.macos.set_clipboard", lambda text: events.append("clipboard") or True
        )
        monkeypatch.setattr("viska.core.inject.macos._load_quartz", lambda: FakeQuartz)
        assert backend.inject("final text")
        assert events[0] == "clipboard"
        assert backend._target is None


class TestMultilineTyping:
    """A typed newline is Enter; multi-line text must be pasted, never typed."""

    @pytest.mark.parametrize(
        ("backend_cls", "typed", "paste"),
        [
            (XdotoolBackend, "type", ["xdotool", "key", "--clearmodifiers", "ctrl+v"]),
            (WtypeBackend, "--", ["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"]),
        ],
    )
    def test_multiline_pastes_and_single_line_types(
        self, qapp, monkeypatch, backend_cls, typed, paste
    ) -> None:
        commands: list[list[str]] = []
        prepared: list[str] = []
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)
        monkeypatch.setattr(
            backends_mod, "prepare_clipboard_for_paste", lambda t: prepared.append(t) or True
        )
        assert backend_cls().inject("Hej Anna\n\nVi ses")
        assert commands == [paste]
        assert prepared == ["Hej Anna\n\nVi ses"]
        commands.clear()
        assert backend_cls().inject("en rad")
        assert commands[0][0] == paste[0] and typed in commands[0]
        assert commands[0][-1] == "en rad"
        assert prepared == ["Hej Anna\n\nVi ses"]

    @pytest.mark.parametrize("backend_cls", [XdotoolBackend, WtypeBackend])
    def test_failed_clipboard_falls_through_without_typing(
        self, qapp, monkeypatch, backend_cls
    ) -> None:
        commands: list[list[str]] = []
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)
        monkeypatch.setattr(backends_mod, "prepare_clipboard_for_paste", lambda _t: False)
        assert not backend_cls().inject("a\nb")
        assert commands == []


def test_voice_submit_only_on_successful_external_type(router_env, monkeypatch) -> None:
    from viska.core.inject.router import DeliveryContext

    settings, rung, router, _ = router_env
    enters = []
    monkeypatch.setattr(router_mod, "prepare_clipboard_for_paste", lambda text: True)
    monkeypatch.setattr(
        router._ladder, "press_enter", lambda backend: enters.append(backend) or True
    )
    external = DeliveryContext(external=True, submit=True)
    settings.outputMode = "type"
    assert router._deliver_final("hello", context=external).mode == "type"
    assert enters == ["rung"]
    settings.outputMode = "in_app"
    router._deliver_final("hello", context=external)
    settings.outputMode = "clipboard"
    router._deliver_final("hello", context=external)
    settings.outputMode = "type"
    router._deliver_final("hello", context=DeliveryContext(external=False, submit=True))
    assert enters == ["rung"]
    rung.succeed = False
    assert router._deliver_final("hello", context=external).fallback
    assert enters == ["rung"]


def test_voice_submit_clipboard_fallback_never_enters(router_env, monkeypatch) -> None:
    from viska.core.inject.router import DeliveryContext

    settings, _, router, _ = router_env
    settings.outputMode = "type"
    monkeypatch.setattr(router_mod, "prepare_clipboard_for_paste", lambda text: True)
    monkeypatch.setattr(router._ladder, "inject", lambda text, **kwargs: (True, "clipboard"))
    monkeypatch.setattr(router._ladder, "press_enter", lambda backend: pytest.fail("Enter pressed"))
    result = router._deliver_final("hello", context=DeliveryContext(external=True, submit=True))
    assert result.fallback


def test_voice_submit_native_type_branch(router_env, monkeypatch) -> None:
    from viska.core.inject.router import DeliveryContext

    settings, _, router, _ = router_env
    settings.outputMode = "type"
    settings.autoPaste = True
    monkeypatch.setattr(router_mod.sys, "platform", "darwin")
    monkeypatch.setattr(router, "_has_native_paste_backend", lambda: True)
    monkeypatch.setattr(router_mod, "prepare_clipboard_for_paste", lambda text: True)
    monkeypatch.setattr(router._ladder, "inject", lambda text, **kwargs: (True, "macos-paste"))
    enters = []
    monkeypatch.setattr(
        router._ladder, "press_enter", lambda backend: enters.append(backend) or True
    )
    result = router._deliver_final("hello", context=DeliveryContext(external=True, submit=True))
    assert result.mode == "type"
    assert enters == ["macos-paste"]


def test_ladder_press_enter_waits_and_catches_errors(qapp, monkeypatch, caplog) -> None:
    backend = FakeInjector("test")
    ladder = InjectionLadder([backend])
    waits = []
    monkeypatch.setattr("viska.core.inject.base.time.sleep", waits.append)
    monkeypatch.setattr(backend, "press_enter", lambda: True)
    assert ladder.press_enter("missing") is False
    assert waits == []
    assert ladder.press_enter("test") is True
    assert waits == [0.08]

    def broken():
        raise ValueError("private message")

    monkeypatch.setattr(backend, "press_enter", broken)
    assert ladder.press_enter("test") is False
    assert "ValueError" in caplog.text
    assert "private message" not in caplog.text


@pytest.mark.parametrize(("backend_class", "command"), [
    (YdotoolBackend, ["ydotool", "key", "28:1", "28:0"]),
    (WtypeBackend, ["wtype", "-k", "Return"]),
    (XdotoolBackend, ["xdotool", "key", "--clearmodifiers", "Return"]),
])
def test_linux_press_enter_commands(backend_class, command, monkeypatch) -> None:
    commands = []
    monkeypatch.setattr(backends_mod.modifier_guard, "wait_for_modifiers_released", lambda: None)
    monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)
    assert backend_class().press_enter() is True
    assert commands == [command]


def test_macos_press_enter_posts_unmodified_key(monkeypatch) -> None:
    from viska.core.inject import macos

    events = []

    class Quartz:
        kCGHIDEventTap = 1

        @staticmethod
        def CGEventCreateKeyboardEvent(_source, key, down):
            events.append((key, down))
            return object()

        @staticmethod
        def CGEventSetFlags(_event, flags):
            assert flags == 0

        @staticmethod
        def CGEventPost(_tap, _event):
            pass

    monkeypatch.setattr(macos, "_load_quartz", lambda: Quartz)
    assert MacOSPasteBackend().press_enter()
    assert events == [(36, True), (36, False)]


def test_windows_press_enter_posts_key_pair(monkeypatch) -> None:
    from viska.core.inject.windows import WindowsPasteBackend

    captured = []

    class User32:
        @staticmethod
        def SendInput(count, events, size):
            captured.extend((event.union.ki.wVk, event.union.ki.dwFlags) for event in events)
            return count

    monkeypatch.setattr(WindowsPasteBackend, "_user32", staticmethod(lambda: User32))
    assert WindowsPasteBackend().press_enter()
    assert captured == [(0x0D, 0), (0x0D, 2)]
