"""M4: proofreading — prompts, providers, streaming, diff, controller, usage."""

import json
import logging
import shutil

import httpx
import pytest

from viska.core.proofread import PROOFREAD_PROVIDERS
from viska.core.proofread import base as proofread_base
from viska.core.proofread.anthropic import AnthropicProofreader
from viska.core.proofread.base import LEVELS, ProofreadError, ProofreadResult, load_prompt
from viska.core.proofread.controller import ProofreadController
from viska.core.proofread.diffview import diff_html
from viska.core.proofread.ollama import OllamaProofreader
from viska.core.proofread.openai_compat import OpenRouterProofreader
from viska.core.settings import SettingsService
from viska.core.usage.tracker import UsageTracker


class TestPrompts:
    def test_all_levels_in_both_languages(self) -> None:
        for level in LEVELS:
            for lang in ("en", "sv"):
                prompt = load_prompt(level, lang)
                assert len(prompt) > 50

    def test_unknown_language_falls_back_to_english(self) -> None:
        assert load_prompt("light", "de") == load_prompt("light", "en")

    def test_unknown_level_raises(self) -> None:
        with pytest.raises(ValueError):
            load_prompt("extreme", "en")

    def test_loads_prompts_from_frozen_bundle_layout(self, tmp_path, monkeypatch) -> None:
        bundled = tmp_path / "_internal" / "viska" / "core" / "proofread" / "prompts"
        shutil.copytree(proofread_base.PROMPTS_DIR, bundled)
        monkeypatch.setattr(proofread_base, "PROMPTS_DIR", bundled)

        for level in LEVELS:
            for language in ("en", "sv"):
                assert proofread_base.load_prompt(level, language)

    def test_missing_bundled_prompt_raises_helpful_error(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(proofread_base, "PROMPTS_DIR", tmp_path / "missing")

        with pytest.raises(ProofreadError) as excinfo:
            proofread_base.load_prompt("light", "en")

        assert excinfo.value.hint == "Reinstall Viska and try again."


class TestDiff:
    def test_marks_replacements(self) -> None:
        html = diff_html("jag heter viska", "jag heter Viska")
        assert "<s" in html and "viska" in html
        assert "<b" in html and "Viska" in html

    def test_identical_text_has_no_markers(self) -> None:
        html = diff_html("samma text", "samma text")
        assert "<s" not in html and "<b" not in html

    def test_escapes_html(self) -> None:
        assert "&lt;b&gt;" in diff_html("<b> x", "<b> y")


def ollama_stream_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.read())
    assert body["options"] == {"temperature": 0}
    lines = [
        json.dumps({"message": {"content": "Hej "}, "done": False}),
        json.dumps({"message": {"content": "världen."}, "done": False}),
        json.dumps({"message": {"content": ""}, "done": True,
                    "prompt_eval_count": 80, "eval_count": 5}),
    ]
    return httpx.Response(200, text="\n".join(lines))


class TestOllama:
    def test_streaming_and_tokens(self) -> None:
        provider = OllamaProofreader(transport=httpx.MockTransport(ollama_stream_handler))
        chunks: list[str] = []
        result = provider.proofread("hej varlden", "standard", "sv", on_chunk=chunks.append)
        assert result.text == "Hej världen."
        assert result.tokens_in == 80 and result.tokens_out == 5
        assert chunks == ["Hej ", "Hej världen."]
        provider.close()

    def test_unreachable_gives_install_hint(self) -> None:
        def offline(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        provider = OllamaProofreader(transport=httpx.MockTransport(offline))
        with pytest.raises(ProofreadError) as excinfo:
            provider.proofread("text", "light", "en")
        assert "ollama" in excinfo.value.hint.lower()
        provider.close()

    def test_empty_response_fails_instead_of_replacing_text(self) -> None:
        def empty(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=json.dumps({"done": True}))

        provider = OllamaProofreader(transport=httpx.MockTransport(empty))
        with pytest.raises(ProofreadError, match="empty response"):
            provider.proofread("behåll texten", "standard", "sv")
        provider.close()

    def test_requires_no_key(self) -> None:
        assert OllamaProofreader.requires_key is False


def sse_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.read())
    assert body["temperature"] == 0
    events = [
        'data: {"choices":[{"delta":{"content":"Fixed "}}]}',
        'data: {"choices":[{"delta":{"content":"text."}}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":90,"completion_tokens":4,"cost":0.00001}}',
        "data: [DONE]",
    ]
    return httpx.Response(200, text="\n".join(events))


class TestOpenRouter:
    def test_sse_stream_and_exact_cost(self) -> None:
        provider = OpenRouterProofreader(
            api_key="k", transport=httpx.MockTransport(sse_handler)
        )
        chunks: list[str] = []
        result = provider.proofread("text", "light", "en", on_chunk=chunks.append)
        assert result.text == "Fixed text."
        assert result.tokens_in == 90
        assert result.cost_uusd == 10
        assert chunks[-1] == "Fixed text."
        provider.close()


def anthropic_handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["x-api-key"] == "k"
    assert request.headers["anthropic-version"]
    events = [
        'data: {"type":"message_start","message":{"usage":{"input_tokens":70}}}',
        'data: {"type":"content_block_delta","delta":{"text":"Rättad "}}',
        'data: {"type":"content_block_delta","delta":{"text":"text."}}',
        'data: {"type":"message_delta","usage":{"output_tokens":3}}',
    ]
    return httpx.Response(200, text="\n".join(events))


