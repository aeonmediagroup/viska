"""Finalization regression tests: one effective text reaches every consumer."""

import pytest
from PySide6.QtCore import QObject, Signal

from viska.core.delivery import FinalizationPipeline
from viska.core.proofread.controller import AutomaticProofreadConfig, ProofreadController
from viska.core.settings import SettingsService


class FakeProofreader(QObject):
    automaticReady = Signal(str, str)
    automaticFailed = Signal(str, str, str)
    busyChanged = Signal(bool)

    def __init__(self, settings: SettingsService, start: bool = True) -> None:
        super().__init__()
        self.settings = settings
        self.start = start
        self.busy = False
        self.calls: list[tuple[str, str, str]] = []
        self.configs: list[AutomaticProofreadConfig] = []

    def automatic_config(self, override: bool | None = None) -> AutomaticProofreadConfig:
        if override is None:
            mode = self.settings.autoProofreadMode
        else:
            mode = "off" if not override else self.settings.proofreadTarget
        provider_id = "ollama" if mode == "local" else self.settings.proofreadCloudProvider
        model = (
            self.settings.proofread_local_model_value()
            if provider_id == "ollama"
            else self.settings.proofread_model_value()
        )
        return AutomaticProofreadConfig(
            mode, self.settings.autoProofreadLevel, provider_id, model, "en",
            self.settings.proofread_custom_prompt_value(),
        )

    def request_automatic(
        self, text: str, level: str, provider_id: str, *, config: AutomaticProofreadConfig
    ) -> bool:
        self.calls.append((text, level, provider_id))
        self.configs.append(config)
        if self.start:
            self.busy = True
            self.busyChanged.emit(True)
        return self.start


def make_pipeline(qapp, tmp_path, mode: str, start: bool = True):
    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = mode
    settings.autoProofreadLevel = "grammar"
    proofreader = FakeProofreader(settings, start)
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
    assert proofreader.calls == [("raw text", "grammar", "ollama")]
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
    assert proofreader.calls == [("raw text", "grammar", "ollama")]
    assert statuses and "unavailable" in statuses[0]


