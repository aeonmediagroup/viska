"""Host mode B5: publishing on the tailnet with `tailscale serve` (Qt-free logic)."""

from __future__ import annotations

import json
import subprocess

import pytest

from viska.host.tailscale import (
    DEFAULT_PUBLIC_PORT,
    DNS_ADMIN_URL,
    OPERATOR_COMMAND,
    PUBLIC_PORTS,
    CommandOutput,
    Tailscale,
    classify_error,
    operator_hint,
    parse_conflict,
    parse_dns_name,
    parse_published_url,
    public_url,
)

NAME = "my-pc.tail1234.ts.net"
STATUS = json.dumps({"BackendState": "Running", "Self": {"DNSName": NAME + "."}})


class FakeRunner:
    def __init__(self, replies: dict[tuple[str, ...], CommandOutput | Exception]) -> None:
        self.replies = replies
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, argv: list[str], timeout: float) -> CommandOutput:
        self.calls.append((argv, timeout))
        reply = self.replies.get(tuple(argv[1:]), CommandOutput(1, "", "unexpected call"))
        if isinstance(reply, Exception):
            raise reply
        return reply


def tailscale(replies, locate=lambda: "/usr/bin/tailscale") -> tuple[Tailscale, FakeRunner]:
    runner = FakeRunner(replies)
    return Tailscale(run=runner, locate=locate), runner


class TestParsing:
    def test_dns_name_loses_the_trailing_dot(self) -> None:
        assert parse_dns_name(STATUS) == NAME

    @pytest.mark.parametrize("raw", ["", "not json", "{}", '{"Self": {}}', '{"Self": null}',
                                     '{"Self": {"DNSName": ""}}', '{"Self": {"DNSName": 5}}'])
    def test_dns_name_tolerates_garbage(self, raw: str) -> None:
        assert parse_dns_name(raw) is None

    def test_public_url_mirrors_the_serve_port(self) -> None:
        assert public_url(NAME + ".", 8765) == f"https://{NAME}:8765"
        assert public_url(NAME, 443) == f"https://{NAME}"

    SERVE = json.dumps({"Web": {
        f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}},
        f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9000"}}},
        f"{NAME}:10000": {"Handlers": {"/": {"Path": "/srv/files"}}},
    }})

    def test_published_url_needs_the_public_port_to_proxy_to_our_port(self) -> None:
        assert parse_published_url(self.SERVE, 8765, 8443) == f"https://{NAME}:8443"
        assert parse_published_url(self.SERVE, 8765, 443) is None  # 443 serves port 9000
        assert parse_published_url(self.SERVE, 9000, 443) == f"https://{NAME}"
        assert parse_published_url("{}", 8765, 8443) is None
        assert parse_published_url("nope", 8765, 8443) is None

    def test_conflict_names_what_else_occupies_the_public_port(self) -> None:
        assert parse_conflict(self.SERVE, 8765, 443) == "http://127.0.0.1:9000"
        assert parse_conflict(self.SERVE, 8765, 10000) == "/srv/files"
        assert parse_conflict(self.SERVE, 8765, 8443) is None  # that is our own host
        assert parse_conflict(self.SERVE, 8765, 12345) is None
        assert parse_conflict("nope", 8765, 443) is None

    def test_public_ports_are_the_ones_tailscale_accepts(self) -> None:
        assert PUBLIC_PORTS == (443, 8443, 10000) and DEFAULT_PUBLIC_PORT == 8443


class TestErrorMapping:
    @pytest.mark.parametrize(
        "output, code",
        [
            ("Access denied: serve config denied", "access_denied"),
            ("sudo: must be root to run this", "access_denied"),
            ("use 'sudo tailscale serve' or 'tailscale set --operator=$USER'", "access_denied"),
            ("HTTPS is not enabled on your tailnet", "https_disabled"),
            ("Serve is not enabled on your tailnet.\nTo enable, visit:\n\n"
             "         https://login.tailscale.com/f/serve?node=abc\n", "serve_disabled"),
            ("Logged out.", "not_connected"),
            ("failed to connect to local tailscaled; is it running?", "not_connected"),
            ("something else entirely", "command_failed"),
        ],
    )
    def test_codes(self, output: str, code: str) -> None:
        assert classify_error(output)[0] == code

    def test_serve_disabled_carries_the_link(self) -> None:
        _, link = classify_error("Serve is not enabled.\n https://login.tailscale.com/f/serve?node=abc")
        assert link == "https://login.tailscale.com/f/serve?node=abc"

    def test_operator_hint_is_the_one_time_command(self) -> None:
        assert operator_hint() == OPERATOR_COMMAND == "sudo tailscale set --operator=$USER"


