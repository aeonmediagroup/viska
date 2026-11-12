"""Release 0.8 backend integration regressions."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
import pytest

from viska.core.delivery import FinalizationPipeline
from viska.core.mediapause import MediaPause
from viska.core.proofread.ollama import OllamaProofreader, pick_local_model
from viska.core.settings import SettingsService, _coerced
from viska.core.statusfile import remove_status, write_status
from viska.core.textrules import apply_replacements


@pytest.mark.parametrize("names,wanted", [
    (["gemma4:e4b", "gemma4:12b"], "gemma4:e4b"),
    (["gemma4:12b", "gemma3:12b"], "gemma4:12b"),
    (["gemma4:z", "gemma4:a"], "gemma4:a"),
    (["gemma4:e2b", "gemma3:12b"], "gemma3:12b"),
    (["gemma3:4b", "gemma3:latest"], "gemma3:4b"),
    (["gemma3"], "gemma3"),
    (["gemma3:latest"], "gemma3:latest"),
    (["gemma4:e2b", "other"], "gemma4:e4b"),
    ([], "gemma4:e4b"),
])
def test_pick_model(names, wanted):
    assert pick_local_model(names) == wanted


def test_local_ollama_think_false_and_installed_model():
    bodies = []

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma3:4b"}]})
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text=json.dumps({"message": {"content": "Hello"},
                                                      "done": True}) + "\n")

    provider = OllamaProofreader(transport=httpx.MockTransport(respond),
                                 base_url="http://local-test:11434")
    try:
        assert provider.proofread("hello", "grammar").text == "Hello"
        assert bodies[0]["model"] == "gemma3:4b"
        assert bodies[0]["think"] is False
    finally:
        provider.close()


def test_settings_validation_and_properties(qapp, tmp_path):
    settings = _coerced({"replacements": [{"from": "  abc ", "to": ""},
                                         {"from": "", "to": "bad"}],
                         "vocabulary": ["Name", " Name ", "", "x" * 61],
                         "post_command": "x" * 501})
    assert settings.replacements == [{"from": "abc", "to": ""}]
    assert settings.vocabulary == ["Name"]
    assert len(settings.post_command) == 500
    service = SettingsService(tmp_path / "config.json")
    service.vocabularyText = "Ada, Grace\nAda"
    assert service.vocabulary_value() == ["Ada", "Grace"]
    assert service.addReplacement("  dictation  ", "name")
    assert service.setReplacement(0, "dictation", "NAME")
    assert apply_replacements("dictation", service.replacements_value()) == "NAME"
    service.removeReplacement(0)
    assert service.replacements_value() == []
    assert service.pauseMediaSupported is (sys.platform == "linux")


def test_post_command_success_failure_timeout(qapp, tmp_path, qtbot):
    from test_delivery import FakeProofreader

    settings = SettingsService(tmp_path / "settings.json")
    proof = FakeProofreader(settings)
    pipeline = FinalizationPipeline(settings, proof)
    results = []
    notices = []
    pipeline.finalText.connect(results.append)
    pipeline.statusChanged.connect(notices.append)
    for command, wanted, timeout in (("tr a-z A-Z", "HELLO", 5000),
                                     ("exit 1", "hello", 5000),
                                     ("sleep 30", "hello", 40)):
        settings.postCommand = command
        pipeline.command_timeout_ms = timeout
        with qtbot.waitSignal(pipeline.finalText, timeout=2000):
            pipeline.finalize("hello")
        assert results[-1] == wanted
    assert len(notices) == 2
    pipeline.shutdown()


def test_linux_statusfile_content_free(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    write_status("listening", "sv")
    path = tmp_path / "viska" / "status.json"
    assert json.loads(path.read_text()) == {
        "text": "", "alt": "listening", "class": "listening",
        "tooltip": "Viska: listening (sv)",
    }
    remove_status()
    assert not path.exists()


def test_mpris_resumes_only_its_paused_players(monkeypatch):
    from viska.core import mediapause

    monkeypatch.setattr(mediapause.sys, "platform", "linux")

    class Bus:
        statuses = {"org.mpris.MediaPlayer2.playing": "Playing",
                    "org.mpris.MediaPlayer2.idle": "Paused",
                    "org.mpris.MediaPlayer2.playerctld": "Playing"}
        actions = []

        def players(self, timeout):
            assert timeout == 0.3
            return list(self.statuses)

        def playback_status(self, name, timeout):
            return self.statuses[name]

        def control(self, name, action, timeout):
            self.actions.append((name, action))
            self.statuses[name] = "Paused" if action == "Pause" else "Playing"

    bus = Bus()
    media = MediaPause(bus)
    media.pause()
    media._worker.join(timeout=1)
    media.resume()
    for _ in range(100):
        if len(bus.actions) == 2:
            break
        time.sleep(0.01)
    assert bus.actions == [("org.mpris.MediaPlayer2.playing", "Pause"),
                           ("org.mpris.MediaPlayer2.playing", "Play")]


def test_app_imports_without_linux_only_modules() -> None:
    """Viska must start on Windows and macOS, where jeepney, evdev and
    secretstorage are not installed (0.8.0 imported jeepney at module level)."""
    import subprocess
    import sys

    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in ('jeepney', 'evdev', 'secretstorage'):\n"
        "            raise ModuleNotFoundError(name)\n"
        "sys.meta_path.insert(0, Block())\n"
        "import viska.app, viska.cli, viska.core.dictation, viska.core.mediapause\n"
        "import viska.core.inject.modifier_guard as guard\n"
        "assert guard.wait_for_modifiers_released(0.1) is True\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            timeout=120, env={**__import__("os").environ,
                                              "QT_QPA_PLATFORM": "offscreen"})
    assert result.returncode == 0 and "ok" in result.stdout, result.stderr[-600:]
