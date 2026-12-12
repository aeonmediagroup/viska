"""HostController: the local-network listener as the settings view sees it."""
# ruff: noqa: F811 (fixtures imported from test_host_controller)

from __future__ import annotations

import logging

import pytest

pytest.importorskip("cryptography")

from test_host_controller import (  # noqa: E402
    FakeServer,
    controller,
    env,  # noqa: F401
    keyring_token,  # noqa: F401
)

from viska.host import tls  # noqa: E402

PIN = tls.pin_of(b"a host certificate")


class LanServer(FakeServer):
    """A fake server that knows about the local-network listener."""

    def __init__(self, engines, settings, fail=None) -> None:
        super().__init__(engines, settings, fail)
        self.lan_status = "off"
        self.syncs = 0
        self.renewals = 0
        self.pin = PIN

    def start(self) -> None:
        super().start()
        self.sync_lan()

    def sync_lan(self) -> str:
        self.syncs += 1
        self.lan_status = "running" if self.settings.host_lan_enabled_value() else "off"
        return self.lan_status

    def lan_pin(self) -> str:
        return self.pin

    def renew_certificate(self) -> bool:
        self.renewals += 1
        self.pin = tls.pin_of(b"a new certificate")
        return True


def lan_controller(env, **kwargs):
    from viska.host.controller import HostController

    settings, engines = env
    return HostController(
        settings, engines,
        server_factory=lambda e, s: LanServer(e, s),
        service_probe=lambda port: None,
        port_owner_probe=lambda port: "other",
        **kwargs,
    )


def test_lan_is_off_and_silent_by_default(env) -> None:
    c = controller(env)
    assert (c.lanEnabled, c.lanStatus, c.lanUrl, c.lanPort) == (False, "off", "", 8766)
    assert c.lanAddressOverride == ""


def test_enabling_lan_restarts_only_the_listener(env) -> None:
    settings, _ = env
    c = lan_controller(env)
    settings.hostEnabled = True
    server = FakeServer.instances[0]
    assert c.running and c.lanStatus == "off"
    c.lanEnabled = True
    assert c.lanStatus == "running"
    assert len(FakeServer.instances) == 1 and server.running  # the host itself kept running
    assert server.syncs == 2  # once at start, once for the change
    c.lanPort = 9055
    assert server.syncs == 3 and settings.host_lan_port_value() == 9055
    c.lanEnabled = False
    assert c.lanStatus == "off" and server.running


def test_a_server_without_a_separate_listener_is_restarted_as_a_whole(env) -> None:
    settings, _ = env
    c = controller(env)  # FakeServer has no sync_lan
    settings.hostEnabled = True
    c.lanEnabled = True
    assert len(FakeServer.instances) == 2 and not FakeServer.instances[0].running
    assert c.running


def test_changing_lan_settings_while_stopped_does_nothing(env) -> None:
    c = controller(env)
    c.lanEnabled = True
    c.lanPort = 9100
    assert FakeServer.instances == [] and c.lanStatus == "host_off"  # host mode is not on


def test_status_codes_from_the_server_are_passed_through(env, qtbot) -> None:
    settings, _ = env
    c = lan_controller(env)
    settings.hostEnabled = True
    server = FakeServer.instances[0]
    for status in ("port_busy", "cert_error", "error", "running"):
        server.lan_status = status
        with qtbot.waitSignal(c.lanChanged):
            c.refresh()
        assert c.lanStatus == status
    c.stop()
    assert c.lanStatus == "off"


def test_url_follows_the_override_and_the_port(env, monkeypatch) -> None:
    from viska.host import lan

    c = controller(env)
    monkeypatch.setattr(lan, "detect_lan_address", lambda: "192.168.1.20")
    assert c.lanAddress == "192.168.1.20" and c.lanUrl == ""  # off: no url
    c.lanEnabled = True
    assert c.lanUrl == "https://192.168.1.20:8766"
    c.lanAddressOverride = "10.0.0.7"
    c.lanPort = 9200
    assert c.lanAddress == "10.0.0.7" and c.lanUrl == "https://10.0.0.7:9200"
    c.lanAddressOverride = "8.8.8.8"  # not a private address: refused
    assert c.lanAddress == "10.0.0.7"
    monkeypatch.setattr(lan, "detect_lan_address", lambda: None)
    c.lanAddressOverride = ""
    assert c.lanAddress == "" and c.lanUrl == ""