class TestPublish:
    def serve_key(self, public: int = 8443, local: int = 8765) -> tuple[str, ...]:
        return ("serve", "--bg", f"--https={public}", f"http://127.0.0.1:{local}")

    def test_publish_uses_the_public_port_for_https_and_the_local_port_as_target(self) -> None:
        ts, runner = tailscale({
            self.serve_key(): CommandOutput(0, "Available within your tailnet"),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        result = ts.publish(8765, 8443)
        assert result.ok and result.url == f"https://{NAME}:8443"
        publish_call = next(c for c in runner.calls if "--bg" in c[0])
        assert publish_call[0] == ["/usr/bin/tailscale", *self.serve_key()]
        assert publish_call[1] > 0  # a timeout is always set

    def test_the_default_public_port_is_8443(self) -> None:
        ts, runner = tailscale({
            self.serve_key(): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        assert ts.publish(8765).url == f"https://{NAME}:8443"

    def test_port_443_has_no_port_in_the_url(self) -> None:
        ts, _ = tailscale({
            self.serve_key(443): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        assert ts.publish(8765, 443).url == f"https://{NAME}"

    def test_an_occupied_public_port_is_not_overwritten_without_force(self) -> None:
        busy = json.dumps({"Web": {
            f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9000"}}}}})
        ts, runner = tailscale({
            ("serve", "status", "--json"): CommandOutput(0, busy),
            self.serve_key(443): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        result = ts.publish(8765, 443)
        assert (result.ok, result.code, result.detail) == (False, "port_in_use",
                                                            "http://127.0.0.1:9000")
        assert not any("--bg" in c[0] for c in runner.calls)  # nothing was changed
        assert ts.conflict(8765, 443) == "http://127.0.0.1:9000"
        forced = ts.publish(8765, 443, force=True)
        assert forced.ok and any("--bg" in c[0] for c in runner.calls)

    def test_our_own_entry_on_the_port_is_not_a_conflict(self) -> None:
        ours = json.dumps({"Web": {
            f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}})
        ts, _ = tailscale({
            ("serve", "status", "--json"): CommandOutput(0, ours),
            self.serve_key(): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        assert ts.publish(8765, 8443).ok

    def test_missing_tool(self) -> None:
        ts, runner = tailscale({}, locate=lambda: None)
        assert ts.publish(8765).code == "tool_missing"
        assert runner.calls == []
        ts, _ = tailscale({self.serve_key(): FileNotFoundError()})
        assert ts.publish(8765).code == "tool_missing"

    def test_timeout(self) -> None:
        ts, _ = tailscale({self.serve_key(): subprocess.TimeoutExpired("tailscale", 15)})
        assert ts.publish(8765).code == "timeout"

    def test_access_denied_maps_to_the_operator_hint_case(self) -> None:
        ts, _ = tailscale({self.serve_key(): CommandOutput(1, "", "Access denied: ...")})
        result = ts.publish(8765)
        assert not result.ok and result.code == "access_denied"

    def test_https_disabled(self) -> None:
        ts, _ = tailscale({
            self.serve_key(): CommandOutput(1, "", "HTTPS is not enabled on your tailnet")
        })
        assert ts.publish(8765).code == "https_disabled"
        assert DNS_ADMIN_URL.startswith("https://login.tailscale.com/")

    def test_logged_out_backend_is_not_connected(self) -> None:
        stopped = json.dumps({"BackendState": "NeedsLogin", "Self": {"DNSName": NAME + "."}})
        ts, _ = tailscale({
            self.serve_key(): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, stopped),
        })
        assert ts.publish(8765).code == "not_connected"

    def test_unreadable_status_after_publish(self) -> None:
        ts, _ = tailscale({
            self.serve_key(): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, "{}"),
        })
        assert ts.publish(8765).code == "no_dns_name"

    def test_unpublish_takes_the_public_port(self) -> None:
        ts, runner = tailscale({("serve", "--https=8443", "off"): CommandOutput(0)})
        assert ts.unpublish(8443).ok
        assert runner.calls[0][0][1:] == ["serve", "--https=8443", "off"]
        assert ts.unpublish().ok  # default 8443 too

    def test_published_reads_serve_status(self) -> None:
        serve = json.dumps({"Web": {
            f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}})
        ts, _ = tailscale({("serve", "status", "--json"): CommandOutput(0, serve)})
        assert ts.published(8765, 8443) == f"https://{NAME}:8443"
        assert ts.published(8765, 443) is None
        ts, _ = tailscale({("serve", "status", "--json"): CommandOutput(1, "", "err")})
        assert ts.published(8765, 8443) is None
        assert tailscale({}, locate=lambda: None)[0].published(8765, 8443) is None
