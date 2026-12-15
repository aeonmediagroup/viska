"""S0-5: D-Bus service — slots drive the controller; registration degrades.

The bus round-trip itself (claiming se.idealvision.viska, dbus-send calls)
is Linux-only and verified on a Kubuntu machine per docs/TESTING.md.
"""

from PySide6.QtDBus import QDBusConnection

from viska import APP_ID
from viska.core.state import AppController, AppState
from viska.dbusapi import DBusStatus, ViskaDBusService, register_dbus


class TestServiceSlots:
    def test_toggle(self, qapp) -> None:
        controller = AppController()
        service = ViskaDBusService(controller)
        service.Toggle()
        assert controller.app_state is AppState.LISTENING
        service.Toggle()
        assert controller.app_state is AppState.IDLE

    def test_start_stop(self, qapp) -> None:
        controller = AppController()
        service = ViskaDBusService(controller)
        service.StartListening("toggle")
        assert controller.app_state is AppState.LISTENING
        service.StopListening()
        assert controller.app_state is AppState.IDLE

    def test_state_property_mirrors_controller(self, qapp) -> None:
        controller = AppController()
        service = ViskaDBusService(controller)
        assert service.State == "idle"
        controller.startListening()
        assert service.State == "listening"

    def test_state_changed_signal_forwards(self, qapp, qtbot) -> None:
        controller = AppController()
        service = ViskaDBusService(controller)
        with qtbot.waitSignal(service.StateChanged, timeout=1000) as blocker:
            controller.startListening()
        assert blocker.args == ["listening"]

    def test_cancel_and_status(self, qapp) -> None:
        class Actions:
            def __init__(self) -> None:
                self.cancelled = False

            def cancel(self) -> None:
                self.cancelled = True

        actions = Actions()
        service = ViskaDBusService(AppController(), actions=actions,
                                   status_provider=lambda: '{"state":"idle"}')
        service.Cancel()
        assert actions.cancelled
        assert service.Status() == '{"state":"idle"}'

    def test_show_settings_callback(self, qapp) -> None:
        calls: list[bool] = []
        service = ViskaDBusService(AppController(), show_settings=lambda: calls.append(True))
        service.ShowSettings()
        assert calls == [True]

    def test_show_settings_without_callback_is_safe(self, qapp) -> None:
        ViskaDBusService(AppController()).ShowSettings()


class TestRegistration:
    def test_register_never_raises(self, qapp) -> None:
        service = ViskaDBusService(AppController())
        status = register_dbus(service)
        assert isinstance(status, DBusStatus)
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            assert not status.available
            assert "bus" in status.detail
        elif not status.available:
            assert (
                "name already taken" in status.detail
                or "could not export object" in status.detail
            )
        else:
            assert status.available
            bus.unregisterObject("/se/idealvision/viska")
            bus.unregisterService(APP_ID)


def test_report_active_app_forwards_to_probe(qapp) -> None:
    from types import SimpleNamespace

    calls = []
    probe = SimpleNamespace(report_active_app=lambda *args: calls.append(args))
    service = ViskaDBusService(AppController(), app_probe=probe)
    service.ReportActiveApp("nonce", "Slack")
    assert calls == [("nonce", "Slack")]
