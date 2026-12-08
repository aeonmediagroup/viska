"""Host mode B5: which proofreading provider the host uses, and the /health flag."""

from __future__ import annotations

import asyncio
import warnings
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")
warnings.filterwarnings("ignore", message=".*httpx2.*")

from starlette.testclient import TestClient  # noqa: E402
from test_host_server import FakeBackend, HostSettings, create_app  # noqa: E402

from viska.core.settings import (  # noqa: E402
    HOST_PROOFREAD_PROVIDERS,
    Settings,
    SettingsService,
    _coerced,
)
from viska.host.proofread import (  # noqa: E402
    MAX_PROOFREAD_DEADLINE_S,
    CachedProbe,
    ProviderProofreader,
    proofread_deadline,
    resolve_target,
)


@pytest.mark.parametrize("chars, expected", [(0, 8.0), (60, 9.0),
                                              (6720, 120.0), (99999, 120.0)])
def test_proofread_deadline(chars: int, expected: float) -> None:
    assert proofread_deadline(chars) == expected


@pytest.fixture
def settings(qapp, tmp_path) -> SettingsService:
    return SettingsService(tmp_path / "config.json")


def keys(**present: str):
    return {name.replace("_", "-"): value for name, value in present.items()}.get


class TestSetting:
    def test_default_is_auto_and_local_service_routing_is_on(self) -> None:
        assert Settings().host_proofread_provider == "auto"
        assert Settings().use_local_host_service is True
        assert HOST_PROOFREAD_PROVIDERS == ("auto", "ollama_cloud", "local")

    def test_public_port_defaults_to_8443_and_only_allows_the_tailscale_ports(self) -> None:
        assert Settings().host_public_port == 8443
        assert _coerced({"host_public_port": 10000}).host_public_port == 10000
        for bad in (8765, "443", None, 0):
            assert _coerced({"host_public_port": bad}).host_public_port == 8443

    def test_unknown_values_fall_back_to_auto(self) -> None:
        assert _coerced({"host_proofread_provider": "gpt"}).host_proofread_provider == "auto"
        assert _coerced({"host_proofread_provider": 3}).host_proofread_provider == "auto"
        assert _coerced({"host_proofread_provider": "local"}).host_proofread_provider == "local"

    def test_service_validates_persists_and_emits(self, settings, tmp_path) -> None:
        seen: list[str] = []
        settings.hostProofreadProviderChanged.connect(seen.append)
        settings.hostProofreadProvider = "nonsense"
        settings.hostProofreadProvider = "ollama_cloud"
        settings.hostProofreadProvider = "ollama_cloud"
        assert seen == ["ollama_cloud"]
        assert SettingsService(tmp_path / "config.json").host_proofread_provider_value() == (
            "ollama_cloud"
        )


class TestResolution:
    def test_auto_prefers_ollama_cloud_when_its_key_exists(self, settings) -> None:
        assert resolve_target(settings, keys(ollama_cloud="k")) == ("ollama-cloud", None)

    def test_auto_without_key_follows_the_apps_own_settings(self, settings) -> None:
        assert resolve_target(settings, keys()) == ("ollama", None)  # target local
        settings.proofreadLocalModel = "qwen3"
        assert resolve_target(settings, keys()) == ("ollama", "qwen3")
        settings.proofreadTarget = "cloud"
        settings.proofreadCloudProvider = "openai"
        settings.proofreadModel = "gpt-x"
        assert resolve_target(settings, keys()) == ("openai", "gpt-x")

    def test_ollama_cloud_is_forced_even_without_a_key(self, settings) -> None:
        settings.hostProofreadProvider = "ollama_cloud"
        settings.proofreadLocalModel = "qwen3"
        assert resolve_target(settings, keys()) == ("ollama-cloud", None)

    def test_local_is_forced_even_with_a_cloud_key(self, settings) -> None:
        settings.hostProofreadProvider = "local"
        settings.proofreadLocalModel = "qwen3"
        assert resolve_target(settings, keys(ollama_cloud="k")) == ("ollama", "qwen3")

    def test_cloud_model_setting_only_applies_to_ollama_cloud(self, settings) -> None:
        settings.proofreadModel = "deepseek-v4.1-flash:custom"
        settings.proofreadCloudProvider = "openai"
        assert resolve_target(settings, keys(ollama_cloud="k")) == ("ollama-cloud", None)
        settings.proofreadCloudProvider = "ollama-cloud"
        assert resolve_target(settings, keys(ollama_cloud="k")) == (
            "ollama-cloud", "deepseek-v4.1-flash:custom"
        )

    def test_the_resolved_provider_is_the_one_built(self, settings) -> None:
        built: list[tuple[str, str, str | None]] = []

        def factory(provider_id, key, model):
            built.append((provider_id, key, model))
            raise RuntimeError("stop")

        reader = ProviderProofreader(settings, key_getter=keys(ollama_cloud="k"),
                                     provider_factory=factory)
        import asyncio

        from viska.host.proofread import ProofreadFailed

        with pytest.raises(ProofreadFailed, match="RuntimeError"):
            asyncio.run(reader.proofread("x", "sv", 1.0))
        assert built == [("ollama-cloud", "k", None)]


