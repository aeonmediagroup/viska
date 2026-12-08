"""CohereEngine against a stub "crispasr" executable (no network, no real binary)."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import numpy as np
import pytest

import viska.core.engines.cohere as cohere_mod
from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    Word,
)
from viska.core.engines.cohere import CohereEngine
from viska.core.models.catalog import CatalogModel, ModelLicense
from viska.core.models.registry import sidecar_path
from viska.core.runtimes import RuntimePin, runtime_install_dir, runtime_model

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the stub executable is a POSIX shebang script"
)

SRC = Path(__file__).resolve().parent.parent / "src"

STUB = '''\
#!{python}
"""Stand-in for `crispasr --server`: health, auth and one transcription route."""
import email.parser
import email.policy
import io
import json
import os
import sys
import time
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

args = sys.argv[1:]
def opt(name):
    return args[args.index(name) + 1] if name in args else None

port = int(opt("--port"))
key = os.environ["CRISPASR_API_KEYS"]
cache = opt("--cache-dir")
home = os.path.dirname(cache)
with open(os.path.join(home, "stub.pid"), "w") as fh:
    fh.write(str(os.getpid()))
with open(os.path.join(home, "argv.json"), "w") as fh:
    json.dump(args, fh)
with open(os.path.join(home, "key.txt"), "w") as fh:
    fh.write(key)
if os.environ.get("STUB_PRINT_ARGV"):
    print("leaky banner", sys.argv, key, file=sys.stderr, flush=True)
if os.environ.get("STUB_EXIT_AT_START"):
    sys.exit(3)
started = time.monotonic()
delay = float(os.environ.get("STUB_DELAY", "0"))

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        if self.headers.get("Authorization") == "Bearer " + key:
            return True
        self.reply(401, {{"error": "unauthorized"}})
        return False

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == "/health":
            ready = time.monotonic() - started >= delay
            self.reply(200, {{"status": "ok" if ready else "loading"}})
        else:
            self.reply(404, {{}})

    def do_POST(self):
        if not self.authorized():
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if os.environ.get("STUB_DIE_ON_TRANSCRIBE"):
            os._exit(1)
        if os.environ.get("STUB_HTTP_ERROR"):
            self.reply(int(os.environ["STUB_HTTP_ERROR"]), {{"error": "boom " + key}})
            return
        message = email.parser.BytesParser(policy=email.policy.default).parsebytes(
            b"Content-Type: " + self.headers["Content-Type"].encode() + b"\\r\\n\\r\\n" + body)
        fields, wav_bytes = {{}}, b""
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "file":
                wav_bytes = part.get_payload(decode=True)
            else:
                fields[name] = part.get_content()
        with wave.open(io.BytesIO(wav_bytes)) as wf:
            heard = (f"heard {{wf.getnframes() / wf.getframerate():.2f}}s "
                     f"{{wf.getframerate()}}Hz {{wf.getnchannels()}}ch "
                     f"{{wf.getsampwidth() * 8}}bit")
            peak = int(max(abs(int.from_bytes(wf.readframes(wf.getnframes())[i:i + 2],
                                              "little", signed=True))
                           for i in range(0, 2 * min(wf.getnframes(), 8), 2)))
        self.reply(200, {{
            "text": "ignored",
            "segments": [
                {{"text": " " + heard + f" peak={{peak}} lang={{fields.get('language')}} "
                          f"fmt={{fields.get('response_format')}} "
                          f"gran={{fields.get('timestamp_granularities[]')}} ",
                  "start": 0.0, "end": 1.2344,
                  "words": [
                      {{"word": " heard ", "start": 0.0004, "end": 0.5006}},
                      {{"word": "  ", "start": 0.5, "end": 0.6}},
                      {{"word": "words", "start": 0.7, "end": 1.2344}},
                  ]}},
                {{"text": "   ", "start": 1.3, "end": 1.4, "words": []}},
                {{"text": "second", "start": 2.0, "end": 3.0,
                  "words": [{{"word": "second", "start": 2.0, "end": 3.0}}]}},
            ],
        }})

HTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A fake installed runtime plus a GGUF, wired in as this computer's pin."""
    pin = RuntimePin(
        id="crispasr-stub", runtime="crispasr", version="0.0.1", platform="darwin-arm64",
        requires=(), url="https://example.org/x.tar.gz", sha256="0" * 64, size_bytes=1,
        executable="stub/crispasr", license=ModelLicense("MIT", ""),
    )
    models = tmp_path / "models"
    install = runtime_install_dir(pin, models)
    exe = install / pin.executable
    exe.parent.mkdir(parents=True)
    exe.write_text(STUB.format(python=sys.executable))
    exe.chmod(0o755)
    sidecar_path(runtime_model(pin), models).write_text('{"file_count": 1}')
    gguf = models / "cohere-test.gguf"
    gguf.write_bytes(b"gguf")
    monkeypatch.setattr(cohere_mod, "runtime_for_model", lambda model: pin)
    return pin, models, gguf, install


