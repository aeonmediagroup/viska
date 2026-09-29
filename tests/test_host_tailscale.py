"""Host mode B5: publishing on the tailnet with `tailscale serve` (Qt-free logic)."""

from __future__ import annotations

import json
import subprocess

import pytest

from viska.host.tailscale import (
    DNS_ADMIN_URL,
    OPERATOR_COMMAND,
    CommandOutput,
    Tailscale,
    classify_error,
    operator_hint,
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

    def test_published_url_is_found_by_the_loopback_target(self) -> None:
        serve = json.dumps({"Web": {
            f"{NAME}:8765": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}},
            f"{NAME}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9000"}}},
        }})
        assert parse_published_url(serve, 8765) == f"https://{NAME}:8765"
        assert parse_published_url(serve, 9000) == f"https://{NAME}"
        assert parse_published_url(serve, 1234) is None
        assert parse_published_url("{}", 8765) is None
        assert parse_published_url("nope", 8765) is None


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
    def serve_key(self, port: int) -> tuple[str, ...]:
        return ("serve", "--bg", f"--https={port}", f"http://127.0.0.1:{port}")

    def test_publish_runs_the_documented_command_and_reads_the_name(self) -> None:
        ts, runner = tailscale({
            self.serve_key(8765): CommandOutput(0, "Available within your tailnet"),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        result = ts.publish(8765)
        assert result.ok and result.url == f"https://{NAME}:8765"
        assert runner.calls[0][0] == ["/usr/bin/tailscale", *self.serve_key(8765)]
        assert runner.calls[0][1] > 0  # a timeout is always set

    def test_port_443_has_no_port_in_the_url(self) -> None:
        ts, _ = tailscale({
            self.serve_key(443): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, STATUS),
        })
        assert ts.publish(443).url == f"https://{NAME}"

    def test_missing_tool(self) -> None:
        ts, runner = tailscale({}, locate=lambda: None)
        assert ts.publish(8765).code == "tool_missing"
        assert runner.calls == []
        ts, _ = tailscale({self.serve_key(8765): FileNotFoundError()})
        assert ts.publish(8765).code == "tool_missing"

    def test_timeout(self) -> None:
        ts, _ = tailscale({self.serve_key(8765): subprocess.TimeoutExpired("tailscale", 15)})
        assert ts.publish(8765).code == "timeout"

    def test_access_denied_maps_to_the_operator_hint_case(self) -> None:
        ts, _ = tailscale({self.serve_key(8765): CommandOutput(1, "", "Access denied: ...")})
        result = ts.publish(8765)
        assert not result.ok and result.code == "access_denied"

    def test_https_disabled(self) -> None:
        ts, _ = tailscale({
            self.serve_key(8765): CommandOutput(1, "", "HTTPS is not enabled on your tailnet")
        })
        assert ts.publish(8765).code == "https_disabled"
        assert DNS_ADMIN_URL.startswith("https://login.tailscale.com/")

    def test_logged_out_backend_is_not_connected(self) -> None:
        stopped = json.dumps({"BackendState": "NeedsLogin", "Self": {"DNSName": NAME + "."}})
        ts, _ = tailscale({
            self.serve_key(8765): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, stopped),
        })
        assert ts.publish(8765).code == "not_connected"

    def test_unreadable_status_after_publish(self) -> None:
        ts, _ = tailscale({
            self.serve_key(8765): CommandOutput(0),
            ("status", "--json"): CommandOutput(0, "{}"),
        })
        assert ts.publish(8765).code == "no_dns_name"

    def test_unpublish_command(self) -> None:
        ts, runner = tailscale({("serve", "--https=8765", "off"): CommandOutput(0)})
        assert ts.unpublish(8765).ok
        assert runner.calls[0][0][1:] == ["serve", "--https=8765", "off"]

    def test_published_reads_serve_status(self) -> None:
        serve = json.dumps({"Web": {
            f"{NAME}:8765": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}})
        ts, _ = tailscale({("serve", "status", "--json"): CommandOutput(0, serve)})
        assert ts.published(8765) == f"https://{NAME}:8765"
        ts, _ = tailscale({("serve", "status", "--json"): CommandOutput(1, "", "err")})
        assert ts.published(8765) is None
        assert tailscale({}, locate=lambda: None)[0].published(8765) is None
