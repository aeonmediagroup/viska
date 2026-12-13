"""OpenRouter: an optional fixed provider (zero data retention always applies)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from viska.core.proofread import PROOFREAD_PROVIDERS, provider_options
from viska.core.proofread.base import ProofreadError
from viska.core.proofread.controller import ProofreadController
from viska.core.proofread.openai_compat import OpenRouterProofreader
from viska.core.settings import (
    Settings,
    SettingsService,
    _coerced,
    clean_openrouter_provider,
)
from viska.host.proofread import ProviderProofreader

STREAM = "\n".join([
    'data: {"choices":[{"delta":{"content":"Fixed."},"finish_reason":null}]}',
    'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
    '"usage":{"prompt_tokens":3,"completion_tokens":2}}',
    "data: [DONE]",
])

NO_ENDPOINTS = {"error": {
    "message": "No endpoints found matching your data policy (Zero data retention).",
    "code": 404,
}}


def make(only_provider: str = "", seen: list[dict] | None = None, **kwargs):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, text=STREAM)

    return OpenRouterProofreader(
        api_key="k", transport=httpx.MockTransport(handler),
        only_provider=only_provider, **kwargs,
    )


class TestValidation:
    @pytest.mark.parametrize("value, expected", [
        ("river", "river"),
        ("  nebius  ", "nebius"),
        ("nebius/fp4", "nebius/fp4"),
        ("Google-Vertex", "google-vertex"),
        ("a.b_c-d/e", "a.b_c-d/e"),
        ("", ""),
        ("   ", ""),
        ("river eu", ""),
        ("river;drop", ""),
        ("ríver", ""),
        ('river"', ""),
        ("a" * 80, "a" * 80),
        ("a" * 81, ""),
        (None, ""),
        (7, ""),
    ])
    def test_clean(self, value, expected) -> None:
        assert clean_openrouter_provider(value) == expected

    def test_default_is_empty_and_the_schema_is_unchanged(self) -> None:
        assert Settings().proofread_openrouter_provider == ""
        assert Settings().schema_version == 27

    def test_loading_drops_invalid_values(self) -> None:
        assert _coerced({"proofread_openrouter_provider": "river"}
                        ).proofread_openrouter_provider == "river"
        assert _coerced({"proofread_openrouter_provider": "no spaces"}
                        ).proofread_openrouter_provider == ""
        assert _coerced({"proofread_openrouter_provider": "x" * 200}
                        ).proofread_openrouter_provider == ""
        assert _coerced({"proofread_openrouter_provider": 5}
                        ).proofread_openrouter_provider == ""

    def test_older_files_take_the_default(self) -> None:
        assert _coerced({"schema_version": 27}).proofread_openrouter_provider == ""


class TestSettingsService:
    def test_set_validates_saves_emits_and_reloads(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        settings = SettingsService(path)
        seen: list[str] = []
        settings.proofreadOpenRouterProviderChanged.connect(seen.append)
        assert settings.proofreadOpenRouterProvider == ""
        settings.proofreadOpenRouterProvider = "  River "
        settings.proofreadOpenRouterProvider = "river"  # same value: no second signal
        settings.proofreadOpenRouterProvider = "bad value"  # invalid means any provider
        settings.proofreadOpenRouterProvider = "nebius/fp4"
        assert seen == ["river", "", "nebius/fp4"]
        assert json.loads(path.read_text())["proofread_openrouter_provider"] == "nebius/fp4"
        reloaded = SettingsService(path)
        assert reloaded.proofreadOpenRouterProvider == "nebius/fp4"
        assert reloaded.proofread_openrouter_provider_value() == "nebius/fp4"


class TestRequestBody:
    def test_default_model_is_kimi_k3(self) -> None:
        assert OpenRouterProofreader.default_model == "moonshotai/kimi-k3"
        assert OpenRouterProofreader(api_key="k").model == "moonshotai/kimi-k3"

    def test_without_a_provider_the_body_is_unchanged(self) -> None:
        seen: list[dict] = []
        provider = make(seen=seen)
        provider.proofread("text", "grammar", "en")
        assert seen[0]["provider"] == {"zdr": True}
        assert seen[0]["model"] == "moonshotai/kimi-k3"
        provider.close()

    @pytest.mark.parametrize("slug", ["river", "nebius", "nebius/fp4"])
    def test_a_fixed_provider_is_the_only_one_without_fallbacks(self, slug) -> None:
        seen: list[dict] = []
        provider = make(slug, seen=seen)
        provider.proofread("text", "grammar", "en")
        assert seen[0]["provider"] == {"zdr": True, "only": [slug], "allow_fallbacks": False}
        provider.close()


class TestErrors:
    def _error(self, only_provider: str) -> ProofreadError:
        provider = OpenRouterProofreader(
            api_key="k", model="vendor/model", only_provider=only_provider,
            transport=httpx.MockTransport(lambda r: httpx.Response(404, json=NO_ENDPOINTS)),
        )
        with pytest.raises(ProofreadError) as excinfo:
            provider.proofread("text", "grammar", "en")
        provider.close()
        return excinfo.value

    def test_with_a_provider(self) -> None:
        error = self._error("river")
        assert str(error) == (
            "OpenRouter has no zero-data-retention endpoint for vendor/model at river"
        )
        assert error.hint == (
            "Check the provider name, or leave it empty to let OpenRouter choose. "
            "See https://getviska.app/proofreading/"
        )

    def test_a_provider_that_does_not_serve_the_model(self) -> None:
        body = {"error": {
            "message": "No allowed providers are available for the selected model. "
                       "Providers serving moonshotai/kimi-k3: river, nebius, but your "
                       "request's provider.only preference permits only: nosuch.",
            "code": 404,
        }}
        provider = OpenRouterProofreader(
            api_key="k", model="vendor/model", only_provider="nosuch",
            transport=httpx.MockTransport(lambda r: httpx.Response(404, json=body)),
        )
        with pytest.raises(ProofreadError) as excinfo:
            provider.proofread("text", "grammar", "en")
        provider.close()
        assert str(excinfo.value) == (
            "OpenRouter has no zero-data-retention endpoint for vendor/model at nosuch"
        )

    def test_without_a_provider_the_text_is_unchanged(self) -> None:
        error = self._error("")
        assert str(error) == "OpenRouter has no zero-data-retention provider for vendor/model"
        assert error.hint == "Choose another model. See https://getviska.app/proofreading/"


class TestProviderOptions:
    def test_only_openrouter_takes_the_provider(self) -> None:
        assert provider_options("openrouter", "river") == {"only_provider": "river"}
        assert provider_options("openrouter", "") == {}
        assert provider_options("openai", "river") == {}
        assert provider_options("ollama-cloud", "river") == {}


class TestControllerPaths:
    @pytest.fixture
    def settings(self, qapp, tmp_path) -> SettingsService:
        settings = SettingsService(tmp_path / "config.json")
        settings.proofreadCloudProvider = "openrouter"
        settings.proofreadOpenRouterProvider = "river"
        return settings

    @pytest.fixture(autouse=True)
    def _key(self, monkeypatch) -> None:
        monkeypatch.setattr("viska.core.secrets.get_key_guarded", lambda _id: "k")

    def test_build_provider_uses_the_setting(self, settings) -> None:
        provider = ProofreadController(settings)._build_provider("openrouter")
        assert provider.only_provider == "river"
        assert provider.model == "moonshotai/kimi-k3"

    def test_build_provider_without_a_provider(self, settings) -> None:
        settings.proofreadOpenRouterProvider = ""
        assert ProofreadController(settings)._build_provider("openrouter").only_provider == ""

    def test_other_providers_are_unaffected(self, settings) -> None:
        provider = ProofreadController(settings)._build_provider("openai")
        assert not hasattr(provider, "only_provider")

    def test_an_explicit_provider_wins_over_the_setting(self, settings) -> None:
        controller = ProofreadController(settings)
        assert controller._build_provider("openrouter", None, "nebius").only_provider == "nebius"
        assert controller._build_provider("openrouter", None, "").only_provider == ""

    def test_automatic_config_captures_it_when_queued(self, settings) -> None:
        settings.autoProofreadMode = "cloud"
        controller = ProofreadController(settings)
        config = controller.automatic_config(True)
        assert config.provider_id == "openrouter"
        assert config.openrouter_provider == "river"
        settings.proofreadOpenRouterProvider = "nebius"  # a later change must not leak in
        assert config.openrouter_provider == "river"

    def test_manual_request_config_carries_it(self, settings) -> None:
        config = ProofreadController(settings)._request_config("grammar", "openrouter")
        assert config.openrouter_provider == "river"

    def test_queued_work_builds_the_provider_with_the_captured_value(
        self, settings, monkeypatch
    ) -> None:
        settings.autoProofreadMode = "cloud"
        controller = ProofreadController(settings)
        built: list[tuple] = []

        def build(provider_id, model=None, openrouter_provider=None):
            built.append((provider_id, openrouter_provider))
            raise RuntimeError("stop")

        monkeypatch.setattr(controller, "_build_provider", build)
        config = controller.automatic_config(True)
        settings.proofreadOpenRouterProvider = "nebius"
        controller.request_automatic("text", "grammar", "openrouter", config=config)
        assert built == [("openrouter", "river")]

    def test_rewrite_translate_and_app_mode_configs_keep_it(self, settings) -> None:
        from dataclasses import replace

        config = ProofreadController(settings).automatic_config(True)
        assert replace(config, custom_prompt="x").openrouter_provider == "river"
        assert replace(config, mode="cloud").openrouter_provider == "river"


def _only_openrouter_key(account: str) -> str | None:
    return "k" if account == "openrouter" else None


class TestHost:
    def _reader(self, settings, built):
        class Provider:
            def __init__(self) -> None:
                self.client = SimpleNamespace(timeout=None)

            def close(self) -> None:
                pass

        def real_build(self_):
            built.append(self_._openrouter_provider())
            return Provider()

        reader = ProviderProofreader(settings, key_getter=_only_openrouter_key)
        reader._build = lambda: real_build(reader)  # type: ignore[method-assign]
        return reader

    @pytest.fixture
    def settings(self, qapp, tmp_path) -> SettingsService:
        settings = SettingsService(tmp_path / "config.json")
        settings.proofreadTarget = "cloud"
        settings.proofreadCloudProvider = "openrouter"
        return settings

    def test_the_host_builds_openrouter_with_the_provider(self, settings, monkeypatch) -> None:
        settings.proofreadOpenRouterProvider = "river"
        captured: dict = {}

        class Fake(OpenRouterProofreader):
            def __init__(self, **kwargs) -> None:
                captured.update(kwargs)
                super().__init__(**kwargs)

        monkeypatch.setitem(PROOFREAD_PROVIDERS, "openrouter", Fake)
        reader = ProviderProofreader(settings, key_getter=_only_openrouter_key)
        provider = reader._build()
        assert captured["only_provider"] == "river"
        assert provider.only_provider == "river"
        provider.close()

    def test_a_changed_provider_rebuilds_the_cached_provider(self, settings) -> None:
        built: list[str] = []
        reader = self._reader(settings, built)
        reader._provider()
        reader._provider()
        assert built == [""]
        settings.proofreadOpenRouterProvider = "river"
        reader._provider()
        assert built == ["", "river"]

    def test_the_request_reaches_openrouter_with_the_provider(self, settings) -> None:
        settings.proofreadOpenRouterProvider = "nebius/fp4"
        seen: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content))
            return httpx.Response(200, text=STREAM)

        class Wired(OpenRouterProofreader):
            def __init__(self, **kwargs) -> None:
                super().__init__(transport=httpx.MockTransport(handler), **kwargs)

        reader = ProviderProofreader(
            settings, key_getter=_only_openrouter_key,
            provider_factory=lambda pid, key, model: Wired(
                api_key=key, model=model,
                only_provider=settings.proofread_openrouter_provider_value(),
            ),
        )
        assert asyncio.run(reader.proofread("text", "en", 5.0)) == "Fixed."
        assert seen[0]["provider"]["only"] == ["nebius/fp4"]
        reader.close()


class TestReasoningOff:
    """Proofreading asks OpenRouter for no reasoning; models that insist get a little."""

    def test_reasoning_is_switched_off(self) -> None:
        seen: list[dict] = []
        make(seen=seen).proofread("hej", "intuitive", "sv")
        assert seen[0]["reasoning"] == {"enabled": False}

    def test_mandatory_reasoning_retries_once_with_low_effort(self) -> None:
        seen: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen.append(body)
            if body["reasoning"] == {"enabled": False}:
                return httpx.Response(400, json={"error": {
                    "message": "Reasoning is mandatory for this endpoint and cannot be disabled.",
                    "code": 400}})
            return httpx.Response(200, text=STREAM)

        provider = OpenRouterProofreader(api_key="k", transport=httpx.MockTransport(handler))
        assert provider.proofread("hej", "intuitive", "sv").text == "Fixed."
        assert [b["reasoning"] for b in seen] == [
            {"enabled": False}, {"effort": "low", "exclude": True}]

    def test_provider_raw_message_also_counts(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(400, json={"error": {
                    "message": "Provider returned error", "code": 400,
                    "metadata": {"raw": "reasoning_effort none is not supported for this model"}}})
            return httpx.Response(200, text=STREAM)

        provider = OpenRouterProofreader(api_key="k", transport=httpx.MockTransport(handler))
        assert provider.proofread("hej", "intuitive", "sv").text == "Fixed."
        assert calls == 2

    def test_a_second_refusal_is_an_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {
                "message": "Reasoning is mandatory for this endpoint and cannot be disabled."}})

        provider = OpenRouterProofreader(api_key="k", transport=httpx.MockTransport(handler))
        with pytest.raises(ProofreadError):
            provider.proofread("hej", "intuitive", "sv")
