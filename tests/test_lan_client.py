"""Remote GPU client for a host on the local network: settings, token per pin, error codes."""

from __future__ import annotations

import json

import httpx
import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cryptography")

from test_hostclient import RawTlsServer  # noqa: E402
from test_remote_engine import (  # noqa: E402
    URL,
    Host,
    dictate,
    fake_keyring,  # noqa: F401
    host,  # noqa: F401
    remote_service,  # noqa: F401
)

import viska.core.secrets as secrets_mod  # noqa: E402
from viska.core.engines.remote import (  # noqa: E402
    LAN_TIMEOUT,
    PIN_MISMATCH,
    RemoteHostEngine,
    RemoteHostError,
)
from viska.core.hostclient import PinMismatch  # noqa: E402
from viska.core.remotehost import RemoteHostController  # noqa: E402
from viska.core.settings import Settings, SettingsService, _coerced  # noqa: E402
from viska.host import tls  # noqa: E402
from viska.host.pairing import PairLink, build_pair_link, parse_pair_link  # noqa: E402

LAN_URL = "https://192.168.1.20:8766"
OTHER_URL = "https://192.168.1.77:8766"
PIN = tls.pin_of(b"the lan host certificate")
OTHER_PIN = tls.pin_of(b"another host")
PIN_TEXT = "This host's certificate has changed. Scan its QR code again."
TIMEOUT_TEXT = (
    "The host does not answer on the local network. Check that both computers are on the "
    "same network and that the host's firewall allows port 8766."
)


# -- pairing links -----------------------------------------------------------------------


def test_link_with_and_without_pin() -> None:
    plain = build_pair_link(LAN_URL, "tok")
    pinned = build_pair_link(LAN_URL, "tok", PIN)
    assert "pin=" not in plain
    assert pinned == plain + "&pin=cert-sha256%3A" + PIN.removeprefix("cert-sha256:")
    assert parse_pair_link(plain) == PairLink(LAN_URL, "tok", None)
    assert parse_pair_link(pinned) == PairLink(LAN_URL, "tok", PIN)
    assert parse_pair_link(pinned.replace("viska-voice", "viska", 1)).pin == PIN


@pytest.mark.parametrize(
    "tail",
    [
        "&pin=",  # empty
        "&pin=cert-sha256%3Ashort",
        "&pin=sha256%2F" + PIN.removeprefix("cert-sha256:"),  # the pre-protocol format
        "&pin=" + PIN.removeprefix("cert-sha256:"),  # prefix missing
        "&pin=cert-sha256%3A" + "A" * 42 + "B",  # not canonical
        "&pin=cert-sha256%3A" + PIN.removeprefix("cert-sha256:") + "&pin=" + "x",  # twice
    ],
)
def test_an_invalid_pin_is_never_read_as_a_link_without_pin(tail: str) -> None:
    assert parse_pair_link(build_pair_link(LAN_URL, "tok") + tail) is None


def test_a_pin_with_an_http_url_is_not_a_pairing_link() -> None:
    assert parse_pair_link(build_pair_link("http://192.168.1.20:8766", "tok", PIN)) is None
    # without a pin an http address is still accepted, as before
    assert parse_pair_link(build_pair_link("http://192.168.1.20:8766", "tok")) is not None


# -- settings --------------------------------------------------------------------------


def test_defaults_keep_the_lan_listener_off() -> None:
    defaults = Settings()
    assert (defaults.host_lan_enabled, defaults.host_lan_port, defaults.host_lan_address,
            defaults.remote_host_pin) == (False, 8766, "", "")
    assert defaults.schema_version == 26