def make_model(languages: tuple[str, ...] = ("en", "fr", "ja", "zh")) -> CatalogModel:
    return CatalogModel(
        id="cohere-test", name="Cohere Test", engine="cohere", format="gguf-q8_0",
        languages=languages, tier="small", recommended=False,
        url="https://example.org/m.gguf", sha256="0" * 64, size_bytes=4,
        license=ModelLicense("Apache-2.0", ""), runtime="crispasr",
    )


@pytest.fixture
def engine(runtime):
    _pin, models, gguf, _install = runtime
    eng = CohereEngine(gguf, make_model(), models, threads=3, device="auto")
    yield eng
    eng.unload()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _stub_pid(install: Path) -> int:
    return int((install / "stub.pid").read_text())


def one_second() -> np.ndarray:
    return np.zeros(16_000, dtype=np.float32)


class TestLoad:
    def test_load_waits_for_health_and_builds_the_command(
        self, engine, runtime, monkeypatch
    ) -> None:
        _pin, _models, gguf, install = runtime
        monkeypatch.setenv("STUB_DELAY", "0.6")
        started = time.monotonic()
        engine.load()
        assert time.monotonic() - started >= 0.5  # "loading" answers are not enough
        assert engine.is_loaded
        argv = json.loads((install / "argv.json").read_text())
        assert argv[0] == "--server"
        assert argv[argv.index("-m") + 1] == str(gguf)
        assert argv[argv.index("--host") + 1] == "127.0.0.1"
        assert argv[argv.index("--port") + 1] == str(engine.port)
        assert argv[argv.index("-t") + 1] == "3"
        assert argv[argv.index("--transcript-mode") + 1] == "verbatim"
        assert argv[argv.index("--cache-dir") + 1] == str(install / "cache")
        assert "--api-keys" not in argv
        key = (install / "key.txt").read_text()
        assert len(key) >= 32 and key == engine._api_key
        assert key not in argv  # the key reaches the child only through its environment
        assert "-ng" not in argv
        assert argv[argv.index("--port") + 1] != "0"

    def test_cpu_device_adds_no_gpu_flag(self, runtime) -> None:
        _pin, models, gguf, install = runtime
        eng = CohereEngine(gguf, make_model(), models, device="cpu")
        try:
            eng.load()
            argv = json.loads((install / "argv.json").read_text())
            assert "-ng" in argv
            assert eng.active_accelerator == "cpu" and eng.requested_accelerator == "cpu"
        finally:
            eng.unload()

    def test_fresh_port_and_key_at_every_start(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        engine.load()
        first = (install / "key.txt").read_text()
        engine.unload()
        engine.load()
        second = (install / "key.txt").read_text()
        assert first != second

    def test_load_is_idempotent(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        engine.load()
        pid = _stub_pid(install)
        engine.load()
        assert _stub_pid(install) == pid and engine.is_loaded

    def test_attributes_for_status_code(self, engine) -> None:
        assert engine.id == "cohere" and engine.name == "Cohere Transcribe 2"
        assert engine.initial_prompt == ""
        assert engine.accelerator_device == "" and engine.accelerator_fallback == ""
        assert engine.active_accelerator in ("metal", "cpu")

    def test_server_requires_the_api_key(self, engine) -> None:
        engine.load()
        base = f"http://127.0.0.1:{engine.port}"
        assert httpx.get(f"{base}/health", trust_env=False).status_code == 401
        wrong = {"Authorization": "Bearer nope"}
        assert httpx.get(f"{base}/health", headers=wrong, trust_env=False).status_code == 401
        assert engine._client is not None and engine._client.get("/health").status_code == 200
        assert engine._client.trust_env is False

    def test_key_and_command_never_reach_the_log(self, engine, caplog, monkeypatch) -> None:
        monkeypatch.setenv("STUB_HTTP_ERROR", "500")
        with caplog.at_level(logging.DEBUG):
            engine.load()
            key = engine._api_key
            with pytest.raises(EngineUnavailable) as caught:
                engine.transcribe(one_second(), "en")
        text = "\n".join(
            f"{r.getMessage()} {r.args!r} {r.exc_text or ''}" for r in caplog.records)
        assert "cohere_runtime_start model=cohere-test runtime=crispasr-stub" in text
        assert f"port={engine.port}" in text and "threads=3" in text
        assert key not in text
        assert "--api-keys" not in text and "--transcript-mode" not in text
        # The stub echoes the key in its error body; it is scrubbed from the hint.
        assert key not in caught.value.hint and key not in str(caught.value)

    def test_key_is_in_the_child_environment_not_on_the_command_line(
        self, runtime, monkeypatch
    ) -> None:
        _pin, models, gguf, _install = runtime
        seen: dict = {}
        real_popen = subprocess.Popen

        def spy(command, **kwargs):
            seen["command"], seen["env"] = list(command), kwargs.get("env") or {}
            return real_popen(command, **kwargs)

        monkeypatch.setattr(cohere_mod.subprocess, "Popen", spy)
        monkeypatch.delenv("CRISPASR_API_KEYS", raising=False)
        eng = CohereEngine(gguf, make_model(), models)
        try:
            eng.load()
            assert seen["env"]["CRISPASR_API_KEYS"] == eng._api_key
            assert all(eng._api_key not in part for part in seen["command"])
            assert "--api-keys" not in seen["command"]
            assert "CRISPASR_API_KEYS" not in os.environ  # Viska's own environment
        finally:
            eng.unload()

    def test_missing_gguf(self, runtime) -> None:
        _pin, models, gguf, _install = runtime
        eng = CohereEngine(gguf.with_name("gone.gguf"), make_model(), models)
        with pytest.raises(EngineUnavailable, match="model file missing") as caught:
            eng.load()
        assert caught.value.hint == "Download the model from the Models page first."

    def test_unavailable_platform(self, runtime, monkeypatch) -> None:
        _pin, models, gguf, _install = runtime
        monkeypatch.setattr(cohere_mod, "runtime_for_model", lambda model: None)
        eng = CohereEngine(gguf, make_model(), models)
        with pytest.raises(EngineUnavailable) as caught:
            eng.load()
        assert str(caught.value) == "Cohere Transcribe 2 is not available on this computer"
        assert caught.value.hint == "Choose a Whisper model on the Models page."

    def test_runtime_not_installed(self, runtime) -> None:
        pin, models, gguf, install = runtime
        (install / pin.executable).unlink()
        eng = CohereEngine(gguf, make_model(), models)
        with pytest.raises(EngineUnavailable) as caught:
            eng.load()
        assert str(caught.value) == "the Cohere runtime is not installed"
        assert caught.value.hint == (
            "Open Speech models and download Cohere Transcribe 2 again; "
            "Viska then fetches its runtime."
        )

    def test_process_exits_before_health(self, engine, monkeypatch) -> None:
        monkeypatch.setenv("STUB_EXIT_AT_START", "1")
        monkeypatch.setenv("STUB_PRINT_ARGV", "1")
        with pytest.raises(EngineUnavailable) as caught:
            engine.load()
        assert str(caught.value) == "the Cohere runtime did not start"
        assert "leaky banner" in caught.value.hint
        assert "--server" in caught.value.hint  # the stub printed its argv and its key ...
        assert engine._api_key not in caught.value.hint  # ... but the key is scrubbed
        assert not engine.is_loaded

    def test_health_timeout_kills_the_process(self, engine, runtime, monkeypatch) -> None:
        _pin, _models, _gguf, install = runtime
        monkeypatch.setenv("STUB_DELAY", "60")
        monkeypatch.setattr(cohere_mod, "HEALTH_TIMEOUT_SECONDS", 0.6)
        with pytest.raises(EngineUnavailable) as caught:
            engine.load()
        assert str(caught.value) == "the Cohere runtime did not start in time"
        assert _wait_gone(_stub_pid(install), 5)
        assert not engine.is_loaded

    def test_server_log_is_truncated_at_each_start(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        (install / "server.log").write_text("old noise " * 50)
        engine.load()
        assert "old noise" not in (install / "server.log").read_text()


class TestTranscribe:
    def test_not_loaded(self, engine) -> None:
        with pytest.raises(EngineNotLoaded):
            engine.transcribe(one_second(), "en")

    @pytest.mark.parametrize("language", ["sv", "auto", None, "", "ru", "multi"])
    def test_language_rejection(self, engine, language) -> None:
        engine.load()
        with pytest.raises(EngineUnavailable) as caught:
            engine.transcribe(one_second(), language)
        shown = language or "auto"
        assert str(caught.value) == f"Cohere Transcribe 2 does not support '{shown}'"
        assert caught.value.hint == "Choose a Whisper model for this language on the Models page."

    def test_audio_is_sent_as_pcm16_mono_16k_wav(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        engine.load()
        audio = np.concatenate([np.full(8_000, 2.0, np.float32), np.zeros(16_000, np.float32)])
        result = engine.transcribe(audio, "en")
        text = result.segments[0].text
        assert "heard 1.50s 16000Hz 1ch 16bit" in text  # 24 000 samples
        assert "peak=32767" in text  # clipped to ±1.0 before scaling
        assert "lang=en fmt=verbose_json gran=word" in text
        # Nothing was written to disk besides the stub's own bookkeeping.
        assert not list(install.rglob("*.wav"))

    def test_word_parsing(self, engine) -> None:
        engine.load()
        seen: list[Segment] = []
        result = engine.transcribe(one_second(), "ja", on_segment=seen.append)
        assert result.language == "ja"
        assert [s.text.split(" peak")[0] for s in result.segments] == ["heard 1.00s 16000Hz "
                                                                       "1ch 16bit", "second"]
        first, second = result.segments
        assert (first.t0_ms, first.t1_ms) == (0, 1234)
        assert first.words == (Word("heard", 0, 501), Word("words", 700, 1234))
        assert second.words == (Word("second", 2000, 3000),)
        assert seen == result.segments  # one callback per segment, blank one skipped
        assert result.text.endswith("second")

    def test_http_error_keeps_the_engine_loaded(self, engine, monkeypatch) -> None:
        monkeypatch.setenv("STUB_HTTP_ERROR", "503")
        engine.load()
        with pytest.raises(EngineUnavailable) as caught:
            engine.transcribe(one_second(), "en")
        assert str(caught.value) == "Cohere Transcribe 2 failed (HTTP 503)"
        assert "boom" in caught.value.hint and len(caught.value.hint) <= 400
        assert engine.is_loaded

    def test_server_dying_mid_request(self, engine, runtime, monkeypatch) -> None:
        _pin, _models, _gguf, install = runtime
        monkeypatch.setenv("STUB_DIE_ON_TRANSCRIBE", "1")
        engine.load()
        with pytest.raises(EngineUnavailable) as caught:
            engine.transcribe(one_second(), "en")
        assert str(caught.value) == "the Cohere runtime stopped"
        assert not engine.is_loaded
        assert _wait_gone(_stub_pid(install), 3)
        with pytest.raises(EngineNotLoaded):
            engine.transcribe(one_second(), "en")


class TestUnload:
    def test_unload_kills_the_process_and_is_idempotent(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        engine.load()
        pid = _stub_pid(install)
        assert _pid_alive(pid)
        engine.unload()
        assert not engine.is_loaded
        assert _wait_gone(pid, 3)
        engine.unload()  # no error the second time
        with pytest.raises(EngineNotLoaded):
            engine.transcribe(one_second(), "en")

    def test_load_after_unload_starts_a_new_server(self, engine, runtime) -> None:
        _pin, _models, _gguf, install = runtime
        engine.load()
        first = _stub_pid(install)
        engine.unload()
        engine.load()
        assert _stub_pid(install) != first and engine.is_loaded
        assert engine.transcribe(one_second(), "en").segments


class _FakeProc:
    """Stands in for a Popen whose exit code is already known."""

    def __init__(self, code: int | None = None) -> None:
        self.returncode = code
        self.pid = 4242
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 1

    kill = terminate

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode or 0


class TestWindowsChild:
    @pytest.fixture
    def win(self, engine, monkeypatch, tmp_path):
        """Pretend to be Windows: record how the child is started."""
        bundle = tmp_path / "bundle"
        exe_dir = tmp_path / "app"
        bundle.mkdir()
        exe_dir.mkdir()
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
        monkeypatch.setattr(sys, "executable", str(exe_dir / "viska.exe"))
        monkeypatch.setattr(cohere_mod, "no_console_subprocess_kwargs", lambda: {})
        started: dict = {}
        fake = _FakeProc()

        def popen(command, **kwargs):
            started["command"], started["kwargs"] = command, kwargs
            return fake

        monkeypatch.setattr(cohere_mod.subprocess, "Popen", popen)
        return engine, started, fake, bundle, exe_dir

    def test_child_path_starts_with_the_bundle_folders(self, win, monkeypatch) -> None:
        engine, started, _fake, bundle, exe_dir = win
        monkeypatch.setenv("PATH", "/other/bin")
        before = dict(os.environ)
        monkeypatch.setattr(cohere_mod, "_create_kill_on_close_job", lambda: None)
        engine._api_key = "test-key-123"
        engine._spawn(["crispasr.exe"], None)
        env = started["kwargs"]["env"]
        path_key = next(k for k in env if k.upper() == "PATH")
        assert env[path_key].split(os.pathsep) == [str(bundle), str(exe_dir), "/other/bin"]
        assert dict(os.environ) == before  # Viska's own environment is untouched
        assert env["CRISPASR_API_KEYS"] == engine._api_key
        assert engine._api_key not in " ".join(started["command"])

    def test_the_shipped_vcredist_folder_comes_first(self, win, monkeypatch) -> None:
        engine, started, _fake, bundle, exe_dir = win
        (bundle / "vcredist").mkdir()
        monkeypatch.setenv("PATH", "/other/bin")
        monkeypatch.setattr(cohere_mod, "_create_kill_on_close_job", lambda: None)
        engine._spawn(["crispasr.exe"], None)
        env = started["kwargs"]["env"]
        path_key = next(k for k in env if k.upper() == "PATH")
        assert env[path_key].split(os.pathsep) == [
            str(bundle / "vcredist"), str(bundle), str(exe_dir), "/other/bin"
        ]

    def test_missing_and_duplicate_folders_are_left_out(self, win, monkeypatch) -> None:
        engine, started, _fake, bundle, exe_dir = win
        monkeypatch.setattr(sys, "_MEIPASS", str(exe_dir), raising=False)
        monkeypatch.setattr(cohere_mod, "_create_kill_on_close_job", lambda: None)
        engine._spawn(["crispasr.exe"], None)
        env = started["kwargs"]["env"]
        path_key = next(k for k in env if k.upper() == "PATH")
        assert env[path_key].split(os.pathsep)[0] == str(exe_dir)
        assert env[path_key].split(os.pathsep).count(str(exe_dir)) == 1
        monkeypatch.delattr(sys, "_MEIPASS")
        monkeypatch.setattr(sys, "executable", str(exe_dir.parent / "missing" / "viska.exe"))
        engine._spawn(["crispasr.exe"], None)
        env = started["kwargs"]["env"]
        assert str(exe_dir.parent / "missing") not in env[
            next(k for k in env if k.upper() == "PATH")].split(os.pathsep)

    def test_a_failing_job_object_keeps_the_process_tracked(
        self, win, monkeypatch, caplog
    ) -> None:
        engine, _started, fake, _bundle, _exe_dir = win
        monkeypatch.setattr(cohere_mod, "_create_kill_on_close_job", lambda: object())

        def boom(job, proc):
            raise OSError("job object refused")

        monkeypatch.setattr(cohere_mod, "_assign_to_job", boom)
        closed: list = []
        monkeypatch.setattr(cohere_mod, "_close_job", closed.append)
        with caplog.at_level(logging.WARNING, logger="viska.cohere"):
            proc = engine._spawn(["crispasr.exe"], None)
        assert proc is fake
        assert engine._job is None and len(closed) == 1
        assert "cohere_job_object_failed" in caplog.text
        # The caller stores the handle, so teardown can still stop the process.
        engine._proc = proc
        engine._teardown()
        assert fake.terminated

    def test_job_creation_failure_also_keeps_the_process(self, win, monkeypatch) -> None:
        engine, _started, fake, _bundle, _exe_dir = win

        def boom():
            raise OSError("no job")

        monkeypatch.setattr(cohere_mod, "_create_kill_on_close_job", boom)
        assert engine._spawn(["crispasr.exe"], None) is fake

    @pytest.mark.parametrize("code", [0xC0000135, 3221225781, -1073741515])
    def test_missing_vc_runtime_has_a_clear_message(self, engine, code) -> None:
        engine._client = httpx.Client()
        try:
            with pytest.raises(EngineUnavailable) as caught:
                engine._wait_until_healthy(_FakeProc(code))  # type: ignore[arg-type]
        finally:
            engine._client.close()
            engine._client = None
        assert str(caught.value) == (
            "The Cohere runtime could not start because a Windows component is missing "
            "(the Microsoft Visual C++ runtime). Install the latest Microsoft Visual C++ "
            "Redistributable (x64) and try again."
        )

    def test_other_exit_codes_keep_the_generic_message(self, engine) -> None:
        engine._client = httpx.Client()
        try:
            with pytest.raises(EngineUnavailable) as caught:
                engine._wait_until_healthy(_FakeProc(1))  # type: ignore[arg-type]
        finally:
            engine._client.close()
            engine._client = None
        assert str(caught.value) == "the Cohere runtime did not start"


def test_orphan_guard_stops_the_server_when_the_parent_dies(runtime, tmp_path) -> None:
    pin, models, gguf, install = runtime
    parent_code = textwrap.dedent(f"""
        import os
        import viska.core.engines.cohere as c
        from pathlib import Path
        from viska.core.models.catalog import CatalogModel, ModelLicense
        from viska.core.runtimes import RuntimePin
        pin = RuntimePin({pin.id!r}, "crispasr", "0.0.1", "darwin-arm64", (), "https://x/y",
                         "0" * 64, 1, {pin.executable!r}, ModelLicense("MIT", ""))
        c.runtime_for_model = lambda model: pin
        model = CatalogModel("cohere-test", "t", "cohere", "gguf", ("en",), "small", False,
                             "https://x/y", "0" * 64, 4, ModelLicense("A", ""),
                             runtime="crispasr")
        engine = c.CohereEngine(Path({str(gguf)!r}), model, Path({str(models)!r}))
        engine.load()
        print("loaded", flush=True)
        os._exit(0)  # no unload, no cleanup: a crashed Viska
    """)
    env = dict(os.environ, PYTHONPATH=str(SRC), QT_QPA_PLATFORM="offscreen")
    completed = subprocess.run(
        [sys.executable, "-c", parent_code], env=env, capture_output=True, text=True,
        timeout=60, check=False,
    )
    assert "loaded" in completed.stdout, completed.stderr
    pid = _stub_pid(install)
    assert _wait_gone(pid, 3), "the orphan guard left the server running"


def test_wav_encoding_helper_matches_the_nvidia_scale() -> None:
    import io
    import wave

    data = cohere_mod._wav_bytes(np.array([0.0, 0.5, -0.5, 3.0, -3.0], dtype=np.float32))
    with wave.open(io.BytesIO(data)) as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (1, 2, 16_000)
        samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2")
    assert list(samples) == [0, 16383, -16383, 32767, -32767]

