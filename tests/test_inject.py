"""S2-3/S2-4: injection ladder, backends, output router."""

import sys

import pytest
from PySide6.QtGui import QGuiApplication

import viska.core.inject.backends as backends_mod
from viska.core.inject.backends import (
    ClipboardBackend,
    IBusBackend,
    WtypeBackend,
    XdotoolBackend,
    YdotoolBackend,
    default_ladder_backends,
)
from viska.core.inject.base import InjectionLadder, InjectorBackend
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

    def test_default_ladder_ends_with_clipboard(self, qapp) -> None:
        rungs = default_ladder_backends()
        assert rungs[-1].id == "clipboard"

    def test_macos_ladder_is_clipboard_only(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.inject.backends.sys.platform", "darwin")
        assert [backend.id for backend in default_ladder_backends()] == ["clipboard"]

    def test_ydotool_always_pastes_via_clipboard(self, qapp, monkeypatch) -> None:
        """`ydotool type` assumes US layout: "I'm" → "Iäm", "?" → "_" on a
        Swedish keyboard. Every delivery must go clipboard + Ctrl+V."""
        commands = []
        monkeypatch.setattr(backends_mod, "_run", lambda cmd: commands.append(cmd) or True)
        backend = YdotoolBackend()
        for text in ("hello world?", "I'm here", "räksmörgås"):
            commands.clear()
            assert backend.inject(text)
            assert QGuiApplication.clipboard().text() == text
            assert commands[0][:2] == ["ydotool", "key"]
            assert not any(c[:2] == ["ydotool", "type"] for c in commands)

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

    def test_in_app_mode_does_nothing_extra(self, router_env) -> None:
        settings, rung, router, _ = router_env
        settings.outputMode = "in_app"
        QGuiApplication.clipboard().setText("untouched")
        router.deliver("hej")
        assert rung.calls == []
        assert QGuiApplication.clipboard().text() == "untouched"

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
