"""Isolated packaged-runtime smoke test used by the Windows installer CI."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import wave
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any, cast

from viska import __version__

log = logging.getLogger("viska.smoke")


def _read_test_wav(path: Path) -> Any:
    """Read the known 16 kHz mono PCM16 fixture without touching a microphone."""
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        if (
            wav.getnchannels() != 1
            or wav.getsampwidth() != 2
            or wav.getframerate() != 16_000
        ):
            raise ValueError("unsupported test WAV format")
        frames = wav.readframes(wav.getnframes())
    audio = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if audio.size == 0:
        raise ValueError("empty test WAV")
    return audio


def _peak_process_memory_mib() -> float | None:
    """Return peak resident/working-set memory using platform-native units."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            get_current_process = ctypes.windll.kernel32.GetCurrentProcess
            get_current_process.argtypes = []
            get_current_process.restype = wintypes.HANDLE
            get_process_memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
            get_process_memory_info.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            get_process_memory_info.restype = wintypes.BOOL
            process = get_current_process()
            ok = get_process_memory_info(process, ctypes.byref(counters), counters.cb)
            if ok:
                return round(counters.PeakWorkingSetSize / (1024 * 1024), 3)
        except Exception:
            return None
        return None
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(float(peak) / divisor, 3)
    except (ImportError, OSError):
        return None


def _write_report(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
        delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
        json.dump(report, temporary, indent=2, sort_keys=True)
        temporary.write("\n")
    try:
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _run_engine_workload(model_path: Path, audio: Any, language: str) -> dict[str, Any]:
    from viska.core.engines.fasterwhisper import FasterWhisperEngine
    from viska.core.engines.whispercpp import WhisperCppEngine

    ct2 = model_path.is_dir()
    engine = (
        FasterWhisperEngine(model_path, device="cpu")
        if ct2
        else WhisperCppEngine(model_path, device="cpu")
    )
    result: dict[str, Any] = {
        "engine": engine.id,
        "engine_status": "unavailable",
        "model_load_seconds": 0.0,
        "inference_seconds": [],
        "results_nonempty": [],
    }
    try:
        started = time.perf_counter()
        engine.load()
        result["model_load_seconds"] = round(time.perf_counter() - started, 6)
        if engine.active_accelerator != "cpu":
            raise RuntimeError("CPU smoke test selected another accelerator")
        result["engine_status"] = "ready"
        for _ in range(2):
            started = time.perf_counter()
            transcription = engine.transcribe(audio, language=language)
            elapsed = round(time.perf_counter() - started, 6)
            result["inference_seconds"].append(elapsed)
            result["results_nonempty"].append(bool(transcription.text.strip()))
        if result["results_nonempty"] != [True, True]:
            raise RuntimeError("empty transcription")
        return result
    finally:
        engine.unload()


def run_smoke_test(
    model_path: Path, audio_path: Path, report_path: Path, language: str = "auto"
) -> int:
    """Load QML and run two CPU transcriptions with GGML or a CT2 directory."""
    model_path = Path(model_path)
    audio_path = Path(audio_path)
    report_path = Path(report_path)
    started = time.perf_counter()
    report: dict[str, Any] = {
        "schema_version": 1,
        "version": __version__,
        "success": False,
        "qml_shell_loaded": False,
        "engine": "fasterwhisper" if model_path.is_dir() else "whispercpp",
        "engine_status": "unavailable",
        "model_load_seconds": 0.0,
        "inference_seconds": [],
        "results_nonempty": [],
        "qt_heartbeat_max_gap_ms": None,
        "peak_process_memory_mib": None,
        "total_seconds": 0.0,
        "failure_stage": "validation",
    }
    shell: Any = None
    failure: tuple[str, str] | None = None
    try:
        if not (model_path.is_file() or (model_path / "model.bin").is_file()):
            raise FileNotFoundError
        if not audio_path.is_file():
            raise FileNotFoundError

        # These must be set before the first Qt import in a windowed executable.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ["QT_QUICK_BACKEND"] = "software"

        report["failure_stage"] = "qml_shell"
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication

        from viska.app import ViskaShell
        from viska.core.settings import SettingsService

        QQuickStyle.setStyle("Fusion")
        app = cast(
            QApplication,
            QApplication.instance() or QApplication(["viska", "--smoke-test"]),
        )
        with TemporaryDirectory(prefix="viska-smoke-") as temporary:
            isolated = Path(temporary)
            settings = SettingsService(isolated / "config.json", parent=app)
            smoke_settings = cast(Any, settings)
            smoke_settings._settings.models_dir = str(isolated / "models")
            smoke_settings.hotkeysEnabled = False
            smoke_settings.onboardingDone = True
            smoke_settings.welcomeSeen = True
            smoke_settings.historyEnabled = False
            smoke_settings.recentSegmentsEnabled = False
            smoke_settings.usageTrackingEnabled = False
            smoke_settings.soundCues = False
            smoke_settings.notificationsEnabled = False
            shell = ViskaShell(
                app,
                settings=settings,
                with_tray=False,
                start_hotkeys=False,
                data_dir=isolated,
            )
            report["qml_shell_loaded"] = bool(shell.engine.rootObjects())

            report["failure_stage"] = "audio_decode"
            audio = _read_test_wav(audio_path)
            workload: dict[str, Any] = {}
            worker_error: list[tuple[str, str]] = []

            def run_workload() -> None:
                try:
                    workload.update(_run_engine_workload(model_path, audio, language))
                except Exception as exc:
                    worker_error.append(("engine_workload", type(exc).__name__))

            report["failure_stage"] = "engine_workload"
            heartbeat_times = [time.perf_counter()]
            heartbeat = QTimer(parent=app)
            heartbeat.setInterval(10)
            heartbeat.timeout.connect(lambda: heartbeat_times.append(time.perf_counter()))
            heartbeat.start()
            worker = threading.Thread(target=run_workload, name="viska-smoke", daemon=True)
            worker.start()
            while worker.is_alive():
                app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
                time.sleep(0.001)
            worker.join()
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            heartbeat_times.append(time.perf_counter())
            heartbeat.stop()
            gaps = [
                (current - previous) * 1000
                for previous, current in zip(
                    heartbeat_times, heartbeat_times[1:], strict=False
                )
            ]
            report["qt_heartbeat_max_gap_ms"] = round(max(gaps, default=0.0), 3)
            if worker_error:
                failure = worker_error[0]
            else:
                for field in (
                    "engine",
                    "engine_status",
                    "model_load_seconds",
                    "inference_seconds",
                    "results_nonempty",
                ):
                    report[field] = workload.get(field, report[field])
                report["success"] = bool(
                    report["qml_shell_loaded"]
                    and report["engine_status"] == "ready"
                    and report["results_nonempty"] == [True, True]
                )
                report["failure_stage"] = None if report["success"] else "result_check"
            shell.shutdown()
            shell = None
    except Exception as exc:
        failure = (str(report["failure_stage"]), type(exc).__name__)
    finally:
        if shell is not None:
            with suppress(Exception):
                shell.shutdown()
        if failure is not None:
            report["failure_stage"] = failure[0]
            log.error("smoke_failed stage=%s exception=%s", failure[0], failure[1])
        report["peak_process_memory_mib"] = _peak_process_memory_mib()
        report["total_seconds"] = round(time.perf_counter() - started, 6)
        try:
            _write_report(report_path, report)
        except OSError as exc:
            log.error("smoke_report_write_failed exception=%s", type(exc).__name__)
            return 1
    return 0 if report["success"] else 1
