"""Cohere Transcribe 2 through a CrispASR child process.

CrispASR is a separate, downloaded-on-demand runtime (see ``core/runtimes.py``).
It never loads into the Viska process: ``crispasr --server`` listens on
127.0.0.1 with a random port and a random API key, and Viska talks to it over
HTTP. The key travels in the child's ``CRISPASR_API_KEYS`` environment variable,
never on the command line (where any local user could read it from the process list).
Audio is sent from memory as WAV bytes; nothing is written to disk.

Only the 14 languages the model supports are accepted: there is no automatic
language detection here, and no vocabulary or prompt support.
"""

from __future__ import annotations

import contextlib
import io
import logging
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    SegmentCallback,
    STTEngine,
    TranscribeResult,
    Word,
)
from viska.core.engines.whispercpp import default_threads
from viska.core.models.catalog import CatalogModel, current_platform
from viska.core.runtimes import (
    RuntimePin,
    runtime_executable,
    runtime_for_model,
    runtime_install_dir,
    runtime_installed,
)
from viska.core.startup import no_console_subprocess_kwargs

log = logging.getLogger("viska.cohere")

HEALTH_TIMEOUT_SECONDS = 180.0
HEALTH_POLL_SECONDS = 0.05
STOP_GRACE_SECONDS = 3.0
LOG_TAIL_CHARS = 1600

# STATUS_DLL_NOT_FOUND as the unsigned exit code and as the signed value some APIs give.
_DLL_NOT_FOUND_CODES = frozenset({0xC0000135, -1073741515})
_MISSING_VCRUNTIME = (
    "The Cohere runtime could not start because a Windows component is missing "
    "(the Microsoft Visual C++ runtime). Install the latest Microsoft Visual C++ "
    "Redistributable (x64) and try again."
)

# Started through /bin/sh on POSIX: the real command arrives as "$@", Viska's pid in
# VISKA_PARENT_PID. If Viska disappears (crash, SIGKILL) the server is stopped within
# a second instead of lingering with several GB of model memory.
_ORPHAN_GUARD = (
    '"$@" & child=$!\n'
    "trap 'kill -TERM \"$child\" 2>/dev/null; wait \"$child\"; exit 0' TERM INT HUP\n"
    'while kill -0 "$VISKA_PARENT_PID" 2>/dev/null && kill -0 "$child" 2>/dev/null; '
    "do sleep 1; done\n"
    'kill -TERM "$child" 2>/dev/null; wait "$child"\n'
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wav_bytes(audio: np.ndarray) -> bytes:
    """16-bit PCM mono 16 kHz WAV in memory (same clip and scale as the NVIDIA engines)."""
    pcm = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype(np.int16)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16_000)
        wf.writeframes(pcm16.tobytes())
    return buffer.getvalue()


def _windows_child_env() -> dict[str, str]:
    """Environment for the Windows child: Viska's own folders first on its PATH.

    ``crispasr.exe`` needs MSVCP140, VCRUNTIME140, VCRUNTIME140_1 and VCOMP140, which
    are not in its zip. The frozen app ships them in ``_internal/vcredist``, and Windows
    searches PATH for the DLLs a program imports when System32 has none. Viska's own
    ``os.environ`` is never changed.
    """
    env = dict(os.environ)
    folders: list[str] = []
    seen: set[str] = set()
    bundle = getattr(sys, "_MEIPASS", None)
    # The frozen app ships exactly those four DLLs in _internal/vcredist (see viska.spec).
    vcredist = Path(bundle, "vcredist") if bundle else None
    for candidate in (vcredist, bundle, Path(sys.executable).parent):
        if not candidate:
            continue
        folder = str(candidate)
        if os.path.normcase(folder) in seen or not Path(folder).is_dir():
            continue
        seen.add(os.path.normcase(folder))
        folders.append(folder)
    key = next((name for name in env if name.upper() == "PATH"), "PATH")
    existing = env.get(key, "")
    env[key] = os.pathsep.join([*folders, existing] if existing else folders)
    return env