class TestAnthropic:
    def test_sse_stream_and_tokens(self) -> None:
        provider = AnthropicProofreader(
            api_key="k", transport=httpx.MockTransport(anthropic_handler)
        )
        result = provider.proofread("rattad text", "standard", "sv")
        assert result.text == "Rättad text."
        assert result.tokens_in == 70 and result.tokens_out == 3
        provider.close()


class FakeProvider:
    model = "fake-model"
    fail = False

    def __init__(self):
        self.seen_override = None

    def proofread(self, text, level, prompt_language, on_chunk=None, system_override=""):
        if self.fail:
            raise ProofreadError("boom", hint="fix")
        self.seen_override = system_override
        if on_chunk:
            on_chunk("Korrigerad")
        return ProofreadResult("Korrigerad text", tokens_in=10, tokens_out=2)

    def close(self):
        pass


class TestController:
    def make(self, qapp, tmp_path, fail=False, tracking=True):
        settings = SettingsService(tmp_path / "config.json")
        settings.usageTrackingEnabled = tracking
        tracker = UsageTracker(tmp_path / "usage.db")
        provider = FakeProvider()
        provider.fail = fail
        self.requested_providers = []

        def factory(pid):
            self.requested_providers.append(pid)
            return provider

        controller = ProofreadController(
            settings, tracker=tracker, provider_factory=factory
        )
        self.settings = settings
        self.provider = provider
        return controller, tracker

    def test_full_flow_with_diff_and_usage(self, qapp, tmp_path, qtbot) -> None:
        controller, tracker = self.make(qapp, tmp_path)
        with qtbot.waitSignal(controller.previewReady, timeout=5000) as blocker:
            controller.request("korrigera text", "standard")
        original, corrected, html = blocker.args
        assert corrected == "Korrigerad text"
        assert "<b" in html
        rows = tracker.daily_summary()
        assert rows and rows[0].provider == "ollama"
        assert rows[0].model == "proofread:fake-model"
        assert rows[0].tokens_in == 10
        tracker.close()

    def test_provider_override_routes_to_cloud(self, qapp, tmp_path, qtbot) -> None:
        controller, tracker = self.make(qapp, tmp_path)
        with qtbot.waitSignal(controller.previewReady, timeout=5000):
            controller.request("text", "standard", "anthropic")
        assert self.requested_providers == ["anthropic"]
        assert tracker.daily_summary()[0].provider == "anthropic"
        tracker.close()

    def test_automatic_request_routes_to_explicit_cloud_provider(
        self, qapp, tmp_path, qtbot
    ) -> None:
        controller, tracker = self.make(qapp, tmp_path)
        with qtbot.waitSignal(controller.automaticReady, timeout=5000):
            assert controller.request_automatic("text", "standard", "openrouter")
        assert self.requested_providers == ["openrouter"]
        assert tracker.daily_summary()[0].provider == "openrouter"
        tracker.close()

    def test_custom_prompt_reaches_provider(self, qapp, tmp_path, qtbot) -> None:
        controller, tracker = self.make(qapp, tmp_path)
        self.settings.proofreadCustomPrompt = "Gör texten formell."
        with qtbot.waitSignal(controller.previewReady, timeout=5000):
            controller.request("text", "light")
        assert self.provider.seen_override == "Gör texten formell."
        tracker.close()

    def test_prompt_preview_returns_bundled_prompt(self, qapp, tmp_path) -> None:
        controller, tracker = self.make(qapp, tmp_path)
        preview = controller.promptPreview("standard")
        assert len(preview) > 50
        tracker.close()

    def test_failure_surfaces_hint(self, qapp, tmp_path, qtbot) -> None:
        controller, tracker = self.make(qapp, tmp_path, fail=True)
        with qtbot.waitSignal(controller.failed, timeout=5000) as blocker:
            controller.request("text", "light")
        assert blocker.args == ["boom", "fix"]
        tracker.close()

    def test_failure_is_logged_without_transcript(self, qapp, tmp_path, qtbot, caplog) -> None:
        transcript = "private dictated transcript"

        class LeakyProvider(FakeProvider):
            def proofread(self, text, level, prompt_language, on_chunk=None, system_override=""):
                raise ProofreadError(f"request failed: {text}")

        settings = SettingsService(tmp_path / "config.json")
        controller = ProofreadController(
            settings, provider_factory=lambda provider_id: LeakyProvider()
        )
        with (
            caplog.at_level(logging.WARNING, logger="viska.proofread"),
            qtbot.waitSignal(controller.failed, timeout=5000),
        ):
            controller.request(transcript, "light")

        assert "Proofreading failed (provider=ollama, level=light" in caplog.text
        assert transcript not in caplog.text

    def test_tracking_off_records_nothing(self, qapp, tmp_path, qtbot) -> None:
        controller, tracker = self.make(qapp, tmp_path, tracking=False)
        with qtbot.waitSignal(controller.previewReady, timeout=5000):
            controller.request("text", "light")
        assert tracker.daily_summary() == []
        tracker.close()

    def test_missing_key_fails_fast(self, qapp, tmp_path, qtbot) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.proofreadProvider = "anthropic"

        def factory(pid):
            raise PermissionError("no API key stored for Anthropic")

        controller = ProofreadController(settings, provider_factory=factory)
        with qtbot.waitSignal(controller.failed, timeout=1000) as blocker:
            controller.request("text", "light")
        assert "API key" in blocker.args[0]


def test_registry() -> None:
    assert set(PROOFREAD_PROVIDERS) == {"ollama", "openrouter", "openai", "anthropic"}
    assert PROOFREAD_PROVIDERS["ollama"].requires_key is False