def test_pairing_link_has_the_pin_and_is_never_logged(
    env, keyring_token, monkeypatch, caplog
) -> None:
    from viska.host import lan
    from viska.host.pairing import parse_pair_link

    settings, _ = env
    monkeypatch.setattr(lan, "detect_lan_address", lambda: "192.168.1.20")
    copied: list[str] = []
    c = lan_controller(env, clipboard=lambda text: copied.append(text) or True)
    assert c.lanPairingLink() == ""  # off: nothing to pair with
    settings.hostEnabled = True
    c.lanEnabled = True
    with caplog.at_level(logging.DEBUG):
        link = c.lanPairingLink()
        assert c.copyLanPairingLink() is True
        qr = c.lanPairingQr()
    token = c.revealToken()
    parsed = parse_pair_link(link)
    assert parsed is not None
    assert (parsed.url, parsed.token, parsed.pin) == ("https://192.168.1.20:8766", token, PIN)
    assert copied == [link]
    assert qr.startswith("data:image/png;base64,")
    assert token not in caplog.text and PIN not in caplog.text.replace("pin=", "")
    assert c.lanPin == PIN


def test_no_link_without_a_certificate(env, keyring_token, monkeypatch) -> None:
    from viska.host import lan

    settings, _ = env
    monkeypatch.setattr(lan, "detect_lan_address", lambda: "192.168.1.20")
    c = lan_controller(env)
    settings.hostEnabled = True
    c.lanEnabled = True
    FakeServer.instances[0].pin = ""
    assert c.lanPairingLink() == "" and c.lanPairingQr() == ""


def test_renew_certificate_changes_the_pin_through_the_server(env, qtbot) -> None:
    settings, _ = env
    c = lan_controller(env)
    settings.hostEnabled = True
    c.lanEnabled = True
    before = c.lanPin
    with qtbot.waitSignal(c.lanChanged):
        assert c.renewCertificate() is True
    assert FakeServer.instances[0].renewals == 1
    assert c.lanPin != before


def test_renew_while_stopped_works_on_an_existing_certificate_only(
    env, tmp_path, monkeypatch
) -> None:
    directory = tmp_path / "host-tls"
    monkeypatch.setattr(tls, "tls_directory", lambda: directory)
    c = controller(env)
    assert c.renewCertificate() is False  # nothing to renew, and nothing is created
    assert not directory.exists()
    cert, _key = tls.ensure(directory)
    before = tls.cert_pin(cert)
    assert c.lanPin == before
    assert c.renewCertificate() is True
    assert tls.cert_pin(cert) != before and c.lanPin == tls.cert_pin(cert)


def service_controller(env, tmp_path, monkeypatch, presented, alive=lambda: True):
    """A controller that sees a background service on the host port."""
    import hashlib

    from viska.host.controller import HostController

    cert_der = b"the service certificate"
    pin = tls.pin_of(cert_der)
    settings, engines = env
    c = HostController(
        settings, engines,
        server_factory=lambda e, s: LanServer(e, s),
        service_probe=lambda port: ({"app": "viska"} if alive() else None),
        port_owner_probe=lambda port: "viska",
    )
    monkeypatch.setattr(c, "_get_lan_pin", lambda: pin)
    c._lan_prober = lambda port: presented()
    restarts: list[int] = []
    c._restart_service = lambda: restarts.append(1)
    assert hashlib.sha256(cert_der).digest() == tls.parse_pin(pin)
    return c, cert_der, restarts


def test_a_background_service_that_serves_the_lan_enables_pairing(
    env, tmp_path, monkeypatch, qtbot,
):
    settings, _ = env
    der = b"the service certificate"
    c, _, _ = service_controller(env, tmp_path, monkeypatch, presented=lambda: der)
    settings.hostEnabled = True
    assert c.externalService and FakeServer.instances == []
    settings.set_host_lan_enabled(True)
    with qtbot.waitSignal(c.lanChanged):
        c.refresh()
    assert c.lanStatus == "running"


def test_a_background_service_without_the_lan_is_restarted(env, tmp_path, monkeypatch, qtbot):
    settings, _ = env
    served: list[bytes | None] = [None]
    c, der, restarts = service_controller(env, tmp_path, monkeypatch, presented=lambda: served[0])
    settings.hostEnabled = True
    c.lanEnabled = True  # the service only reads the setting at start
    assert restarts == [1] and c.lanStatus == "service_restart"
    c.refresh()
    assert c.lanStatus == "service_restart"
    served[0] = der  # the restarted service serves the local network
    c.refresh()
    assert c.lanStatus == "running"
    served[0] = b"another certificate"  # not this computer's certificate
    c.refresh()
    assert c.lanStatus == "service_restart"


def test_a_service_being_restarted_is_never_replaced_by_the_app(env, tmp_path, monkeypatch):
    import time

    settings, _ = env
    alive = [True]
    c, der, _ = service_controller(env, tmp_path, monkeypatch, presented=lambda: der_ref[0],
                                   alive=lambda: alive[0])
    der_ref = [der]
    settings.hostEnabled = True
    c._service_restart_until = time.monotonic() + 20
    alive[0] = False  # briefly gone while it restarts
    c.refresh()
    assert c.externalService and FakeServer.instances == []
    c._service_restart_until = 0.0
    c.refresh()  # really gone: the app serves the host itself again
    assert not c.externalService and len(FakeServer.instances) == 1