class TestProviderReuse:
    def _reader(self, settings, store):
        built: list[tuple[str, str, str | None]] = []

        class Provider:
            def __init__(self) -> None:
                self.client = SimpleNamespace(timeout=None)
                self.closed = False

            def proofread(self, text, level, language, on_chunk=None, system_override=""):
                return SimpleNamespace(text=f"fixed {text}")

            def close(self) -> None:
                self.closed = True

        def factory(provider_id, key, model):
            built.append((provider_id, key, model))
            return Provider()

        settings.hostProofreadProvider = "ollama_cloud"
        return ProviderProofreader(settings, key_getter=store.get,
                                   provider_factory=factory), built

    def test_texts_of_different_length_share_one_provider(self, settings) -> None:
        reader, built = self._reader(settings, {"ollama-cloud": "k"})
        short, long = "kort", "lång " * 400
        assert proofread_deadline(len(short)) != proofread_deadline(len(long))
        first = reader._provider()
        assert asyncio.run(reader.proofread(short, "sv", proofread_deadline(len(short)))) \
            == "fixed kort"
        assert asyncio.run(reader.proofread(long, "sv", proofread_deadline(len(long)))) \
            == f"fixed {long}".strip()
        assert len(built) == 1
        assert reader._provider() is first
        assert not first.closed
        # The shared client carries the fixed ceiling, not a per-call deadline.
        assert first.client.timeout.read == MAX_PROOFREAD_DEADLINE_S
        assert first.client.timeout.connect == 3.0

    def test_a_changed_key_or_model_still_rebuilds(self, settings) -> None:
        store = {"ollama-cloud": "k1"}
        reader, built = self._reader(settings, store)
        first = reader._provider()
        store["ollama-cloud"] = "k2"
        second = reader._provider()
        assert second is not first and first.closed
        settings.proofreadCloudProvider = "ollama-cloud"
        settings.proofreadModel = "other-model"
        third = reader._provider()
        assert third is not second and second.closed
        assert built == [("ollama-cloud", "k1", None), ("ollama-cloud", "k2", None),
                         ("ollama-cloud", "k2", "other-model")]


class TestAvailability:
    def test_cloud_needs_the_key(self, settings) -> None:
        settings.hostProofreadProvider = "ollama_cloud"
        assert ProviderProofreader(settings, key_getter=keys()).available is False
        assert ProviderProofreader(settings, key_getter=keys(ollama_cloud="k")).available is True

    def test_local_needs_a_reachable_ollama_not_a_key(self, settings) -> None:
        settings.hostProofreadProvider = "local"
        up = ProviderProofreader(settings, key_getter=keys(), local_reachable=lambda: True)
        down = ProviderProofreader(settings, key_getter=keys(), local_reachable=lambda: False)
        assert up.available is True and down.available is False

    def test_auto_local_fallback_is_also_probed(self, settings) -> None:
        reader = ProviderProofreader(settings, key_getter=keys(), local_reachable=lambda: False)
        assert reader.available is False

    def test_a_cloud_key_makes_local_ollama_irrelevant(self, settings) -> None:
        reader = ProviderProofreader(
            settings, key_getter=keys(ollama_cloud="k"), local_reachable=lambda: False
        )
        assert reader.available is True

    def test_probe_is_cached_for_thirty_seconds(self) -> None:
        now = [100.0]
        calls: list[int] = []
        probe = CachedProbe(lambda: calls.append(1) or True, ttl=30.0, clock=lambda: now[0])
        assert probe() and probe() and len(calls) == 1
        now[0] += 29.9
        assert probe() and len(calls) == 1
        now[0] += 0.2
        assert probe() and len(calls) == 2

    def test_probe_caches_a_failure_too(self) -> None:
        now = [0.0]
        answers = iter([False, True])
        probe = CachedProbe(lambda: next(answers), ttl=30.0, clock=lambda: now[0])
        assert probe() is False and probe() is False
        now[0] = 31.0
        assert probe() is True

    def test_ollama_probe_uses_a_one_second_timeout(self, monkeypatch) -> None:
        import httpx

        import viska.host.proofread as mod

        seen: dict = {}

        def fake_get(url, timeout):
            seen.update(url=url, timeout=timeout)
            return httpx.Response(200)

        monkeypatch.setattr(mod.httpx, "get", fake_get)
        assert mod.ollama_reachable() is True
        assert seen == {"url": "http://localhost:11434/api/version", "timeout": 1.0}

        def refuse(url, timeout):
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(mod.httpx, "get", refuse)
        assert mod.ollama_reachable() is False


class TestHealthFlag:
    def health(self, settings, reader, allow=True) -> bool:
        cfg = HostSettings(allow_proofread=allow)
        with TestClient(create_app(FakeBackend(), lambda: cfg, lambda: "t", reader)) as c:
            return bool(c.get("/health").json()["proofread"])

    def test_true_only_when_the_chosen_provider_is_usable(self, settings) -> None:
        settings.hostProofreadProvider = "ollama_cloud"
        assert self.health(settings, ProviderProofreader(settings, key_getter=keys())) is False
        assert self.health(
            settings, ProviderProofreader(settings, key_getter=keys(ollama_cloud="k"))
        ) is True

    def test_local_ollama_down_means_false(self, settings) -> None:
        settings.hostProofreadProvider = "local"
        for reachable in (True, False):
            reader = ProviderProofreader(
                settings, key_getter=keys(), local_reachable=lambda r=reachable: r
            )
            assert self.health(settings, reader) is reachable

    def test_false_when_the_host_disallows_it_whatever_the_provider(self, settings) -> None:
        reader = ProviderProofreader(settings, key_getter=keys(ollama_cloud="k"))
        assert self.health(settings, reader, allow=False) is False
