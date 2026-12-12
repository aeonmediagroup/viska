"""Meeting transcription, independent of dictation delivery and history."""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import httpx
from PySide6.QtCore import Property, QIODevice, QObject, QSaveFile, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication

from viska.core import diarize, secrets
from viska.core.dictation import DictationService, _resolve_ffmpeg
from viska.core.engines.base import Segment, drop_blank_edges, drop_edge_hallucinations
from viska.core.engines.longform import _plan_long_form_chunks
from viska.core.engines.manager import EngineCancelled, EngineManager, Priority
from viska.core.filechooser import VIDEO_EXTENSIONS, NativeAudioFileChooser
from viska.core.hostclient import host_http_client
from viska.core.models.registry import models_dir
from viska.core.settings import SettingsService
from viska.core.startup import no_console_subprocess_kwargs

if TYPE_CHECKING:
    from viska.core.languages import LanguageController

RATE = 16_000
FORMATS = ("txt", "md", "srt", "vtt")
# The Viska Server accepts at most 1 GiB per upload. Films, and any file above this size, are
# reduced to their sound before they are sent.
EXTRACT_ABOVE_BYTES = 256 * 1024 * 1024
FFMPEG_EXTRACT_TIMEOUT_SECONDS = 1800

log = logging.getLogger(__name__)


class _Cancelled(Exception):
    pass


class _Upload:
    """Iterate over a file without buffering it in memory."""

    def __init__(self, file: Any, cancelled: threading.Event) -> None:
        self.file = file
        self.cancelled = cancelled

    def __iter__(self) -> Any:
        while True:
            if self.cancelled.is_set():
                raise _Cancelled
            chunk = self.file.read(65536)
            if not chunk:
                return
            yield chunk


def _drop_subtitle_phrases_at_the_outer_edges(blocks: list[tuple[float, list[Segment]]]) -> None:
    """Clean the start of the first and the end of the last block that has text.

    The phrases the filter knows ("Tack för att ni tittade", a web address) are real
    speech when they sit at an inner block boundary, so those are never touched.
    """
    with_text = [index for index, (_, parts) in enumerate(blocks) if parts]
    if not with_text:
        return
    first, last = with_text[0], with_text[-1]
    offset, parts = blocks[first]
    blocks[first] = (offset, drop_edge_hallucinations(parts, trailing=first == last))
    if last != first:
        offset, parts = blocks[last]
        blocks[last] = (offset, drop_edge_hallucinations(parts, leading=False))


