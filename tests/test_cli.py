"""S0-5: CLI verbs — parsing and delivery to the running instance."""

import json
import sys
import uuid

import pytest

from viska import cli
from viska.core.ipc import SingleInstance


class TestParser:
    @pytest.mark.parametrize("verb", cli.VERBS)
    def test_each_verb_flag(self, verb) -> None:
        args = cli.build_parser().parse_args([f"--{verb}"])
        assert cli.picked_verb(args) == verb

    def test_no_flags_means_run_gui(self) -> None:
        args = cli.build_parser().parse_args([])
        assert cli.picked_verb(args) is None

    def test_verbs_are_mutually_exclusive(self, capsys) -> None:
        with pytest.raises(SystemExit) as excinfo:
            cli.build_parser().parse_args(["--toggle", "--stop"])
        assert excinfo.value.code == 2

    def test_version_flag(self, capsys) -> None:
        with pytest.raises(SystemExit) as excinfo:
            cli.build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert "viska" in capsys.readouterr().out

    def test_help_mentions_meeting_and_is_not_linux_only(self) -> None:
        help_text = cli.build_parser().format_help()
        assert "Linux" not in help_text
        assert "viska meeting" in help_text

    def test_meeting_help_describes_every_argument(self) -> None:
        help_text = cli.build_meeting_parser().format_help()
        for token in ("file", "--speakers", "--no-speakers", "--format", "--output"):
            assert token in help_text
        assert "recording to transcribe" in help_text
        assert "output transcript format" in help_text
        assert "write transcript to this file" in help_text


class TestDelivery:
    def test_verb_reaches_primary_via_local_socket(self, qapp, qtbot, monkeypatch) -> None:
        if sys.platform == "win32":
            pytest.skip("same-thread QLocalServer blocks Windows named-pipe acceptance")
        monkeypatch.setattr(cli, "_deliver_dbus", lambda verb: False)
        name = f"viska-test-{uuid.uuid4().hex}"
        primary = SingleInstance(name)
        try:
            assert primary.acquire()
            with qtbot.waitSignal(primary.verbReceived, timeout=2000) as blocker:
                assert cli.deliver_verb("toggle", socket_name=name)
            assert blocker.args == ["toggle"]
        finally:
            primary.release()

    def test_delivery_fails_without_instance(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr(cli, "_deliver_dbus", lambda verb: False)
        assert not cli.deliver_verb("toggle", socket_name=f"viska-test-{uuid.uuid4().hex}")


class TestMain:
    def test_status_not_running_does_not_start_gui(self, qapp, monkeypatch, capsys) -> None:
        monkeypatch.setattr(cli, "request_status", lambda: None)
        assert cli.main(["--status"]) == 3
        assert json.loads(capsys.readouterr().out) == {"state": "not_running"}

    def test_status_prints_running_instance(self, qapp, monkeypatch, capsys) -> None:
        status = '{"state":"idle","language":"sv","engine":"local","version":"0"}'
        monkeypatch.setattr(cli, "request_status", lambda: status)
        assert cli.main(["--status"]) == 0
        assert capsys.readouterr().out.strip() == status

    def test_verb_exit_codes(self, qapp, monkeypatch, capsys) -> None:
        monkeypatch.setattr(cli, "deliver_verb", lambda verb, socket_name=None: True)
        assert cli.main(["--toggle"]) == 0

        monkeypatch.setattr(cli, "deliver_verb", lambda verb, socket_name=None: False)
        assert cli.main(["--stop"]) == 1
        assert "no running instance" in capsys.readouterr().err