def _create_kill_on_close_job() -> Any | None:
    """Windows Job Object that kills its processes when its handle closes."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class IoCounters(ctypes.Structure):
        _fields_ = tuple((name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount"))

    class ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    job_object_extended_limit_information = 9
    kill_on_job_close = 0x2000
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        return None
    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = kill_on_job_close
    if not kernel32.SetInformationJobObject(
        handle, job_object_extended_limit_information, ctypes.byref(limits),
        ctypes.sizeof(limits),
    ):
        kernel32.CloseHandle(handle)
        return None
    return handle


def _assign_to_job(job: Any, process: subprocess.Popen[bytes]) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    return bool(kernel32.AssignProcessToJobObject(job, int(getattr(process, "_handle", 0))))


def _close_job(job: Any) -> None:
    if sys.platform != "win32" or job is None:
        return
    import ctypes

    ctypes.WinDLL("kernel32").CloseHandle(job)


class CohereEngine(STTEngine):
    id = "cohere"
    name = "Cohere Transcribe 2"

    def __init__(
        self,
        model_path: Path,
        model: CatalogModel,
        models_directory: Path,
        threads: int = 0,
        device: str = "auto",
    ) -> None:
        self._model_path = model_path
        self._model = model
        self._models_directory = models_directory
        self._threads = threads
        self._device = device
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._client: httpx.Client | None = None
        self._job: Any = None
        self._port = 0
        self._api_key = ""
        self._pin: RuntimePin | None = None
        self.initial_prompt = ""  # present for the shared status code, never sent
        self.requested_accelerator = device
        metal = current_platform() == "darwin-arm64" and device != "cpu"
        self.active_accelerator = "metal" if metal else "cpu"
        self.accelerator_device = ""
        self.accelerator_driver = ""
        self.accelerator_fallback = ""

    # -- state ---------------------------------------------------------------

    @property
    def port(self) -> int:
        return self._port

    @property
    def is_loaded(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None and self._client is not None

    def _log_path(self) -> Path | None:
        return runtime_install_dir(self._pin, self._models_directory) / "server.log" \
            if self._pin is not None else None

    def _log_tail(self) -> str:
        path = self._log_path()
        if path is None:
            return ""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        if self._api_key:
            text = text.replace(self._api_key, "***")
        return text[-LOG_TAIL_CHARS:]

    # -- lifecycle -----------------------------------------------------------

    def load(self) -> None:
        with self._lock:
            if self.is_loaded:
                return
            self._teardown()
            self._start()

    def _start(self) -> None:
        if not self._model_path.exists():
            raise EngineUnavailable(
                f"model file missing: {self._model_path}",
                hint="Download the model from the Models page first.",
            )
        pin = runtime_for_model(self._model)
        if pin is None:
            raise EngineUnavailable(
                "Cohere Transcribe 2 is not available on this computer",
                hint="Choose a Whisper model on the Models page.",
            )
        if not runtime_installed(pin, self._models_directory):
            raise EngineUnavailable(
                "the Cohere runtime is not installed",
                hint=(
                    "Open Speech models and download Cohere Transcribe 2 again; "
                    "Viska then fetches its runtime."
                ),
            )
        self._pin = pin
        install_dir = runtime_install_dir(pin, self._models_directory)
        executable = runtime_executable(pin, self._models_directory)
        self._port = _free_port()
        self._api_key = secrets.token_urlsafe(32)
        threads = self._threads or default_threads()
        cpu_only = self._device == "cpu"
        command = [
            str(executable), "--server", "-m", str(self._model_path),
            "--host", "127.0.0.1", "--port", str(self._port),
            "-t", str(threads),
            "--transcript-mode", "verbatim", "--cache-dir", str(install_dir / "cache"),
        ]
        if cpu_only:
            command.append("-ng")
        (install_dir / "cache").mkdir(parents=True, exist_ok=True)
        log.info(
            "cohere_runtime_start model=%s runtime=%s port=%d threads=%d device=%s",
            self._model.id, pin.id, self._port, threads,
            "cpu" if self.active_accelerator == "cpu" else "gpu",
        )
        log_path = install_dir / "server.log"
        try:
            log_file = log_path.open("wb")
        except OSError as exc:
            raise EngineUnavailable(
                "the Cohere runtime did not start", hint=str(exc)[:LOG_TAIL_CHARS]
            ) from exc
        try:
            proc = self._spawn(command, log_file)
        except OSError as exc:
            raise EngineUnavailable(
                "the Cohere runtime did not start", hint=str(exc).replace(self._api_key, "***")
            ) from exc
        finally:
            log_file.close()
        self._proc = proc
        self._client = httpx.Client(
            base_url=f"http://127.0.0.1:{self._port}",
            headers={"Authorization": f"Bearer {self._api_key}"},
            timeout=httpx.Timeout(300.0, connect=3.0),
            trust_env=False,  # never route loopback traffic through a proxy
        )
        try:
            self._wait_until_healthy(proc)
        except BaseException:
            self._teardown()
            raise

    def _spawn(self, command: list[str], log_file: Any) -> subprocess.Popen[bytes]:
        common: dict[str, Any] = {
            "stdin": subprocess.DEVNULL, "stdout": log_file, "stderr": subprocess.STDOUT,
        }
        if sys.platform == "win32":
            env = _windows_child_env()
            env["CRISPASR_API_KEYS"] = self._api_key
            proc = subprocess.Popen(
                command, env=env, **common, **no_console_subprocess_kwargs()
            )
            # From here on the process handle is returned (and kept by the caller) no
            # matter what: a failing Job Object must never lose track of the child.
            job: Any = None
            try:
                job = _create_kill_on_close_job()
                assigned = job is not None and _assign_to_job(job, proc)
            except Exception as exc:
                log.warning("cohere_job_object_failed %s: %s", type(exc).__name__, exc)
                assigned = False
            if assigned:
                self._job = job
            else:
                log.warning("cohere_job_object_unavailable; the runtime may outlive Viska")
                if job is not None:
                    with contextlib.suppress(Exception):
                        _close_job(job)
            return proc
        env = dict(
            os.environ, VISKA_PARENT_PID=str(os.getpid()), CRISPASR_API_KEYS=self._api_key
        )
        return subprocess.Popen(
            ["/bin/sh", "-c", _ORPHAN_GUARD, "viska-crispasr", *command],
            env=env, start_new_session=True, **common,
        )

    def _wait_until_healthy(self, proc: subprocess.Popen[bytes]) -> None:
        assert self._client is not None
        deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
        while True:
            code = proc.poll()
            if code is not None:
                if code in _DLL_NOT_FOUND_CODES:
                    raise EngineUnavailable(_MISSING_VCRUNTIME, hint=self._log_tail())
                raise EngineUnavailable(
                    "the Cohere runtime did not start", hint=self._log_tail()
                )
            try:
                response = self._client.get("/health", timeout=httpx.Timeout(2.0, connect=1.0))
                if response.status_code == 200 and response.json().get("status") == "ok":
                    return
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
            if time.monotonic() >= deadline:
                raise EngineUnavailable(
                    "the Cohere runtime did not start in time", hint=self._log_tail()
                )
            time.sleep(HEALTH_POLL_SECONDS)

    def unload(self) -> None:
        with self._lock:
            self._teardown()

    def _teardown(self) -> None:
        client, self._client = self._client, None
        proc, self._proc = self._proc, None
        job, self._job = self._job, None
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()
        if proc is not None:
            self._stop_process(proc)
        if job is not None:
            with contextlib.suppress(Exception):
                _close_job(job)

    @staticmethod
    def _stop_process(proc: subprocess.Popen[bytes]) -> None:
        """SIGTERM (Windows: terminate), wait a few seconds, then kill."""
        if proc.poll() is not None:
            return  # already gone; the wrapper stops its server before it exits
        posix_group = sys.platform != "win32"

        def send(sig: int) -> None:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                if posix_group:
                    # The wrapper shell leads its own session: signal it and the server.
                    os.killpg(proc.pid, sig)
                elif sig == signal.SIGTERM:
                    proc.terminate()
                else:
                    proc.kill()

        send(signal.SIGTERM)
        try:
            proc.wait(timeout=STOP_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            send(getattr(signal, "SIGKILL", signal.SIGTERM))
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=STOP_GRACE_SECONDS)

    # -- transcription -------------------------------------------------------

    def transcribe(
        self,
        audio: np.ndarray,
        language: str | None = None,
        on_segment: SegmentCallback | None = None,
    ) -> TranscribeResult:
        client, proc = self._client, self._proc
        if client is None or proc is None:
            raise EngineNotLoaded("call load() first")
        if not language or language == "auto" or not self._model.supports_language(language):
            raise EngineUnavailable(
                f"Cohere Transcribe 2 does not support '{language or 'auto'}'",
                hint="Choose a Whisper model for this language on the Models page.",
            )
        wav = _wav_bytes(audio)
        try:
            response = client.post(
                "/v1/audio/transcriptions",
                files={"file": ("audio.wav", wav, "audio/wav")},
                data={
                    "language": language,
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "word",
                },
            )
        except httpx.HTTPError as exc:
            raise self._request_failed(proc, None, f"{type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise self._request_failed(proc, response.status_code, response.text)
        try:
            payload = response.json()
            segments = _parse_segments(payload)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise EngineUnavailable(
                "Cohere Transcribe 2 returned an unreadable answer",
                hint=response.text[:400].replace(self._api_key, "***"),
            ) from exc
        if on_segment is not None:
            for segment in segments:
                on_segment(segment)
        return TranscribeResult(segments, language=language)

    def _request_failed(
        self, proc: subprocess.Popen[bytes], status: int | None, detail: str
    ) -> EngineUnavailable:
        # A crash can be noticed on the socket a moment before the exit status is.
        exited = proc.poll() is not None
        if not exited and status is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=1.0)
            exited = proc.poll() is not None
        if exited:
            hint = self._log_tail()
            with self._lock:
                if self._proc is proc:
                    self._teardown()
            return EngineUnavailable("the Cohere runtime stopped", hint=hint)
        shown = f"HTTP {status}" if status is not None else "no answer"
        return EngineUnavailable(
            f"Cohere Transcribe 2 failed ({shown})",
            hint=detail[:400].replace(self._api_key, "***"),
        )


def _parse_segments(payload: Any) -> list[Segment]:
    top_words = payload.get("words") if isinstance(payload, dict) else None
    segments: list[Segment] = []
    for raw in payload.get("segments") or []:
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        start_ms = round(float(raw["start"]) * 1000)
        end_ms = round(float(raw["end"]) * 1000)
        raw_words = raw.get("words")
        if raw_words is None and top_words:
            # OpenAI-style answers list the words once, at the top level.
            raw_words = [
                w for w in top_words
                if start_ms <= round(float(w["start"]) * 1000) < max(end_ms, start_ms + 1)
            ]
        words = tuple(
            Word(str(w["word"]).strip(), round(float(w["start"]) * 1000),
                 round(float(w["end"]) * 1000))
            for w in (raw_words or [])
            if str(w["word"]).strip()
        )
        segments.append(Segment(text, start_ms, end_ms, words))
    return segments
