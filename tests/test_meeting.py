"""Meeting service, diarization formatting, CLI and remote protocol."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication

from viska.core import diarize
from viska.core.engines.base import Segment, TranscribeResult
from viska.core.engines.manager import EngineManager, Priority
from viska.core.meeting import MeetingService


def await_status(qtbot: Any, service: MeetingService, status: str) -> None:
    qtbot.waitUntil(lambda: service.status == status, timeout=5000)


def test_formatting_and_assigning() -> None:
    turns = [diarize.Turn(0, 3, 1), diarize.Turn(4, 8, 2)]
    assigned = diarize.assign_speakers([(1, 2, "one"), (3.2, 3.8, "two"), (5, 6, "three")], turns)
    assert [item[2] for item in assigned] == [1, 1, 2]
    merged = diarize.merge_consecutive(assigned)
    assert merged == [(1, 3.8, 1, "one two"), (5, 6, 2, "three")]
    assert (
        diarize.to_text(merged, "Talare")
        == "[00:00:01] Talare 1: one two\n[00:00:05] Talare 2: three"
    )
    assert "00:00:01,000 --> 00:00:03,800\nTalare 1: one two" in diarize.to_srt(merged, "Talare")
    assert "WEBVTT\n\n00:00:01.000 --> 00:00:03.800" in diarize.to_vtt(merged, "Talare")
    assert diarize.to_text(merged, show_speakers=False).startswith("[00:00:01] one two")
    assert "Speaker" not in diarize.to_srt(merged, show_speakers=False)


def test_speakers_are_numbered_by_first_appearance_with_text() -> None:
    # The diarizer heard speaker 1 first, but only in a stretch without words.
    turns = [diarize.Turn(0, 2, 1), diarize.Turn(3, 6, 2), diarize.Turn(7, 9, 1)]
    assigned = diarize.assign_speakers([(3.5, 5, "first"), (7.2, 8, "second")], turns)
    assert [row[2] for row in assigned] == [2, 1]
    assert [row[2] for row in diarize.renumber_speakers(assigned)] == [1, 2]
    assert diarize.renumber_speakers([(0, 1, 0, "x")]) == [(0, 1, 0, "x")]
    mixed = [(0, 1, 3, ""), (1, 2, 2, "a"), (2, 3, 3, "b"), (3, 4, 2, "c")]
    assert [row[2] for row in diarize.renumber_speakers(mixed)] == [2, 1, 2, 1]


def make_service(
    monkeypatch: Any, tmp_path: Path, transport: httpx.MockTransport | None = None
) -> tuple[MeetingService, Any, EngineManager, Path]:
    path = tmp_path / "interview.wav"
    path.write_bytes(b"fake audio")
    settings = SimpleNamespace(
        engine_value=lambda: "local",
        filter_subtitle_phrases_value=lambda: True,
        remote_host_url_value=lambda: "https://host.example",
        remote_host_pin_value=lambda: "",
        models_dir_value=lambda: str(tmp_path),
        stt_threads_value=lambda: 2,
        stt_device_value=lambda: "cpu",
        engineChanged=SimpleNamespace(connect=lambda callback: None),
        remoteHostUrlChanged=SimpleNamespace(connect=lambda callback: None),
        remoteHostPinChanged=SimpleNamespace(connect=lambda callback: None),
    )
    model = SimpleNamespace(engine="fasterwhisper")
    dictation = SimpleNamespace(
        current_model=lambda: model,
        model_for_language=lambda language: model,
        transcription_language=lambda: "auto",
        _decode_audio_file=lambda path, cancelled: np.zeros(16000, dtype=np.float32),
    )
    manager = EngineManager()
    service = MeetingService(settings, manager, dictation, transport=transport)
    monkeypatch.setattr(service, "tr", lambda text: "Talare" if text == "Person" else text)
    return service, settings, manager, path


def test_local_lifecycle_save_and_priority(monkeypatch: Any, qtbot: Any, tmp_path: Path) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)
    engine = SimpleNamespace(
        transcribe=lambda audio, language: TranscribeResult(
            segments=[Segment("spoken", 1000, 2000)]
        )
    )

    class Lease:
        priority = Priority.REMOTE

        def inference(self, cancelled: Any = None) -> Any:
            from contextlib import nullcontext

            return nullcontext()

        def release(self) -> None:
            pass

    seen: list[Priority] = []

    def acquire(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["priority"])
        lease = Lease()
        lease.engine = engine
        return lease

    monkeypatch.setattr(manager, "acquire", acquire)
    monkeypatch.setattr(diarize, "diarize", lambda *args, **kwargs: [diarize.Turn(0, 3, 1)])
    assert service.start(str(path), 0, True, "")
    await_status(qtbot, service, "done")
    assert service.progress == 1
    assert service.resultText == "00:00:01 · Talare 1\nspoken"
    assert service.speakerCount == 1
    assert seen == [Priority.REMOTE]
    for fmt in ("txt", "md", "srt", "vtt"):
        assert service.defaultSaveUrl(fmt).endswith(f"interview.{fmt}")
        target = tmp_path / f"saved.{fmt}"
        assert service.saveResult(str(target), fmt)
        assert "Talare 1" in target.read_text()
        assert "spoken" in target.read_text()
    assert (tmp_path / "saved.md").read_text() == (
        "# interview\n\n**00:00:01 · Talare 1**\n\nspoken\n"
    )
    assert (tmp_path / "saved.srt").read_text() == (
        "1\n00:00:01,000 --> 00:00:02,000\nTalare 1: spoken\n"
    )
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    assert service.resultText == "00:00:01\nspoken"
    assert service.speakerCount == 0
    service.shutdown()
    manager.shutdown()


def test_cancel_local_does_not_hold_inference(monkeypatch: Any, qtbot: Any, tmp_path: Path) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)
    entered = threading.Event()

    def decode(path: Path, cancelled: Any) -> Any:
        entered.set()
        while not cancelled():
            time.sleep(0.01)
        raise RuntimeError("cancelled")

    service._dictation._decode_audio_file = decode
    assert service.start(str(path), 0, True, "")
    assert entered.wait(2)
    service.cancel()
    await_status(qtbot, service, "cancelled")
    service._worker.join(2)
    assert not service._worker.is_alive()
    assert manager._engines == {}
    service.shutdown()
    manager.shutdown()


def test_cancel_reports_cancelling_until_the_thread_has_stopped(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)
    entered = threading.Event()
    release = threading.Event()
    busy_changes: list[bool] = []
    service.busyChanged.connect(lambda: busy_changes.append(service.busy))

    def decode(path: Path, cancelled: Any) -> Any:
        entered.set()
        assert release.wait(5)  # a worker that is slow to notice the cancel
        return np.zeros(16000, dtype=np.float32)

    service._dictation._decode_audio_file = decode
    assert not service.busy
    assert service.start(str(path), 0, True, "")
    assert service.busy
    assert entered.wait(2)
    service.cancel()
    assert service.status == "cancelling"
    assert service.statusText == "Cancelling…"
    assert service.busy
    assert not service.start(str(path), 0, True, "")  # refused while the thread lives
    service.cancel()  # idempotent
    assert service.status == "cancelling"
    release.set()
    await_status(qtbot, service, "cancelled")
    assert not service.busy
    assert busy_changes == [True, False]
    assert service.start(str(path), 0, True, "")  # and allowed again afterwards
    service.shutdown()
    manager.shutdown()


def test_busy_clears_after_a_normal_run_and_after_an_error(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)

    def broken(path: Path, cancelled: Any) -> Any:
        raise RuntimeError("no decoder")

    service._dictation._decode_audio_file = broken
    assert service.start(str(path), 0, False, "")
    assert service.busy
    await_status(qtbot, service, "error")
    assert not service.busy
    service.shutdown()
    manager.shutdown()


def test_remote_raw_upload_poll_and_cancel(monkeypatch: Any, qtbot: Any, tmp_path: Path) -> None:
    sent: list[tuple[str, str, bytes]] = []
    poll = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read() if request.method == "POST" else b""
        sent.append((request.method, request.url.path, body))
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings", "diarize"]})
        if request.method == "POST":
            assert request.url.params["num_speakers"] == "2"
            assert request.url.params["diarize"] == "true"
            assert request.headers["authorization"] == "Bearer secret"
            assert request.headers["content-type"] == "application/octet-stream"
            return httpx.Response(202, json={"id": "abc"})
        if request.method == "DELETE":
            return httpx.Response(204)
        poll.set()
        return httpx.Response(200, json={"status": "transcribing", "progress": 0.3})

    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert service.start(str(path), 2, True, "")
    assert poll.wait(2)
    service.cancel()
    service._worker.join(3)
    QCoreApplication.processEvents()
    assert ("POST", "/v1/meetings", b"fake audio") in sent
    assert any(method == "DELETE" and url == "/v1/meetings/abc" for method, url, _ in sent)
    assert service.status == "cancelled"
    service.shutdown()
    manager.shutdown()


def test_cli_uses_service(monkeypatch: Any, tmp_path: Path, capsys: Any) -> None:
    from viska import cli

    source = tmp_path / "source.wav"
    source.write_bytes(b"audio")

    def start(self: Any, path: str, count: int, identify: bool, language: str) -> bool:
        assert (path, count, identify, language) == (str(source), 2, False, "")
        self._set_status("done")
        return True

    monkeypatch.setattr(MeetingService, "start", start)
    monkeypatch.setattr(
        MeetingService, "saveResult", lambda self, path, fmt: Path(path).write_text("ok") or True
    )
    assert (
        cli.run_meeting([str(source), "--speakers", "2", "--no-speakers", "--format", "srt"]) == 0
    )
    assert (tmp_path / "source.srt").read_text() == "ok"
    assert "source.srt" in capsys.readouterr().out


def test_remote_completed_transcript(monkeypatch: Any, qtbot: Any, tmp_path: Path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings"]})
        if request.method == "POST":
            assert request.read() == b"fake audio"
            assert request.url.params["diarize"] == "false"
            assert "num_speakers" not in request.url.params
            return httpx.Response(202, json={"id": "xyz"})
        return httpx.Response(
            200,
            json={
                "status": "done",
                "result": {"segments": [{"start": 83.2, "end": 85, "speaker": 1, "text": "Hello"}]},
            },
        )

    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    assert service.resultText == "00:01:23\nHello"
    assert service.speakerCount == 0
    assert [request.method for request in requests].count("DELETE") == 0
    service.shutdown()
    manager.shutdown()


def test_meeting_lease_releases_lock_for_dictation(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    """A live LOCAL-priority request can infer while a meeting holds its lease."""
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)
    first = threading.Event()
    resume = threading.Event()
    calls = 0

    def transcribe(audio: Any, language: str) -> TranscribeResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            first.set()
            assert resume.wait(2)
        return TranscribeResult(segments=[Segment("yes", 0, 1000)])

    model = service._dictation.current_model()
    monkeypatch.setattr(
        "viska.core.meeting._plan_long_form_chunks", lambda audio: [(0, 8000), (8000, 16000)]
    )
    key = ("meeting-test",)
    monkeypatch.setattr(
        manager,
        "acquire",
        lambda *args, **kwargs: manager.acquire_engine(
            key,
            lambda: SimpleNamespace(transcribe=transcribe),
            priority=kwargs["priority"],
            cancelled=kwargs["cancelled"],
        ),
    )
    assert model.engine == "fasterwhisper"
    assert service.start(str(path), 0, False, "")
    assert first.wait(2)
    live_finished = threading.Event()

    def dictate() -> None:
        with (
            manager.acquire_engine(key, lambda: None, priority=Priority.LOCAL) as lease,
            lease.inference(),
        ):
            live_finished.set()

    thread = threading.Thread(target=dictate)
    thread.start()
    resume.set()
    assert live_finished.wait(2)
    thread.join(2)
    await_status(qtbot, service, "done")
    service.shutdown()
    manager.shutdown()


def _local_run(monkeypatch: Any, tmp_path: Path) -> tuple[Any, Any, Any, Path, list[str]]:
    service, settings, manager, path = make_service(monkeypatch, tmp_path)
    languages: list[str] = []

    def transcribe(audio: Any, language: str) -> TranscribeResult:
        languages.append(language)
        return TranscribeResult(segments=[Segment("spoken", 1000, 2000)])

    class Lease:
        priority = Priority.REMOTE
        engine = SimpleNamespace(transcribe=transcribe)

        def inference(self, cancelled: Any = None) -> Any:
            from contextlib import nullcontext

            return nullcontext()

        def release(self) -> None:
            pass

    monkeypatch.setattr(manager, "acquire", lambda *args, **kwargs: Lease())
    return service, settings, manager, path, languages


def test_language_argument_overrides_the_dictation_language(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path, languages = _local_run(monkeypatch, tmp_path)
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    assert service.start(str(path), 0, False, "sv")
    qtbot.waitUntil(lambda: len(languages) == 2, timeout=5000)
    await_status(qtbot, service, "done")
    assert languages == ["auto", "sv"]  # "auto" is the dictation language of the fixture
    service.shutdown()
    manager.shutdown()


def test_remote_meeting_uses_the_chosen_language(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings"]})
        if request.method == "POST":
            request.read()
            posted.append(request.url.params["language"])
            return httpx.Response(202, json={"id": "xyz"})
        return httpx.Response(
            200,
            json={
                "status": "done",
                "result": {"segments": [{"start": 0, "end": 1, "speaker": 1, "text": "Hej"}]},
            },
        )

    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert service.start(str(path), 0, False, "sv")
    await_status(qtbot, service, "done")
    assert service.start(str(path), 0, False, "")
    qtbot.waitUntil(lambda: len(posted) == 2, timeout=5000)
    await_status(qtbot, service, "done")
    assert posted == ["sv", "auto"]
    service.shutdown()
    manager.shutdown()


def test_language_options_follow_the_language_controller(
    monkeypatch: Any, qapp: Any, tmp_path: Path
) -> None:
    import viska.core.languages as module
    from viska.core.languages import LanguageController
    from viska.core.models.catalog import Catalog, CatalogModel, ModelLicense
    from viska.core.settings import SettingsService
    from viska.core.state import AppController

    service, _settings, manager, _path = make_service(monkeypatch, tmp_path)
    assert service.languageOptions() == [{"code": "", "label": "Same as dictation"}]
    swedish_only = CatalogModel(
        id="sv-only", name="Swedish", engine="fasterwhisper", format="ct2",
        languages=("sv",), tier="small", recommended=True,
        url="https://example.org/model.bin", sha256="a" * 64, size_bytes=1,
        license=ModelLicense("MIT", "https://example.org"),
    )
    monkeypatch.setattr(module, "load_catalog", lambda: Catalog((swedish_only,), ()))
    monkeypatch.setattr(module, "installed_models", lambda _catalog, _directory: (swedish_only,))
    controller = LanguageController(SettingsService(tmp_path / "settings.json"), AppController())
    service.set_languages(controller)
    assert service.languageOptions() == [
        {"code": "", "label": "Same as dictation"},
        {"code": "sv", "label": "Svenska"},
    ]
    manager.shutdown()


def test_local_and_remote_results_start_at_person_1(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path, _languages = _local_run(monkeypatch, tmp_path)
    # The first diarizer turn (speaker 1) holds no words; the spoken text is speaker 2's.
    monkeypatch.setattr(
        diarize, "diarize", lambda *a, **k: [diarize.Turn(0, 0.8, 1), diarize.Turn(0.9, 3, 2)]
    )
    assert service.start(str(path), 0, True, "")
    await_status(qtbot, service, "done")
    assert service.resultText == "00:00:01 · Talare 1\nspoken"
    assert service.speakerCount == 1
    service.shutdown()
    manager.shutdown()

    rows = [
        {"start": 0, "end": 2, "speaker": 2, "text": "Hej"},
        {"start": 2, "end": 4, "speaker": 1, "text": "Hallå"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings"]})
        if request.method == "POST":
            request.read()
            return httpx.Response(202, json={"id": "xyz"})
        return httpx.Response(200, json={"status": "done", "result": {"segments": rows}})

    remote, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert remote.start(str(path), 0, True, "")
    await_status(qtbot, remote, "done")
    assert remote.resultText == "00:00:00 · Talare 1\nHej\n\n00:00:02 · Talare 2\nHallå"
    remote.shutdown()
    manager.shutdown()


def test_turns_do_not_span_a_long_pause_but_the_default_merge_is_unchanged() -> None:
    rows = [(0, 2, 1, "a"), (10, 12, 1, "b"), (20.5, 22, 1, "c"), (23, 24, 2, "d")]
    # Today's behaviour (the server relies on it): same speaker is always joined.
    assert diarize.merge_consecutive(rows) == [(0, 22, 1, "a b c"), (23, 24, 2, "d")]
    # A pause of exactly 8 s still joins; a longer one starts a new turn.
    assert diarize.merge_consecutive(rows, 8.0) == [
        (0, 12, 1, "a b"), (20.5, 22, 1, "c"), (23, 24, 2, "d"),
    ]


def test_turn_text_and_markdown_formats() -> None:
    turns = [(754.2, 760, 2, "Hello there."), (3700, 3705, 1, "Bye.")]
    assert diarize.to_turn_text(turns, "Person") == (
        "00:12:34 · Person 2\nHello there.\n\n01:01:40 · Person 1\nBye."
    )
    assert diarize.to_turn_text(turns, "Person", show_speakers=False) == (
        "00:12:34\nHello there.\n\n01:01:40\nBye."
    )
    assert diarize.to_markdown(turns, "interview", "Person") == (
        "# interview\n\n**00:12:34 · Person 2**\n\nHello there.\n\n"
        "**01:01:40 · Person 1**\n\nBye."
    )
    assert "·" not in diarize.to_markdown(turns, "interview", "Person", show_speakers=False)


def test_long_segment_becomes_short_subtitles_inside_its_interval() -> None:
    sentence = "This is a fairly ordinary sentence that goes on for a while, then it stops. "
    text = (sentence * 4)[:300].strip()
    assert len(text) > 290
    cues = diarize.split_subtitles([(100.0, 120.0, 2, text)], "Person")
    assert len(cues) >= 4
    assert all(len(cue) <= 84 for _, _, cue in cues)
    assert all(cue.startswith("Person 2: ") for _, _, cue in cues)
    assert all(end - start <= 6.0 + 1e-9 for start, end, _ in cues)
    starts = [start for start, _, _ in cues]
    ends = [end for _, end, _ in cues]
    assert starts == sorted(starts) and starts[0] == 100.0 and ends[-1] == 120.0
    assert all(a <= b for a, b in zip(ends, starts[1:], strict=False))  # no overlap
    assert " ".join(cue.removeprefix("Person 2: ") for _, _, cue in cues) == text  # nothing lost
    # And the rendered files carry the same cues, in order.
    srt = diarize.to_subtitle_srt([(100.0, 120.0, 2, text)], "Person")
    assert srt.startswith("1\n00:01:40,000 --> ") and f"\n{len(cues)}\n" in srt
    vtt = diarize.to_subtitle_vtt([(100.0, 120.0, 2, text)], "Person", show_speakers=False)
    assert vtt.startswith("WEBVTT\n\n00:01:40.000 --> ") and "Person" not in vtt


def test_subtitle_cuts_prefer_sentence_then_comma_then_space() -> None:
    sentence = diarize.split_subtitles(
        [(0, 4, 0, "First we met in May. Then everything changed for all of us later on.")],
        show_speakers=False, max_chars=40,
    )
    assert [text for _, _, text in sentence] == [
        "First we met in May.",
        "Then everything changed for all of us",
        "later on.",
    ]
    comma = diarize.split_subtitles(
        [(0, 4, 0, "Well, if you really insist on it, I will gladly come along then")],
        show_speakers=False, max_chars=40,
    )
    assert comma[0][2] == "Well, if you really insist on it,"
    spaces = diarize.split_subtitles(
        [(0, 3, 0, "alpha beta gamma delta epsilon zeta eta theta")], show_speakers=False,
        max_chars=20,
    )
    assert all(len(text) <= 20 for _, _, text in spaces)
    assert " ".join(text for _, _, text in spaces) == (
        "alpha beta gamma delta epsilon zeta eta theta"
    )
    short = diarize.split_subtitles([(1, 3, 1, "Short.")], "Person")
    assert short == [(1, 3, "Person 1: Short.")]
    assert diarize.split_subtitles([(1, 3, 1, "  ")], "Person") == []


def test_service_exports_turns_and_subtitles_from_the_right_source(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    long_text = ("Another quite ordinary sentence is spoken here, with a comma in it. " * 4).strip()
    rows = [
        {"start": 0, "end": 2, "speaker": 1, "text": "Hello."},
        {"start": 3, "end": 5, "speaker": 1, "text": "More."},
        {"start": 20, "end": 40, "speaker": 1, "text": long_text},
        {"start": 41, "end": 43, "speaker": 2, "text": "Reply."},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings"]})
        if request.method == "POST":
            request.read()
            return httpx.Response(202, json={"id": "xyz"})
        return httpx.Response(200, json={"status": "done", "result": {"segments": rows}})

    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert service.turns == []
    assert service.start(str(path), 0, True, "")
    await_status(qtbot, service, "done")
    # The 17 s pause after "More." starts a new turn for the same speaker.
    assert [(t["start"], t["speaker"], t["label"]) for t in service.turns] == [
        ("00:00:00", 1, "Talare 1"),
        ("00:00:20", 1, "Talare 1"),
        ("00:00:41", 2, "Talare 2"),
    ]
    assert service.turns[0]["text"] == "Hello. More."
    assert service.turns[1]["startSeconds"] == 20.0
    assert service.resultText.startswith(
        "00:00:00 · Talare 1\nHello. More.\n\n00:00:20 · Talare 1\n"
    )
    srt = tmp_path / "out.srt"
    assert service.saveResult(str(srt), "srt")
    body = srt.read_text()
    assert "Talare 1: Hello." in body and "Talare 1: More." in body  # per segment, not per turn
    assert "Hello. More." not in body
    cues = body.strip().split("\n\n")
    assert len(cues) > 5  # the 20 s segment is cut into several cues
    assert all(len(cue.splitlines()[2]) <= 84 for cue in cues)
    md = tmp_path / "out.md"
    assert service.saveResult(str(md), "md")
    assert md.read_text().startswith("# interview\n\n**00:00:00 · Talare 1**\n\nHello. More.\n\n")
    assert not service.saveResult(str(tmp_path / "x.doc"), "doc")
    assert service.defaultSaveUrl("md").endswith("interview.md")

    settings.engine_value = lambda: "remote-host"
    service2, settings2, manager2, path2 = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings2.engine_value = lambda: "remote-host"
    assert service2.start(str(path2), 0, False, "")
    await_status(qtbot, service2, "done")
    assert {t["speaker"] for t in service2.turns} == {0}
    assert {t["label"] for t in service2.turns} == {""}
    assert service2.resultText.startswith("00:00:00\nHello. More.")
    for item in (service, service2):
        item.shutdown()
    manager.shutdown()
    manager2.shutdown()


def test_unsaved_until_saved_or_copied_and_cleared_by_a_new_start(
    monkeypatch: Any, qapp: Any, qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtGui import QGuiApplication

    service, _settings, manager, path, _languages = _local_run(monkeypatch, tmp_path)
    changes: list[bool] = []
    service.unsavedChanged.connect(lambda: changes.append(service.unsaved))
    assert not service.unsaved
    assert service.start(str(path), 0, False, "")
    assert not service.unsaved
    await_status(qtbot, service, "done")
    assert service.unsaved
    # A failed save keeps it unsaved.
    assert not service.saveResult(str(tmp_path / "missing-dir" / "out.txt"), "txt")
    assert service.unsaved
    assert service.saveResult(str(tmp_path / "out.txt"), "txt")
    assert not service.unsaved

    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    assert service.unsaved
    service.copyResult()
    assert not service.unsaved
    assert QGuiApplication.clipboard().text() == "00:00:01\nspoken"

    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    assert service.unsaved
    monkeypatch.setattr(
        "viska.core.filechooser.NativeSaveFileChooser.save",
        lambda self, title, suggested, name_filter: str(tmp_path / "chosen.md"),
    )
    assert service.chooseAndSave("md")
    assert not service.unsaved
    assert (tmp_path / "chosen.md").read_text().startswith("# interview")

    assert service.start(str(path), 0, False, "")  # a new run starts clean ...
    assert not service.unsaved
    await_status(qtbot, service, "done")
    assert service.unsaved  # ... and its own result is unsaved again
    assert changes == [True, False, True, False, True, False, True]
    service.shutdown()
    manager.shutdown()


def test_cancelled_or_failed_runs_are_never_unsaved(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path = make_service(monkeypatch, tmp_path)

    def broken(path: Path, cancelled: Any) -> Any:
        raise RuntimeError("no decoder")

    service._dictation._decode_audio_file = broken
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "error")
    assert not service.unsaved
    service.shutdown()
    manager.shutdown()


def test_remote_cancel_accepts_202_from_delete_and_does_not_wait(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    """The server answers DELETE 202 "cancelling" at once; the client must not need more."""
    sent: list[str] = []
    polled = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(200, json={"features": ["meetings", "diarize"]})
        if request.method == "POST":
            request.read()
            return httpx.Response(202, json={"id": "abc", "status": "queued"})
        if request.method == "DELETE":
            return httpx.Response(202, json={"id": "abc", "status": "cancelling"})
        polled.set()
        return httpx.Response(200, json={"status": "transcribing", "progress": 0.3})

    service, settings, manager, path = make_service(
        monkeypatch, tmp_path, httpx.MockTransport(handler)
    )
    settings.engine_value = lambda: "remote-host"
    monkeypatch.setattr(
        "viska.core.meeting.secrets.get_remote_host_token", lambda url, pin=None: "secret"
    )
    assert service.start(str(path), 0, True, "")
    assert polled.wait(2)
    service.cancel()
    assert service.status == "cancelling"
    await_status(qtbot, service, "cancelled")
    assert "DELETE /v1/meetings/abc" in sent
    assert sent[-1] == "DELETE /v1/meetings/abc"  # nothing is polled after the cancel
    assert not service.busy
    assert service.errorText == ""
    service.shutdown()
    manager.shutdown()


def test_transcript_belongs_to_its_source_file_after_another_file_is_chosen(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, _settings, manager, path_a, _languages = _local_run(monkeypatch, tmp_path)
    path_b = tmp_path / "other.wav"
    path_b.write_bytes(b"fake audio")
    assert service.start(str(path_a), 0, False, "")
    await_status(qtbot, service, "done")

    monkeypatch.setattr(
        "viska.core.filechooser.NativeAudioFileChooser.open",
        lambda self, title, folder: str(path_b),
    )
    assert service.chooseFile("", "Choose")  # chosen, but not started
    assert service.fileName == "other.wav"
    assert service.resultFileName == "interview.wav"
    assert service.defaultSaveUrl("md").endswith("interview.md")
    assert service.defaultSaveUrl("srt").endswith("interview.srt")
    out = tmp_path / "saved.md"
    assert service.saveResult(str(out), "md")
    assert out.read_text().startswith("# interview\n")

    assert service.start(str(path_b), 0, False, "")  # the new run replaces the document
    assert service.resultFileName == ""
    await_status(qtbot, service, "done")
    assert service.resultFileName == "other.wav"
    assert service.defaultSaveUrl("md").endswith("other.md")
    service.shutdown()
    manager.shutdown()


def _finished_service(monkeypatch: Any, qtbot: Any, tmp_path: Path) -> tuple[Any, Any]:
    service, _settings, manager, path, _languages = _local_run(monkeypatch, tmp_path)
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    return service, manager


def test_save_error_is_set_on_failure_and_cleared_by_a_later_success(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, manager = _finished_service(monkeypatch, qtbot, tmp_path)
    changes: list[str] = []
    service.saveErrorChanged.connect(lambda: changes.append(service.saveError))
    assert service.saveError == ""
    assert not service.saveResult(str(tmp_path / "missing-dir" / "out.txt"), "txt")
    assert service.saveError == "Could not save the meeting transcript."
    assert service.status == "done"  # the phase is untouched
    assert service.unsaved
    assert service.saveResult(str(tmp_path / "out.txt"), "txt")
    assert service.saveError == ""
    assert not service.unsaved
    assert changes == ["Could not save the meeting transcript.", ""]
    service.shutdown()
    manager.shutdown()


def test_save_error_for_an_unwritable_folder_and_a_new_run_clears_it(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    import os
    import stat

    service, manager = _finished_service(monkeypatch, qtbot, tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(locked, os.W_OK):
            pytest.skip("the folder stays writable for this user")
        assert not service.saveResult(str(locked / "out.srt"), "srt")
        assert service.saveError
        assert not (locked / "out.srt").exists()
    finally:
        locked.chmod(stat.S_IRWXU)
    assert service.start(str(tmp_path / "interview.wav"), 0, False, "")
    assert service.saveError == ""
    await_status(qtbot, service, "done")
    service.shutdown()
    manager.shutdown()


def test_failed_write_leaves_an_existing_file_untouched_and_hides_the_saved_notice(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtCore import QSaveFile

    service, manager = _finished_service(monkeypatch, qtbot, tmp_path)
    existing = tmp_path / "existing.txt"
    existing.write_text("precious\n", encoding="utf-8")
    monkeypatch.setattr(
        "viska.core.filechooser.NativeSaveFileChooser.save",
        lambda self, title, suggested, name_filter: str(existing),
    )
    assert service.chooseAndSave("txt")
    assert service.savedTo == str(existing)
    existing.write_text("precious\n", encoding="utf-8")

    class Failing(QSaveFile):
        def commit(self) -> bool:  # the disk filled up during the final rename
            return False

    monkeypatch.setattr("viska.core.meeting.QSaveFile", Failing)
    assert not service.chooseAndSave("txt")
    assert existing.read_text(encoding="utf-8") == "precious\n"
    assert [p.name for p in tmp_path.iterdir() if "existing" in p.name] == ["existing.txt"]
    assert service.saveError
    assert service.savedTo == ""
    service.shutdown()
    manager.shutdown()


def test_the_extension_is_decided_before_writing(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, manager = _finished_service(monkeypatch, qtbot, tmp_path)
    monkeypatch.setattr(
        "viska.core.filechooser.NativeSaveFileChooser.save",
        lambda self, title, suggested, name_filter: str(tmp_path / "notes.doc"),
    )
    assert service.chooseAndSave("md")
    assert service.savedTo == str(tmp_path / "notes.md")
    assert (tmp_path / "notes.md").is_file()
    assert not (tmp_path / "notes.doc").exists()
    service.shutdown()
    manager.shutdown()


def _blocks_run(monkeypatch: Any, tmp_path: Path, filter_on: bool) -> tuple[Any, Any, Path]:
    """A meeting of three blocks (about 25 s each of audio) with phrases at every block edge."""
    service, settings, manager, path = make_service(monkeypatch, tmp_path)
    settings.filter_subtitle_phrases_value = lambda: filter_on
    service._dictation._decode_audio_file = lambda path, cancelled: np.zeros(
        16000 * 75, dtype=np.float32
    )
    monkeypatch.setattr(
        "viska.core.meeting._plan_long_form_chunks",
        lambda audio: [(0, 16000 * 25), (16000 * 25, 16000 * 50), (16000 * 50, 16000 * 75)],
    )
    blocks = iter([
        [Segment("Textning: Stina Hedin", 0, 500), Segment("Välkomna alla.", 600, 1500),
         Segment("Tack för att ni tittade.", 1600, 2000)],
        [Segment("Svensktextning.nu", 0, 500), Segment("Nu börjar mitten.", 600, 1500),
         Segment("Uppdrag granskning.", 1600, 2000)],
        [Segment("Tack för att ni tittade!", 0, 500), Segment("Sista punkten.", 600, 1500),
         Segment("www.sdimedia.se", 1600, 2000)],
    ])

    class Lease:
        priority = Priority.REMOTE
        engine = SimpleNamespace(
            transcribe=lambda audio, language: TranscribeResult(segments=next(blocks))
        )

        def inference(self, cancelled: Any = None) -> Any:
            from contextlib import nullcontext

            return nullcontext()

        def release(self) -> None:
            pass

    monkeypatch.setattr(manager, "acquire", lambda *args, **kwargs: Lease())
    return service, manager, path


def _spoken(service: MeetingService) -> list[str]:
    return [str(turn["text"]) for turn in service.turns]


def test_subtitle_filter_only_trims_the_outer_edges_of_a_meeting(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, manager, path = _blocks_run(monkeypatch, tmp_path, filter_on=True)
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    text = " ".join(_spoken(service))
    # The start of the first block and the end of the last block are cleaned ...
    assert "Textning: Stina Hedin" not in text
    assert "www.sdimedia.se" not in text
    # ... every inner block boundary is real speech and stays.
    for kept in ("Tack för att ni tittade.", "Svensktextning.nu", "Uppdrag granskning.",
                 "Tack för att ni tittade!", "Välkomna alla.", "Sista punkten."):
        assert kept in text
    service.shutdown()
    manager.shutdown()


def test_subtitle_filter_off_keeps_every_phrase(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, manager, path = _blocks_run(monkeypatch, tmp_path, filter_on=False)
    assert service.start(str(path), 0, False, "")
    await_status(qtbot, service, "done")
    text = " ".join(_spoken(service))
    for kept in ("Textning: Stina Hedin", "Svensktextning.nu", "Uppdrag granskning.",
                 "www.sdimedia.se", "Tack för att ni tittade."):
        assert kept in text
    service.shutdown()
    manager.shutdown()


def test_subtitle_filter_setting_is_read_once_when_the_run_starts(
    monkeypatch: Any, qtbot: Any, tmp_path: Path
) -> None:
    service, manager, path = _blocks_run(monkeypatch, tmp_path, filter_on=True)
    settings = service._settings
    assert service.start(str(path), 0, False, "")
    settings.filter_subtitle_phrases_value = lambda: False  # changed mid-run: no effect
    await_status(qtbot, service, "done")
    text = " ".join(_spoken(service))
    assert "Textning: Stina Hedin" not in text
    assert "Svensktextning.nu" in text
    service.shutdown()
    manager.shutdown()
