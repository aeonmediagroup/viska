"""Screen diagnostics observe topology without controlling display modes."""

import logging
from types import SimpleNamespace

import viska.app as app_mod


class SignalStub:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, value):
        for callback in self.callbacks:
            callback(value)


def screen():
    return SimpleNamespace(
        geometry=lambda: SimpleNamespace(width=lambda: 1440, height=lambda: 2560),
        refreshRate=lambda: 60.0,
        geometryChanged=SignalStub(),
        refreshRateChanged=SignalStub(),
    )


def test_macos_logs_startup_and_dynamic_display_events(monkeypatch, caplog):
    monkeypatch.setattr(app_mod.sys, "platform", "darwin")
    initial = screen()
    screens = [initial]
    app = SimpleNamespace(
        screens=lambda: screens,
        screenAdded=SignalStub(),
        screenRemoved=SignalStub(),
    )
    with caplog.at_level(logging.INFO, logger="viska.display"):
        app_mod._monitor_macos_displays(app)
        initial.geometryChanged.emit(None)
        added = screen()
        screens.append(added)
        app.screenAdded.emit(added)
        added.refreshRateChanged.emit(60.0)
        screens.remove(initial)
        app.screenRemoved.emit(initial)
    assert [record.message.split()[0] for record in caplog.records] == [
        "display_event=startup", "display_event=geometry", "display_event=added",
        "display_event=refresh", "display_event=removed",
    ]
    assert "screens=2 width=1440 height=2560 refresh_hz=60.00" in caplog.text


def test_other_platforms_do_not_connect_display_hooks(monkeypatch):
    monkeypatch.setattr(app_mod.sys, "platform", "linux")
    app_mod._monitor_macos_displays(object())