class MeetingService(QObject):
    statusChanged = Signal()
    progressChanged = Signal()
    statusTextChanged = Signal()
    resultTextChanged = Signal()
    speakerCountChanged = Signal()
    fileNameChanged = Signal()
    errorTextChanged = Signal()
    busyChanged = Signal()
    unsavedChanged = Signal()
    remoteAvailableChanged = Signal()
    savedToChanged = Signal()
    saveErrorChanged = Signal()
    fileChosen = Signal(str)
    _update = Signal(int, str, float)
    _finished = Signal(int, object, bool, str)
    _availability = Signal(bool)

    def __init__(
        self,
        settings: SettingsService,
        engines: EngineManager,
        dictation: DictationService,
        parent: QObject | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._engines = engines
        self._dictation = dictation
        self._transport = transport
        self._chooser = NativeAudioFileChooser(self)
        self._languages: LanguageController | None = None
        self._status = "idle"
        self._progress = 0.0
        # Segments as transcribed (one speaker each; the source of subtitles) and the same
        # words grouped into speaker turns (the source of the readable formats).
        self._segments: list[diarize.Segment] = []
        self._turns: list[diarize.Segment] = []
        self._with_speakers = True
        self._speaker_count = 0
        # The file chosen for the next run, and the file the shown transcript came from.
        # They differ from the moment another file is chosen until its run starts.
        self._path: Path | None = None
        self._source: Path | None = None
        self._running: Path | None = None
        self._error = ""
        self._saved_to = ""
        self._save_error = ""
        self._remote_available = False
        self._worker: threading.Thread | None = None
        self._busy = False
        self._unsaved = False
        self._cancel = threading.Event()
        self._generation = 0
        self._update.connect(self._on_update)
        self._finished.connect(self._on_finished)
        self._availability.connect(self._set_availability)
        settings.engineChanged.connect(lambda _value: self.refreshRemoteAvailability())
        settings.remoteHostUrlChanged.connect(lambda _value: self.refreshRemoteAvailability())
        settings.remoteHostPinChanged.connect(lambda _value: self.refreshRemoteAvailability())
        self.refreshRemoteAvailability()

    def _set_status(self, value: str) -> None:
        if self._status != value:
            self._status = value
            self.statusChanged.emit()
            self.statusTextChanged.emit()

    def _set_busy(self, value: bool) -> None:
        if self._busy != value:
            self._busy = value
            self.busyChanged.emit()

    def _set_unsaved(self, value: bool) -> None:
        if self._unsaved != value:
            self._unsaved = value
            self.unsavedChanged.emit()

    def _set_progress(self, value: float) -> None:
        value = max(0.0, min(1.0, value))
        if self._progress != value:
            self._progress = value
            self.progressChanged.emit()

    @Property(str, notify=statusChanged)
    def status(self) -> str:
        return self._status

    @Property(float, notify=progressChanged)
    def progress(self) -> float:
        return self._progress

    @Property(str, notify=statusTextChanged)
    def statusText(self) -> str:
        return {
            "idle": self.tr("Ready"),
            "preparing": self.tr("Preparing meeting…"),
            "transcribing": self.tr("Transcribing meeting…"),
            "diarizing": self.tr("Identifying speakers…"),
            "done": self.tr("Meeting transcription ready"),
            "error": self.tr("Meeting transcription failed"),
            "cancelling": self.tr("Cancelling…"),
            "cancelled": self.tr("Meeting transcription cancelled"),
        }[self._status]

    def _get_result_text(self) -> str:
        return self._render("txt")

    resultText = Property(str, _get_result_text, notify=resultTextChanged)

    def _get_turns(self) -> list[dict[str, object]]:
        label = self.tr("Person")
        return [
            {
                "start": diarize.clock(start),
                "startSeconds": start,
                "speaker": speaker if self._with_speakers else 0,
                "label": f"{label} {speaker}" if self._with_speakers else "",
                "text": text,
            }
            for start, _end, speaker, text in self._turns
        ]

    turns = Property("QVariantList", _get_turns, notify=resultTextChanged)  # type: ignore[arg-type]

    def _render(self, fmt: str) -> str:
        """The transcript in ``fmt``: txt and md from the turns, srt and vtt from the segments."""
        label = self.tr("Person")
        show = self._with_speakers
        if fmt == "txt":
            return diarize.to_turn_text(self._turns, label, show_speakers=show)
        if fmt == "md":
            title = self._source.stem if self._source else ""
            return diarize.to_markdown(self._turns, title, label, show_speakers=show)
        if fmt == "srt":
            return diarize.to_subtitle_srt(self._segments, label, show_speakers=show)
        return diarize.to_subtitle_vtt(self._segments, label, show_speakers=show)

    @Property(int, notify=speakerCountChanged)
    def speakerCount(self) -> int:
        return self._speaker_count

    @Property(str, notify=fileNameChanged)
    def fileName(self) -> str:
        """The file chosen for the next run."""
        return self._path.name if self._path else ""

    @Property(str, notify=resultTextChanged)
    def resultFileName(self) -> str:
        """The file the shown transcript came from; empty until a run has finished."""
        return self._source.name if self._source else ""

    @Property(str, notify=errorTextChanged)
    def errorText(self) -> str:
        return self._error

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        """True from start() until the worker thread has finished, cancelling included."""
        return self._busy

    @Property(bool, notify=unsavedChanged)
    def unsaved(self) -> bool:
        """A finished transcript that has been neither saved nor copied yet."""
        return self._unsaved

    @Property(bool, notify=remoteAvailableChanged)
    def remoteAvailable(self) -> bool:
        return self._remote_available

    @Slot()
    def refreshRemoteAvailability(self) -> None:
        if self._settings.engine_value() != "remote-host":
            self._set_availability(False)
            return
        url = self._settings.remote_host_url_value()
        pin = self._settings.remote_host_pin_value() or None
        if not url:
            self._set_availability(False)
            return

        def probe() -> None:
            try:
                with host_http_client(
                    url, "", pin, httpx.Timeout(5.0, connect=3.0), transport=self._transport
                ) as client:
                    response = client.get("/health")
                    response.raise_for_status()
                    ready = "meetings" in response.json().get("features", [])
            except (httpx.HTTPError, ValueError, TypeError):
                ready = False
            if (
                self._settings.engine_value() == "remote-host"
                and self._settings.remote_host_url_value() == url
            ):
                self._availability.emit(ready)

        threading.Thread(target=probe, daemon=True).start()

    @Slot(bool)
    def _set_availability(self, value: bool) -> None:
        if self._remote_available != value:
            self._remote_available = value
            self.remoteAvailableChanged.emit()

    @Slot(str, str, result=bool)
    def chooseFile(self, folder: str, title: str) -> bool:
        selected = self._chooser.open(title, folder)
        if not selected:
            return False
        path = self._path_from_url(selected)
        if path is None or not path.is_file():
            return False
        self._path = path
        self.fileNameChanged.emit()
        self.fileChosen.emit(str(path))
        return True

    @staticmethod
    def _path_from_url(value: str) -> Path | None:
        text = value.strip()
        if text.startswith("file:"):
            text = QUrl(text).toLocalFile()
        return Path(text).expanduser() if text else None

    def set_languages(self, languages: LanguageController) -> None:
        self._languages = languages

    @Slot(result="QVariantList")
    def languageOptions(self) -> list[dict[str, str]]:
        """Meeting languages: the dictation language first, then the ones Viska can serve now."""
        options = [{"code": "", "label": self.tr("Same as dictation")}]
        if self._languages is not None:
            options += [
                {"code": str(option["code"]), "label": str(option["name"])}
                for option in cast("list[dict[str, object]]", self._languages.options)
                if option["available"]
            ]
        return options

    @Slot(str, int, bool, str, result=bool)
    def start(
        self, path: str, numSpeakers: int, identifySpeakers: bool, language: str
    ) -> bool:
        """Transcribe ``path``; ``language`` "" follows the dictation language."""
        if self._worker is not None and self._worker.is_alive():
            return False
        source = self._path_from_url(path)
        if source is None or not source.is_file() or not 0 <= numSpeakers <= 10:
            self._error = self.tr("Choose a valid audio or video file and speaker count (0–10).")
            self.errorTextChanged.emit()
            self._set_status("error")
            return False
        self._generation += 1
        generation = self._generation
        self._cancel = threading.Event()
        self._path = source
        self._running = source
        self._source = None
        self.fileNameChanged.emit()
        self._segments = []
        self._turns = []
        self.resultTextChanged.emit()
        self._with_speakers = identifySpeakers
        self._speaker_count = 0
        self.speakerCountChanged.emit()
        self._error = ""
        self._saved_to = ""
        self.errorTextChanged.emit()
        self.savedToChanged.emit()
        self._set_save_error("")
        self._set_progress(0)
        self._set_unsaved(False)
        self._set_busy(True)
        self._set_status("preparing")
        self._worker = threading.Thread(
            target=self._run,
            args=(
                generation, source, numSpeakers, identifySpeakers, self._cancel,
                language or self._dictation.transcription_language(),
                # A snapshot: changing the setting mid-run must not change this run.
                bool(self._settings.filter_subtitle_phrases_value()),
            ),
            name="viska-meeting",
            daemon=True,
        )
        self._worker.start()
        return True

    def _emit(self, generation: int, status: str, fraction: float) -> None:
        self._update.emit(generation, status, fraction)

    @Slot(int, str, float)
    def _on_update(self, generation: int, status: str, fraction: float) -> None:
        if generation == self._generation and not self._cancel.is_set():
            self._set_status(status)
            self._set_progress(fraction)

    def _run(
        self,
        generation: int,
        path: Path,
        count: int,
        identify: bool,
        cancelled: threading.Event,
        language: str,
        filter_phrases: bool = True,
    ) -> None:
        try:
            remote = self._settings.engine_value() == "remote-host" and self._check_remote()
            if remote:
                segments = self._run_remote(generation, path, count, identify, cancelled, language)
            else:
                segments = self._run_local(
                    generation, path, count, identify, cancelled, language, filter_phrases
                )
            if cancelled.is_set():
                raise _Cancelled
            self._finished.emit(generation, segments, identify, "")
        except (_Cancelled, EngineCancelled):
            self._finished.emit(generation, [], identify, "")
        except Exception as exc:
            # Do not expose request headers, URL, audio, or transcript in logs/UI: the log
            # gets the exception type and the stack, which name code, never content.
            log.error("meeting_failed type=%s", type(exc).__name__,
                      exc_info=(type(exc), exc, exc.__traceback__))
            message = (
                str(exc)
                if isinstance(exc, RuntimeError)
                else self.tr("Could not transcribe the meeting. Check the file and model.")
            )
            self._finished.emit(generation, [], identify, message)

    def _check_remote(self) -> bool:
        url = self._settings.remote_host_url_value()
        pin = self._settings.remote_host_pin_value() or None
        if not url:
            return False
        try:
            with host_http_client(
                url, "", pin, httpx.Timeout(5.0, connect=3.0), transport=self._transport
            ) as client:
                response = client.get("/health")
                response.raise_for_status()
                available = "meetings" in response.json().get("features", [])
        except (httpx.HTTPError, ValueError, TypeError):
            available = False
        self._availability.emit(available)
        return available

    def _run_local(
        self,
        generation: int,
        path: Path,
        count: int,
        identify: bool,
        cancelled: threading.Event,
        language: str,
        filter_phrases: bool = True,
    ) -> list[diarize.Segment]:
        # The model follows the meeting's language, not the dictation language.
        model = self._dictation.model_for_language(language)
        unsupported = RuntimeError(
            self.tr(
                "The chosen speech model does not support this language. "
                "Choose another language or model."
            )
        )
        if model is None and language in ("", "auto") and self._dictation.current_model():
            # A local model exists, but it cannot detect the language and no multilingual
            # Whisper model is installed.
            raise unsupported
        if model is None or model.engine not in ("fasterwhisper", "whispercpp", "cohere"):
            raise RuntimeError(
                self.tr("Meeting transcription needs a local speech model or a Viska Server.")
            )
        if model.engine == "cohere" and not model.supports_language(language):
            raise unsupported
        audio = self._dictation._decode_audio_file(path, cancelled.is_set)
        if cancelled.is_set():
            raise _Cancelled
        directory = models_dir(self._settings.models_dir_value())
        self._emit(generation, "transcribing", 0.05)
        lease = self._engines.acquire(
            model,
            threads=self._settings.stt_threads_value(),
            device=self._settings.stt_device_value(),
            models_dir=directory,
            priority=Priority.REMOTE,
            cancelled=cancelled.is_set,
        )
        blocks: list[tuple[float, list[Segment]]] = []  # (offset in seconds, segments)
        try:
            # Always chunk, even for files shorter than two minutes: a live
            # dictation can acquire the inference lock between meeting chunks.
            bounds = _plan_long_form_chunks(audio)
            for start, end in bounds:
                if cancelled.is_set():
                    raise _Cancelled
                with lease.inference(cancelled=cancelled.is_set):
                    result = lease.engine.transcribe(audio[start:end], language=language)
                blocks.append((start / RATE, drop_blank_edges(result.segments)))
                self._emit(generation, "transcribing", 0.05 + 0.65 * end / len(audio))
        finally:
            lease.release()
        if cancelled.is_set():
            raise _Cancelled
        if filter_phrases:
            _drop_subtitle_phrases_at_the_outer_edges(blocks)
        segments: list[tuple[float, float, str]] = []
        # (start, end, text, segment index) for engines that time every word.
        words: list[tuple[float, float, str, int]] = []
        has_word_times = False
        for offset, parts in blocks:
            for part in parts:
                if part.text.strip():
                    segments.append(
                        (
                            offset + part.t0_ms / 1000,
                            offset + part.t1_ms / 1000,
                            part.text.strip(),
                        )
                    )
                    if part.words:
                        has_word_times = True
                        words.extend(
                            (offset + w.t0_ms / 1000, offset + w.t1_ms / 1000, w.text,
                             len(segments))
                            for w in part.words
                        )
                    else:
                        # Words were dropped with an edited text: keep the segment whole.
                        words.append((*segments[-1], len(segments)))
        if not identify or not segments:
            return [(start, end, 0, text) for start, end, text in segments]
        self._emit(generation, "diarizing", 0.7)
        turns = diarize.diarize(
            audio,
            count or None,
            threads=min(4, os.cpu_count() or 1),
            models_dir=directory / "diarize",
            model_progress=lambda value: self._emit(generation, "diarizing", 0.7 + 0.05 * value),
            progress=lambda value: self._emit(generation, "diarizing", 0.75 + 0.25 * value),
            cancelled=cancelled.is_set,
        )
        if cancelled.is_set():
            raise _Cancelled
        if has_word_times:
            joiner = "" if language in ("zh", "ja") else " "
            return diarize.renumber_speakers(
                diarize.assign_speakers_by_words(words, turns, joiner)
            )
        return diarize.renumber_speakers(diarize.assign_speakers(segments, turns))

    def _run_remote(
        self,
        generation: int,
        path: Path,
        count: int,
        identify: bool,
        cancelled: threading.Event,
        language: str,
    ) -> list[diarize.Segment]:
        url = self._settings.remote_host_url_value()
        pin = self._settings.remote_host_pin_value() or None
        token = secrets.get_remote_host_token(url, pin)
        if not token:
            raise RuntimeError(self.tr("Configure the Viska Server token in Remote GPU settings."))
        if not self._needs_audio_extraction(path):
            return self._upload_and_poll(
                generation, path, count, identify, cancelled, language, url, pin, token
            )
        # Upload the sound only. The scratch directory is the system's temporary directory
        # (TMPDIR), never the user's folder, and goes away on success, error and cancel alike.
        with tempfile.TemporaryDirectory(prefix="viska-meeting-") as scratch:
            self._emit(generation, "transcribing", 0.02)
            audio = self._extract_audio(path, Path(scratch) / "audio.flac", cancelled)
            return self._upload_and_poll(
                generation, audio, count, identify, cancelled, language, url, pin, token
            )

    @staticmethod
    def _needs_audio_extraction(path: Path) -> bool:
        if path.suffix.lower().lstrip(".") in VIDEO_EXTENSIONS:
            return True
        try:
            return path.stat().st_size > EXTRACT_ABOVE_BYTES
        except OSError:
            return False

    def _extract_audio(self, source: Path, target: Path, cancelled: threading.Event) -> Path:
        """Write the sound of ``source`` to ``target`` as mono 16 kHz FLAC."""
        ffmpeg = _resolve_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError(self.tr("FFmpeg is required to import audio and video files."))
        command = [
            ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file,pipe", "-i", str(source.resolve()),
            "-vn", "-sn", "-dn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16",
            "-c:a", "flac", str(target),
        ]
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **no_console_subprocess_kwargs(),
        )
        try:
            deadline = time.monotonic() + FFMPEG_EXTRACT_TIMEOUT_SECONDS
            while True:
                if cancelled.is_set():
                    raise _Cancelled
                try:
                    _out, stderr = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        message = self.tr("Could not read the sound in this file.")
                        raise RuntimeError(message) from None
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        detail = (stderr or b"").decode("utf-8", errors="replace")
        if "does not contain any stream" in detail:
            raise RuntimeError(self.tr("This file has no sound to transcribe."))
        if process.returncode != 0:
            raise RuntimeError(detail.strip() or self.tr("Could not read the sound in this file."))
        if not target.is_file() or target.stat().st_size == 0:
            raise RuntimeError(self.tr("This file has no sound to transcribe."))
        return target

    def _upload_and_poll(
        self,
        generation: int,
        path: Path,
        count: int,
        identify: bool,
        cancelled: threading.Event,
        language: str,
        url: str,
        pin: str | None,
        token: str,
    ) -> list[diarize.Segment]:
        meeting_id: str | None = None
        try:
            with host_http_client(
                url, token, pin, httpx.Timeout(120.0, connect=3.0), transport=self._transport
            ) as client:
                try:
                    params: dict[str, str] = {
                        "language": language,
                        "diarize": str(identify).lower(),
                    }
                    if count:
                        params["num_speakers"] = str(count)
                    with path.open("rb") as source:
                        response = client.post(
                            "/v1/meetings",
                            params=params,
                            content=_Upload(source, cancelled),
                            headers={"Content-Type": "application/octet-stream"},
                        )
                    response.raise_for_status()
                    meeting_id = str(response.json()["id"])
                    while not cancelled.is_set():
                        response = client.get(f"/v1/meetings/{meeting_id}")
                        response.raise_for_status()
                        job = response.json()
                        status = job.get("status", "transcribing")
                        if status == "done":
                            rows = job["result"]["segments"]
                            parsed = [
                                (
                                    float(row["start"]),
                                    float(row["end"]),
                                    int(row["speaker"]),
                                    str(row["text"]),
                                )
                                for row in rows
                            ]
                            return diarize.renumber_speakers(parsed) if identify else parsed
                        if status in ("error", "cancelled"):
                            raise RuntimeError(
                                self.tr("The Viska Server could not transcribe the meeting.")
                            )
                        self._emit(
                            generation,
                            "diarizing" if status == "diarizing" else "transcribing",
                            float(job.get("progress", 0)),
                        )
                        cancelled.wait(2)
                    raise _Cancelled
                finally:
                    if cancelled.is_set() and meeting_id is not None:
                        with contextlib.suppress(httpx.HTTPError):
                            client.delete(f"/v1/meetings/{meeting_id}")
        except httpx.HTTPError as exc:
            raise RuntimeError(
                self.tr("The Viska Server is unavailable. Check its connection.")
            ) from exc

    @Slot(int, object, bool, str)
    def _on_finished(self, generation: int, segments: object, identify: bool, error: str) -> None:
        if generation != self._generation:
            return
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(2)  # it emitted this signal as its last act
        self._set_busy(False)
        if self._cancel.is_set():
            self._set_status("cancelled")
            return
        if error:
            self._error = error
            self.errorTextChanged.emit()
            self._set_status("error")
            return
        self._source = self._running
        self._segments = list(cast("list[diarize.Segment]", segments))
        if not identify:
            self._segments = [(start, end, 0, text) for start, end, _, text in self._segments]
        self._turns = diarize.merge_consecutive(self._segments, diarize.TURN_MAX_GAP_SECONDS)
        self._with_speakers = identify
        self._speaker_count = len({row[2] for row in self._segments}) if identify else 0
        self.speakerCountChanged.emit()
        self.resultTextChanged.emit()
        self._set_progress(1)
        self._set_unsaved(True)
        self._set_status("done")

    @Slot()
    def cancel(self) -> None:
        if self._worker is not None and self._worker.is_alive() and not self._cancel.is_set():
            self._cancel.set()
            self._set_status("cancelling")  # "cancelled" follows when the thread has stopped

    @Slot()
    def copyResult(self) -> None:
        if self._status == "done" and isinstance(QGuiApplication.instance(), QGuiApplication):
            clipboard = QGuiApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(self._render("txt"))
                self._set_unsaved(False)

    @Slot(str, result=str)
    def defaultSaveUrl(self, fmt: str) -> str:
        if fmt not in FORMATS or self._source is None:
            return ""
        return QUrl.fromLocalFile(str(self._source.with_suffix(f".{fmt}"))).toString()

    @Slot(str, result=bool)
    def chooseAndSave(self, fmt: str) -> bool:
        """Ask where to save the transcript in ``fmt`` (txt, md, srt or vtt), then save it."""
        if self._status != "done" or fmt not in FORMATS:
            return False
        from viska.core.filechooser import NativeSaveFileChooser

        suggested = (QUrl(self.defaultSaveUrl(fmt)).toLocalFile()
                     or str(Path.home() / f"meeting.{fmt}"))
        name_filter = {
            "txt": self.tr("Text (*.txt)"),
            "md": self.tr("Markdown (*.md)"),
            "srt": self.tr("SRT subtitles (*.srt)"),
            "vtt": self.tr("WebVTT subtitles (*.vtt)"),
        }[fmt]
        chosen = NativeSaveFileChooser(self).save(
            self.tr("Save meeting transcript"), suggested, name_filter)
        if not chosen:
            return False
        # The final path, extension included, is known before anything is written.
        target = self._final_target(QUrl.fromLocalFile(chosen).toString(), fmt)
        if target is not None and self._write(target, fmt):
            self._saved_to = str(target)
            self.savedToChanged.emit()
            return True
        return False

    def _get_saved_to(self) -> str:
        return self._saved_to

    savedTo = Property(str, _get_saved_to, notify=savedToChanged)

    @Property(str, notify=saveErrorChanged)
    def saveError(self) -> str:
        """Why the last save failed; empty after a successful save and at a new run."""
        return self._save_error

    def _set_save_error(self, value: str) -> None:
        if self._save_error != value:
            self._save_error = value
            self.saveErrorChanged.emit()

    def _final_target(self, url: str, fmt: str) -> Path | None:
        target = self._path_from_url(url)
        if target is None:
            return None
        if target.suffix.lower() != f".{fmt}":
            target = target.with_suffix(f".{fmt}")
        return target

    @Slot(str, str, result=bool)
    def saveResult(self, url: str, fmt: str) -> bool:
        if self._status != "done" or fmt not in FORMATS:
            return False
        target = self._final_target(url, fmt)
        return target is not None and self._write(target, fmt)

    def _write(self, target: Path, fmt: str) -> bool:
        """Write the transcript atomically: on failure an existing file is left untouched."""
        data = (self._render(fmt) + "\n").encode("utf-8")
        file = QSaveFile(str(target))
        written = file.open(QIODevice.OpenModeFlag.WriteOnly) and file.write(data) == len(data)
        if written and file.commit():
            self._set_save_error("")
            self._set_unsaved(False)
            return True
        file.cancelWriting()
        if self._saved_to:  # an earlier "Saved" must not stand next to this failure
            self._saved_to = ""
            self.savedToChanged.emit()
        self._set_save_error(self.tr("Could not save the meeting transcript."))
        return False

    def shutdown(self) -> None:
        self.cancel()
        if self._worker is not None:
            self._worker.join(timeout=3)