def test_automatic_requests_are_finalized_in_order(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("first raw")
    pipeline.finalize("second raw")
    assert proofreader.calls == [("first raw", "grammar", "ollama")]
    proofreader.automaticReady.emit("first raw", "first final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    assert proofreader.calls == [
        ("first raw", "grammar", "ollama"),
        ("second raw", "grammar", "ollama"),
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


def test_identical_queued_requests_keep_their_delivery_contexts(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[tuple[str, object]] = []
    pipeline.finalTextWithContext.connect(lambda text, context: delivered.append((text, context)))
    first_context = object()
    second_context = object()
    pipeline.finalize("same raw", first_context)
    pipeline.finalize("same raw", second_context)

    proofreader.automaticReady.emit("same raw", "first final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    proofreader.automaticReady.emit("same raw", "second final")

    assert delivered == [("first final", first_context), ("second final", second_context)]


def test_queued_request_keeps_its_original_settings(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    pipeline.finalize("first raw")
    pipeline.finalize("second raw")
    proofreader.settings.autoProofreadMode = "cloud"
    proofreader.settings.proofreadCloudProvider = "anthropic"
    proofreader.settings.proofreadModel = "new-cloud-model"

    proofreader.automaticReady.emit("first raw", "first final")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)

    assert proofreader.calls == [
        ("first raw", "grammar", "ollama"),
        ("second raw", "grammar", "ollama"),
    ]
    assert proofreader.configs[1].model == ""


def test_synchronous_factory_failure_delivers_raw_once(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = "local"
    settings.autoProofreadLevel = "grammar"
    proofreader = ProofreadController(
        settings, provider_factory=lambda provider_id: (_ for _ in ()).throw(ValueError("offline"))
    )
    pipeline = FinalizationPipeline(settings, proofreader)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)

    pipeline.finalize("raw text")

    assert delivered == ["raw text"]
    assert len(statuses) == 1
    assert "failed" in statuses[0] and "offline" in statuses[0]


def test_synchronous_automatic_success_delivers_corrected_once(qapp, tmp_path) -> None:
    class SynchronousProofreader(FakeProofreader):
        def request_automatic(self, text, level, provider_id, *, config):
            self.calls.append((text, level, provider_id))
            self.configs.append(config)
            self.automaticReady.emit(text, "synchronous final")
            return True

    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = "local"
    proofreader = SynchronousProofreader(settings)
    pipeline = FinalizationPipeline(settings, proofreader)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)

    pipeline.finalize("raw text")

    assert delivered == ["synchronous final"]
    assert statuses == []


def test_unavailable_queued_request_recovers_with_the_next_request(qapp, tmp_path) -> None:
    class RecoveringProofreader(FakeProofreader):
        def request_automatic(self, text, level, provider_id, *, config):
            self.calls.append((text, level, provider_id))
            self.configs.append(config)
            self.busy = True
            self.busyChanged.emit(True)
            return True

    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = "local"
    proofreader = RecoveringProofreader(settings)
    pipeline = FinalizationPipeline(settings, proofreader)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)

    pipeline.finalize("first raw")
    pipeline.finalize("second raw")
    proofreader.automaticFailed.emit("first raw", "offline", "")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    proofreader.automaticReady.emit("second raw", "second final")

    assert delivered == ["first raw", "second final"]
    assert len(statuses) == 1


def test_shutdown_delivers_pending_and_queued_raw_but_not_future(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[tuple[str, object]] = []
    contexts = [object(), object()]
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    pipeline.finalize("pending", contexts[0])
    pipeline.finalize("queued", contexts[1])

    pipeline.shutdown()
    pipeline.shutdown()
    proofreader.automaticReady.emit("pending", "late")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    pipeline.finalize("future")

    assert delivered == [("pending", contexts[0]), ("queued", contexts[1])]


def test_cloud_mode_routes_to_explicit_provider(qapp, tmp_path) -> None:
    settings = SettingsService(tmp_path / "config.json")
    settings.autoProofreadMode = "cloud"
    settings.proofreadCloudProvider = "anthropic"
    settings.autoProofreadLevel = "intuitive"
    proofreader = FakeProofreader(settings)
    pipeline = FinalizationPipeline(settings, proofreader)

    pipeline.finalize("private transcript")

    assert proofreader.calls == [
        ("private transcript", "intuitive", "anthropic")
    ]


def test_finalize_proofread_true_overrides_a_disabled_switch(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)

    pipeline.finalize("raw text", proofread=True)

    assert delivered == []
    assert proofreader.calls == [("raw text", "grammar", "ollama")]


def test_finalize_proofread_false_overrides_an_enabled_switch(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)

    pipeline.finalize("raw text", proofread=False)

    assert delivered == ["raw text"]
    assert proofreader.calls == []


def test_skip_host_owned_proofread_never_requests_local(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local", start=False)
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("host text", skip_local_proofread=True)
    assert delivered == ["host text"]
    assert proofreader.calls == []
    assert statuses == []
    pipeline.finalize("local text")
    assert proofreader.calls == [("local text", "grammar", "ollama")]
    assert statuses and "unavailable" in statuses[-1]


def test_voice_submit_off_preserves_the_word(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, _ = make_pipeline(qapp, tmp_path, mode="off")
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    pipeline.finalize("Hello send.", DeliveryContext(external=True), language="en")
    assert delivered[0][0] == "Hello send."
    assert delivered[0][1].submit is False


def test_voice_submit_without_proofreading(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.voiceSubmit = True
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    pipeline.finalize("Hello send.", DeliveryContext(external=True), language="en")
    assert delivered[0][0] == "Hello"
    assert delivered[0][1].submit is True


def test_voice_submit_after_proofreading_and_failure(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    proofreader.settings.voiceSubmit = True
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    pipeline.finalize("First send", DeliveryContext(external=True), language="en")
    proofreader.automaticReady.emit("First", "First corrected")
    proofreader.busy = False
    proofreader.busyChanged.emit(False)
    pipeline.finalize("Second send", DeliveryContext(external=True), language="en")
    proofreader.automaticFailed.emit("Second", "offline", "")
    assert [(text, ctx.submit) for text, ctx in delivered] == [
        ("First corrected", True), ("Second", True),
    ]


def test_voice_submit_survives_post_command(qapp, qtbot, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.voiceSubmit = True
    proofreader.settings.postCommand = "cat"
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    with qtbot.waitSignal(pipeline.finalTextWithContext, timeout=3000):
        pipeline.finalize("Hello send", DeliveryContext(external=True), language="en")
    assert delivered[0][0] == "Hello"
    assert delivered[0][1].submit is True


def test_voice_submit_survives_shutdown(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    proofreader.settings.voiceSubmit = True
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    pipeline.finalize("Hello send", DeliveryContext(external=True), language="en")
    pipeline.shutdown()
    assert delivered[0][0] == "Hello"
    assert delivered[0][1].submit is True


def test_app_mode_chat_changes_local_prompt(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext
    from viska.core.proofread.base import load_style_hint

    pipeline, reader = make_pipeline(qapp, tmp_path, mode="local")
    pipeline._settings.proofreadLevel = "intuitive"
    pipeline._settings.addAppMode("slack")
    pipeline.finalize("text", context=DeliveryContext(external=True, app_id="com.Slack"))
    assert len(reader.configs) == 1
    assert reader.configs[0].custom_prompt.endswith(load_style_hint("chat", "en"))


def test_app_mode_off_translate_and_no_app(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, reader = make_pipeline(qapp, tmp_path, mode="local")
    pipeline._settings.addAppMode("slack")
    pipeline._settings.setAppModeStyle(0, "off")
    pipeline.finalize("off", context=DeliveryContext(external=True, app_id="Slack"))
    assert reader.calls == []
    pipeline.finalize("no app", context=DeliveryContext(external=True))
    assert reader.calls == [("no app", "grammar", "ollama")]
    reader.busy = False
    reader.automaticReady.emit("no app", "finished")
    pipeline.finalize("translate", context=DeliveryContext(external=True, app_id="Slack"),
                      translate=True)
    assert reader.calls[-1][0] == "translate"


def test_replacement_is_not_applied_twice_when_the_model_returns_the_text_unchanged(
    qapp, tmp_path
) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    settings = proofreader.settings
    assert settings.addReplacement("Viska", "Viska AB")
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("Hej Viska")
    assert proofreader.calls[0][0] == "Hej Viska AB"  # first pass, before the model
    proofreader.automaticReady.emit("Hej Viska AB", "Hej Viska AB")  # model changed nothing
    assert delivered == ["Hej Viska AB"]  # second pass, after the model


SLOW_FIRST = 'read x; case "$x" in slow*) sleep 1;; esac; echo "$x"'


def test_slow_post_command_does_not_let_a_later_result_overtake_it(qapp, qtbot, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.postCommand = SLOW_FIRST
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("slow A")
    pipeline.finalize("fast B")
    qtbot.waitUntil(lambda: len(delivered) == 2, timeout=5000)
    assert delivered == ["slow A", "fast B"]


def test_timed_out_command_delivers_its_fallback_before_the_next_result(
    qapp, qtbot, tmp_path
) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    pipeline.command_timeout_ms = 400
    proofreader.settings.postCommand = 'read x; case "$x" in slow*) sleep 5;; esac; echo "$x!"'
    delivered: list[str] = []
    statuses: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.statusChanged.connect(statuses.append)
    pipeline.finalize("slow A")
    pipeline.finalize("fast B")
    qtbot.waitUntil(lambda: len(delivered) == 2, timeout=5000)
    assert delivered == ["slow A", "fast B!"]  # A's text unchanged, then B's output
    assert len(statuses) == 1 and "post-processing command failed" in statuses[0]
    pipeline.finalize("fast C")  # the queue is not stuck
    qtbot.waitUntil(lambda: len(delivered) == 3, timeout=5000)
    assert delivered[2] == "fast C!"


def test_command_that_cannot_start_frees_its_place_exactly_once(
    qapp, qtbot, tmp_path, monkeypatch
) -> None:
    from PySide6.QtCore import QProcess

    import viska.core.delivery as delivery_module

    class NeverStarts(QProcess):
        def start(self, *args, **kwargs) -> None:
            self.errorOccurred.emit(QProcess.ProcessError.FailedToStart)
            self.errorOccurred.emit(QProcess.ProcessError.FailedToStart)  # reported twice

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.postCommand = "cat"
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    monkeypatch.setattr(delivery_module, "QProcess", NeverStarts)
    pipeline.finalize("A")
    monkeypatch.setattr(delivery_module, "QProcess", QProcess)
    pipeline.finalize("B")
    qtbot.waitUntil(lambda: len(delivered) == 2, timeout=5000)
    assert delivered == ["A", "B"]
    qtbot.wait(100)
    assert delivered == ["A", "B"]  # the repeated error did not deliver A again


def test_shutdown_delivers_running_commands_in_order(qapp, qtbot, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.postCommand = SLOW_FIRST
    delivered: list[str] = []
    pipeline.finalText.connect(delivered.append)
    pipeline.finalize("slow A")
    pipeline.finalize("fast B")
    pipeline.shutdown()
    assert delivered == ["slow A", "fast B"]


def _delivered(pipeline):
    delivered = []
    pipeline.finalTextWithContext.connect(lambda text, ctx: delivered.append((text, ctx)))
    return delivered


@pytest.mark.parametrize(("language", "text", "expected", "submit"), [
    ("sv", "Vi ses imorgon skicka", "Vi ses imorgon", True),
    ("sv-SE", "Vi ses imorgon skicka", "Vi ses imorgon", True),
    ("en", "See you tomorrow send", "See you tomorrow", True),
    ("de", "Bis morgen send", "Bis morgen send", False),
    ("de", "Bis morgen skicka", "Bis morgen skicka", False),
    ("fr", "À demain send", "À demain send", False),
    ("pt", "Até amanhã send", "Até amanhã send", False),
    ("auto", "See you send", "See you send", False),
    ("", "See you send", "See you send", False),
])
def test_voice_submit_follows_the_dictation_language(
    qapp, tmp_path, language, text, expected, submit
) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.voiceSubmit = True
    delivered = _delivered(pipeline)
    pipeline.finalize(text, DeliveryContext(external=True), language=language)
    assert delivered[0][0] == expected
    assert delivered[0][1].submit is submit


def test_voice_submit_without_a_language_never_sends(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.voiceSubmit = True
    delivered = _delivered(pipeline)
    pipeline.finalize("Hello send", DeliveryContext(external=True))
    assert delivered[0][0] == "Hello send"
    assert delivered[0][1].submit is False


def test_voice_submit_ignores_the_proofread_prompt_language(qapp, tmp_path) -> None:
    from viska.core.inject.router import DeliveryContext

    # The proofreader's prompt language is "en" (FakeProofreader), but the
    # recording was dictated in German: "send" is just a word.
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.voiceSubmit = True
    delivered = _delivered(pipeline)
    pipeline.finalize("Das ist send", DeliveryContext(external=True), language="de")
    assert delivered[0] == ("Das ist send", delivered[0][1])
    assert delivered[0][1].submit is False


@pytest.mark.parametrize(("language", "text", "expected"), [
    ("de", "hallo new line welt question mark", "hallo new line welt question mark"),
    ("de", "hallo ny rad welt frågetecken", "hallo ny rad welt frågetecken"),
    ("auto", "hello new line world", "hello new line world"),
    ("", "hello new line world", "hello new line world"),
    ("en", "hello new line world", "hello\nWorld"),
    ("sv", "hej ny rad världen", "hej\nVärlden"),
])
def test_spoken_punctuation_follows_the_dictation_language(
    qapp, tmp_path, language, text, expected
) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="off")
    proofreader.settings.spokenPunctuation = True
    delivered = _delivered(pipeline)
    pipeline.finalize(text, language=language)
    assert delivered[0][0] == expected


def _release(proofreader) -> None:
    proofreader.busy = False
    proofreader.busyChanged.emit(False)


def test_last_result_after_a_proofread_dictation(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    pairs: list[tuple[str, str]] = []
    pipeline.finalTextWithOriginal.connect(lambda t, o: pairs.append((t, o)))
    seen: list[tuple[str, bool]] = []
    pipeline.finalText.connect(lambda _t: seen.append((pipeline.lastRawText,
                                                       pipeline.lastWasProofread)))
    assert pipeline.lastRawText == "" and pipeline.lastWasProofread is False
    pipeline.finalize("hej varlden")
    proofreader.automaticReady.emit("hej varlden", "Hej världen.")
    assert pairs == [("Hej världen.", "hej varlden")]
    assert pipeline.lastRawText == "hej varlden"
    assert pipeline.lastWasProofread is True
    assert pipeline.lastFinalText == "Hej världen."
    # The properties already describe this dictation when finalText is emitted.
    assert seen == [("hej varlden", True)]


def test_original_is_after_replacements_and_before_the_model(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    assert proofreader.settings.addReplacement("viska", "Viska AB")
    pipeline.finalize("hej viska")
    sent = proofreader.calls[0][0]
    assert sent == "hej Viska AB"
    proofreader.automaticReady.emit(sent, "Hej, Viska AB.")
    assert pipeline.lastRawText == "hej Viska AB"


def test_unchanged_proofread_keeps_no_original(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    pairs: list[tuple[str, str]] = []
    pipeline.finalTextWithOriginal.connect(lambda t, o: pairs.append((t, o)))
    pipeline.finalize("Redan rätt.")
    proofreader.automaticReady.emit("Redan rätt.", "Redan rätt.")
    assert pairs == [("Redan rätt.", "")]
    assert pipeline.lastRawText == ""
    assert pipeline.lastWasProofread is True
    assert pipeline.restoreOriginal() is False


def test_last_result_without_proofreading_clears_the_previous_original(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    pipeline.finalize("ett")
    proofreader.automaticReady.emit("ett", "Ett.")
    _release(proofreader)
    assert pipeline.lastRawText == "ett"
    pipeline.finalize("två", proofread=False)
    assert pipeline.lastRawText == ""
    assert pipeline.lastWasProofread is False
    assert pipeline.lastFinalText == "två"


def test_failed_proofreading_has_no_original(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    pipeline.finalize("fel")
    proofreader.automaticFailed.emit("fel", "boom", "")
    assert pipeline.lastRawText == ""
    assert pipeline.lastWasProofread is False
    assert pipeline.lastFinalText == "fel"


def test_restore_original_requests_the_text_once(qapp, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    requested: list[str] = []
    pipeline.originalRestoreRequested.connect(requested.append)
    assert pipeline.restoreOriginal() is False
    pipeline.finalize("hej")
    proofreader.automaticReady.emit("hej", "Hej.")
    assert pipeline.restoreOriginal() is True
    assert requested == ["hej"]


def test_original_survives_a_post_command(qapp, qtbot, tmp_path) -> None:
    pipeline, proofreader = make_pipeline(qapp, tmp_path, mode="local")
    proofreader.settings.postCommand = "cat"
    pipeline.finalize("hej")
    proofreader.automaticReady.emit("hej", "Hej.")
    qtbot.waitUntil(lambda: pipeline.lastFinalText == "Hej.", timeout=5000)
    assert pipeline.lastRawText == "hej"
    assert pipeline.lastWasProofread is True
