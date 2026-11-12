"""Linux parity checks for the shared finished-text release path."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QGuiApplication

from viska.core.inject.base import InjectionLadder, InjectorBackend
from viska.core.inject.router import OutputRouter
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus


class _RecordingBackend(InjectorBackend):
    id = "linux-test"
    name = "Linux test backend"

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def probe(self) -> BackendStatus:
        return BackendStatus("ready", "test")

    def inject(self, text: str) -> bool:
        self.calls.append(text)
        return True


def test_linux_delivery_does_not_apply_macos_auto_paste_gate(qapp, tmp_path, monkeypatch) -> None:
    """Linux keeps its normal injection ladder even when the saved Mac setting is off."""
    settings = SettingsService(tmp_path / "config.json")
    settings.outputMode = "both"
    settings.autoPaste = False
    backend = _RecordingBackend()
    ladder = InjectionLadder([backend])
    ladder.probe_all()
    router = OutputRouter(settings, ladder)
    monkeypatch.setattr("viska.core.inject.router.sys.platform", "linux")

    router.deliverFinal("corrected final text")

    assert backend.calls == ["corrected final text"]
    assert QGuiApplication.clipboard().text() == "corrected final text"


def test_macos_auto_paste_controls_are_hidden_off_macos() -> None:
    qml = Path("src/viska/ui/Main.qml").read_text(encoding="utf-8")
    typing = qml.split("function typingStatus()", 1)[1].split("function hotkeyGuide()", 1)[0]
    mac_only = typing.split("if (root.isMacOS) {", 1)[1].split(
        "if (root.isMacOS || root.isWindows)", 1
    )[0]
    switch_branch = typing.split("if (root.isMacOS || root.isWindows)", 1)[1].split(
        "var inj =", 1
    )[0]

    # The Accessibility request exists only on macOS; the auto-paste switch only
    # on macOS and Windows. Linux gets the portal/ydotool rows instead.
    assert 'action: "accessibility"' in mac_only
    assert 'action: "accessibility"' not in typing.replace(mac_only, "")
    assert "showSwitch: true" in switch_branch
    assert "showSwitch: true" not in typing.replace(switch_branch, "")