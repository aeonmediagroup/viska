"""Finalization regression tests: one effective text reaches every consumer."""

from PySide6.QtCore import QObject, Signal

from viska.core.delivery import FinalizationPipeline
from viska.core.settings import SettingsService


class FakeProofreader(QObject):
    automaticReady = Signal(str, str)
    automaticFailed = Signal(str, str, str)
    busyChanged = Signal(bool)

    def __init__(self, start: bool = True) -> None:
        super().__init__()
        self.start = start
        self.busy = False
        self.calls: list[tuple[str, str, str]] = []

    def request_automatic(self, text: str, level: str, provider_id: str) -> bool:
        self.calls.append((text, level, provider_id))
        if self.start:
            self.busy = True
            self.busyChanged.emit(True)
        return self.start


def make_pipeline(qapp, tmp_path, mode: str, start: bool = True):
    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = mode
    settings.autoProofreadLevel = "light"
    proofreader = FakeProofreader(start)
    return FinalizationPipeline(settings, proofreader), proofreader


def test_auto_proofread_off_delivers_raw_once(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("raw text")
    assert delivered == ["raw text"]
    assert proofreader.calls == []


def test_auto_proofread_success_delivers_corrected_once(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("raw text")
    assert delivered == []
    assert proofreader.calls == [("raw text", "light", "ollama")]
    proofreader.automaticReady.emit("raw text", "final text")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    proofreader.automaticReady.emit("raw text", "duplicate")
    assert delivered == ["final text"]


def test_auto_proofread_failure_delivers_raw_once_with_status(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("raw text")
    proofreader.automaticFailed.emit("raw text", "Ollama offline", "Start Ollama.")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    proofreader.automaticFailed.emit("raw text", "duplicate", "")
    assert delivered == ["raw text"]
    assert statuses and "Automatic proofreading failed" in statuses[0]


def test_auto_proofread_unavailable_delivers_raw_once(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local", start=False)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("raw text")
    assert delivered == ["raw text"]
    assert proofreader.calls == [("raw text", "light", "ollama")]
    assert statuses and "unavailable" in statuses[0]


def test_automatic_requests_are_finalized_in_order(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("first raw")
    pipeline.finalize("second raw")
    assert proofreader.calls == [("first raw", "light", "ollama")]
    proofreader.automaticReady.emit("first raw", "first final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    assert proofreader.calls == [
        ("first raw", "light", "ollama"),
        ("second raw", "light", "ollama"),
    ]
    proofreader.automaticReady.emit("second raw", "second final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    assert delivered == ["first final", "second final"]


def test_automatic_requests_keep_their_delivery_contexts_in_order(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[tuple[str, object]] = []
    pipeline.finalTextWithContext.connect(lambda text, context: delivered.append((text, context)))
    first_context = object()
    second_context = object()
    pipeline.finalize("first raw", first_context)
    pipeline.finalize("second raw", second_context)

    proofreader.automaticReady.emit("first raw", "first final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    proofreader.automaticReady.emit("second raw", "second final")

    assert delivered == [("first final", first_context), ("second final", second_context)]


def test_cloud_mode_routes_to_explicit_provider(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = "cloud"
    settings.proofreadCloudProvider = "anthropic"
    settings.autoProofreadLevel = "standard"
    proofreader = FakeProofreader()
    pipeline = FinalizationPipeline(settings, proofreader)

    pipeline.finalize("private transcript")

    assert proofreader.calls == [
        ("private transcript", "standard", "anthropic")
    ]