def test_an_older_settings_file_gets_the_new_defaults() -> None:
    migrated = _coerced({"schema_version": 25, "host_enabled": True, "host_port": 9000,
                         "remote_host_url": "https://gpu.ts.net"})
    assert migrated.schema_version == 26
    assert migrated.host_enabled is True and migrated.host_port == 9000
    assert (migrated.host_lan_enabled, migrated.host_lan_port, migrated.host_lan_address,
            migrated.remote_host_pin) == (False, 8766, "", "")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"host_lan_port": 0}, 8766), ({"host_lan_port": 70000}, 8766),
        ({"host_lan_port": "9000"}, 8766), ({"host_lan_port": True}, 8766),
        ({"host_lan_port": 9000}, 9000),
    ],
)
def test_lan_port_is_validated(raw, expected) -> None:
    assert _coerced(raw).host_lan_port == expected


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.168.1.20", "192.168.1.20"), (" 10.0.0.5 ", "10.0.0.5"), ("172.20.1.1", "172.20.1.1"),
        ("8.8.8.8", ""), ("100.64.1.1", ""), ("127.0.0.1", ""), ("169.254.1.1", ""),
        ("fe80::1", ""), ("192.168.1.20:8766", ""), ("example.com", ""), ("", ""),
        ("192.168.01.20", ""),
    ],
)
def test_lan_address_override_must_be_a_private_ipv4_literal(address, expected) -> None:
    assert _coerced({"host_lan_address": address}).host_lan_address == expected


def test_a_stored_pin_must_be_valid_and_come_with_an_https_address() -> None:
    good = {"remote_host_url": LAN_URL, "remote_host_pin": PIN}
    assert _coerced(good).remote_host_pin == PIN
    assert _coerced({**good, "remote_host_pin": "cert-sha256:nope"}).remote_host_pin == ""
    assert _coerced({**good, "remote_host_url": "http://192.168.1.20:8766"}).remote_host_pin == ""
    assert _coerced({**good, "remote_host_url": ""}).remote_host_pin == ""
    assert _coerced({**good, "remote_host_pin": 5}).remote_host_pin == ""


def test_service_keeps_the_pin_across_address_changes_but_not_across_http(qapp, tmp_path) -> None:
    path = tmp_path / "config.json"
    settings = SettingsService(path)
    pins: list[str] = []
    settings.remoteHostPinChanged.connect(pins.append)
    settings.set_remote_host_pin("garbage")  # ignored
    settings.set_remote_host_pin(PIN)
    settings.set_remote_host_url(LAN_URL)
    settings.set_remote_host_url(OTHER_URL)  # a new DHCP lease
    assert settings.remote_host_pin_value() == PIN and pins == [PIN]
    assert json.loads(path.read_text())["remote_host_pin"] == PIN
    assert SettingsService(path).remote_host_pin_value() == PIN
    settings.set_remote_host_url("http://192.168.1.77:8766")  # a pin needs https
    assert settings.remote_host_pin_value() == "" and pins == [PIN, ""]
    settings.set_remote_host_pin(PIN)
    settings.set_remote_host_url("")
    assert settings.remote_host_pin_value() == ""


def test_lan_settings_validate_in_the_service(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    seen: list[str] = []
    settings.hostLanEnabledChanged.connect(lambda v: seen.append(f"on={v}"))
    settings.hostLanPortChanged.connect(lambda v: seen.append(f"port={v}"))
    settings.hostLanEnabled = True
    settings.hostLanPort = 99999  # refused
    settings.hostLanPort = 9001
    settings.hostLanAddress = "8.8.8.8"  # refused
    settings.hostLanAddress = "192.168.9.9"
    assert seen == ["on=True", "port=9001"]
    assert settings.host_lan_address_value() == "192.168.9.9"


# -- token per pin ---------------------------------------------------------------------


def test_token_account_per_pin_and_per_address(fake_keyring) -> None:  # noqa: F811
    assert secrets_mod.set_remote_host_token(LAN_URL, "pinned-token", PIN)
    assert secrets_mod.set_remote_host_token(LAN_URL, "address-token")
    accounts = {account for (_service, account) in fake_keyring.store}
    assert accounts == {f"viska-remote-host:pin:{PIN}", f"viska-remote-host:{LAN_URL}"}
    # the pinned token follows the pin, whatever the address says
    assert secrets_mod.get_remote_host_token(OTHER_URL, PIN) == "pinned-token"
    assert secrets_mod.get_remote_host_token("", PIN) == "pinned-token"
    assert secrets_mod.get_remote_host_token(LAN_URL) == "address-token"  # unpinned: as before
    assert secrets_mod.get_remote_host_token(LAN_URL, OTHER_PIN) is None
    assert secrets_mod.delete_remote_host_token(LAN_URL, PIN)
    assert secrets_mod.get_remote_host_token(LAN_URL, PIN) is None
    assert secrets_mod.get_remote_host_token(LAN_URL) == "address-token"


def test_a_pin_without_valid_format_has_no_account(fake_keyring) -> None:  # noqa: F811
    assert not secrets_mod.set_remote_host_token(LAN_URL, "t", "cert-sha256:bad")
    assert secrets_mod.get_remote_host_token(LAN_URL, "cert-sha256:bad") is None
    assert fake_keyring.store == {}


def test_a_pinned_lookup_never_falls_back_to_the_legacy_account(fake_keyring) -> None:  # noqa: F811
    secrets_mod.set_key(secrets_mod.REMOTE_HOST_ACCOUNT, "legacy")
    assert secrets_mod.get_remote_host_token(LAN_URL, PIN) is None
    assert secrets_mod.get_remote_host_token(LAN_URL) == "legacy"  # unpinned: migrated as before


# -- the settings facade ---------------------------------------------------------------


@pytest.fixture
def facade(qapp, tmp_path, fake_keyring):  # noqa: F811
    settings = SettingsService(tmp_path / "config.json")
    controller = RemoteHostController(settings, start_timers=False)
    return settings, controller


def test_pasting_a_pinned_link_stores_address_pin_and_token_per_pin(facade, fake_keyring) -> None:  # noqa: F811
    settings, controller = facade
    assert not controller.pinned
    assert controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    assert settings.remote_host_url_value() == LAN_URL
    assert settings.remote_host_pin_value() == PIN
    assert controller.pinned and controller.hasToken
    assert fake_keyring.store == {
        (secrets_mod.SERVICE, f"viska-remote-host:pin:{PIN}"): "lan-token"
    }


def test_a_new_address_for_a_pinned_host_keeps_pin_and_token(facade) -> None:
    settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    assert controller.applyAddress("192.168.1.77:8766") is False  # a typed address, no link
    assert settings.remote_host_url_value() == OTHER_URL
    assert settings.remote_host_pin_value() == PIN
    assert controller.pinned and controller.hasToken
    # the same through a pasted link with the same pin and the new address
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    assert settings.remote_host_url_value() == LAN_URL and controller.hasToken


def test_a_link_without_pin_clears_the_pin(facade) -> None:
    settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    assert controller.applyAddress(build_pair_link("https://gpu.tailnet.ts.net", "ts-token"))
    assert settings.remote_host_pin_value() == "" and not controller.pinned
    assert controller.hasToken  # the Tailscale token, kept per address as before
    assert secrets_mod.get_remote_host_token("https://gpu.tailnet.ts.net") == "ts-token"


def test_emptying_the_address_clears_the_pin(facade) -> None:
    settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    controller.applyAddress("")
    assert settings.remote_host_url_value() == "" and settings.remote_host_pin_value() == ""
    assert not controller.pinned


def test_typing_an_http_address_drops_the_pin(facade) -> None:
    settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    controller.applyAddress("http://192.168.1.20:8765")
    assert settings.remote_host_pin_value() == "" and not controller.pinned


def test_a_link_with_a_bad_pin_changes_nothing(facade) -> None:
    settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    bad = build_pair_link(OTHER_URL, "evil-token") + "&pin=cert-sha256%3Ashort"
    assert controller.applyAddress(bad) is False
    assert settings.remote_host_url_value() == LAN_URL
    assert settings.remote_host_pin_value() == PIN
    assert secrets_mod.get_remote_host_token(LAN_URL, PIN) == "lan-token"
    assert controller.addressError != ""


def test_set_and_clear_token_follow_the_pin(facade) -> None:
    _settings, controller = facade
    controller.applyAddress(build_pair_link(LAN_URL, "lan-token", PIN))
    assert controller.setToken("renewed")
    assert secrets_mod.get_remote_host_token(LAN_URL, PIN) == "renewed"
    controller.clearToken()
    assert not controller.hasToken
    assert secrets_mod.get_remote_host_token(LAN_URL, PIN) is None


def test_the_pin_change_signals_the_view(facade, qtbot) -> None:
    settings, controller = facade
    with qtbot.waitSignal(controller.pinnedChanged):
        settings.set_remote_host_pin(PIN)


# -- error codes of the engine -----------------------------------------------------------


def pin_failing_host(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("tls failed", request=request) from PinMismatch("no match")


def pinned_engine(handler, **kwargs) -> RemoteHostEngine:
    return RemoteHostEngine(LAN_URL, "tok", transport=httpx.MockTransport(handler), pin=PIN,
                            **kwargs)


def test_a_pin_mismatch_is_its_own_error_with_the_exact_text(qapp) -> None:
    engine = pinned_engine(pin_failing_host)
    with pytest.raises(RemoteHostError) as caught:
        engine.load()
    assert caught.value.kind == PIN_MISMATCH == "pin_mismatch"
    assert caught.value.hint == PIN_TEXT


def test_the_connection_test_reports_the_pin_code_and_text(qapp) -> None:
    engine = pinned_engine(pin_failing_host)
    ok, message = engine.test_connection()
    assert (ok, message) == (False, PIN_TEXT)
    assert engine.last_error_kind == "pin_mismatch"


def test_a_timeout_on_a_pinned_host_is_lan_timeout(qapp) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer", request=request)

    engine = pinned_engine(slow)
    with pytest.raises(RemoteHostError) as caught:
        engine.load()
    assert caught.value.kind == LAN_TIMEOUT == "lan_timeout"
    assert caught.value.hint == TIMEOUT_TEXT
    assert engine.test_connection() == (False, TIMEOUT_TEXT)
    assert engine.last_error_kind == "lan_timeout"


def test_a_timeout_without_pin_is_the_old_unreachable_error(qapp) -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer", request=request)

    engine = RemoteHostEngine(URL, "tok", transport=httpx.MockTransport(slow))
    with pytest.raises(RemoteHostError) as caught:
        engine.load()
    assert caught.value.kind == "unreachable" and "Tailscale" in caught.value.hint


def test_a_refused_connection_to_a_pinned_host_does_not_blame_tailscale(qapp) -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(RemoteHostError) as caught:
        pinned_engine(refused).load()
    assert caught.value.kind == "unreachable" and "Tailscale" not in caught.value.hint


def test_a_pin_with_an_http_address_is_a_config_error(qapp) -> None:
    engine = RemoteHostEngine("http://192.168.1.20:8766", "tok", pin=PIN)
    with pytest.raises(RemoteHostError) as caught:
        engine.load()
    assert caught.value.kind == "config"


def test_the_real_engine_refuses_a_wrong_pin_before_sending_anything(tmp_path, qapp) -> None:
    cert, key = tls.ensure(tmp_path / "tls")
    server = RawTlsServer(cert, key)
    try:
        engine = RemoteHostEngine(f"https://127.0.0.1:{server.port}", "SECRET-TOKEN",
                                  pin=OTHER_PIN)
        with pytest.raises(RemoteHostError) as caught:
            engine.load()
        assert caught.value.kind == "pin_mismatch"
        server.settle()
        assert server.app_bytes == b""
    finally:
        server.close()


def test_the_real_engine_connects_with_the_right_pin(tmp_path, qapp) -> None:
    cert, key = tls.ensure(tmp_path / "tls")
    server = RawTlsServer(cert, key)
    try:
        engine = RemoteHostEngine(f"https://127.0.0.1:{server.port}", "SECRET-TOKEN",
                                  pin=tls.cert_pin(cert))
        with pytest.raises(RemoteHostError) as caught:  # the raw server's `{}` is "not ready"
            engine.load()
        assert caught.value.kind == "not_ready"  # the TLS side worked, the pin was accepted
    finally:
        server.close()


# -- dictation: the notice says pin error, and nothing hides it ---------------------------


def test_dictation_reports_a_pin_error_and_does_not_back_off(
    remote_service, monkeypatch, qtbot  # noqa: F811
) -> None:
    svc, _controller, settings, _tracker = remote_service
    settings.set_remote_host_pin(PIN)
    settings.remoteHostUrl = URL  # https: the pin stays
    secrets_mod.set_remote_host_token(URL, "secret", PIN)
    monkeypatch.setattr(Host, "__call__", lambda self, request: pin_failing_host(request))
    notices: list[tuple[str, str]] = []
    svc.noticeOccurred.connect(lambda message, hint: notices.append((message, hint)))
    assert dictate(svc, qtbot) == "Hej världen"  # the local model took the recording
    assert notices == [(PIN_TEXT, "")]
    assert not svc._remote_host_backed_off()  # no silent 60-second loop hiding the cause
    notices.clear()
    assert dictate(svc, qtbot) == "Hej världen"
    assert notices == [(PIN_TEXT, "")]  # reported again on the next attempt
