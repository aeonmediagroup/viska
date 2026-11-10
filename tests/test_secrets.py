"""S3-2: secrets — keyring wrapper and the provider controller."""

import pytest

import viska.core.secrets as secrets_mod
from viska.core.cloudproviders import CloudProvidersController
from viska.core.engines.cloud import CLOUD_ENGINES


class FakeKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self.store.get((service, user))

    def set_password(self, service: str, user: str, value: str) -> None:
        self.store[(service, user)] = value

    def delete_password(self, service: str, user: str) -> None:
        if (service, user) not in self.store:
            raise secrets_mod.keyring.errors.PasswordDeleteError("missing")
        del self.store[(service, user)]

    def get_keyring(self):
        return self


@pytest.fixture
def fake_keyring(monkeypatch):
    import keyring.errors as real_errors

    fake = FakeKeyring()
    fake.errors = real_errors  # secrets.py references keyring.errors
    monkeypatch.setattr(secrets_mod, "keyring", fake, raising=False)
    import viska.core.keyring_guard as guard

    monkeypatch.setattr(guard, "keyring", fake)
    return fake


class TestSecrets:
    def test_round_trip(self, fake_keyring) -> None:
        assert secrets_mod.get_key("groq") is None
        assert secrets_mod.set_key("groq", "gsk_test")
        assert secrets_mod.get_key("groq") == "gsk_test"
        assert secrets_mod.delete_key("groq")
        assert secrets_mod.get_key("groq") is None

    def test_delete_missing_returns_false(self, fake_keyring) -> None:
        assert not secrets_mod.delete_key("nothing")

    def test_availability_probe_never_raises(self) -> None:
        ok, detail = secrets_mod.keyring_available()
        assert isinstance(ok, bool) and detail


class FakeEngine:
    name = "Fake"

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok

    def load(self) -> None:
        pass

    def unload(self) -> None:
        pass

    def test_connection(self) -> tuple[bool, str]:
        return self.ok, "Fake: OK" if self.ok else "Fake: nope"


class TestProvidersController:
    def test_lists_all_providers_with_key_flags(self, qapp, fake_keyring) -> None:
        secrets_mod.set_key("groq", "x")
        controller = CloudProvidersController()
        rows = {row["id"]: row for row in controller._get_providers()}
        # STT providers + proofread-only key consumers (Ollama Cloud, Anthropic)
        assert set(rows) == set(CLOUD_ENGINES) | {"ollama-cloud", "anthropic"}
        assert rows["groq"]["hasKey"] is True
        assert rows["openai"]["hasKey"] is False
        # Only real STT engines may appear in the transcription engine picker.
        assert rows["groq"]["stt"] is True
        assert rows["ollama-cloud"]["stt"] is False
        assert rows["anthropic"]["stt"] is False

    def test_ollama_cloud_is_labelled_and_sorts_first_among_proofreading_only(
        self, qapp, fake_keyring
    ) -> None:
        controller = CloudProvidersController()
        rows = controller._get_providers()
        proofread_only_ids = [
            row["id"] for row in rows if row["id"] not in CLOUD_ENGINES
        ]
        assert proofread_only_ids[0] == "ollama-cloud"
        ollama_cloud = next(row for row in rows if row["id"] == "ollama-cloud")
        assert ollama_cloud["name"] == "Ollama Cloud (proofreading)"

    def test_set_and_delete_key_emit(self, qapp, fake_keyring, qtbot) -> None:
        controller = CloudProvidersController()
        with qtbot.waitSignal(controller.providersChanged):
            controller.setKey("groq", "  gsk_padded  ")
        assert secrets_mod.get_key("groq") == "gsk_padded"
        with qtbot.waitSignal(controller.providersChanged):
            controller.deleteKey("groq")
        assert secrets_mod.get_key("groq") is None

    def test_unknown_provider_or_empty_key_ignored(self, qapp, fake_keyring) -> None:
        controller = CloudProvidersController()
        controller.setKey("notaprovider", "x")
        controller.setKey("groq", "   ")
        assert secrets_mod.get_key("groq") is None

    def test_test_connection_success(self, qapp, fake_keyring, qtbot) -> None:
        secrets_mod.set_key("groq", "k")
        controller = CloudProvidersController(engine_factory=lambda p, k: FakeEngine(True))
        with qtbot.waitSignal(controller.testResult, timeout=5000) as blocker:
            controller.testConnection("groq")
        assert blocker.args == ["groq", True, "Fake: OK"]

    def test_test_connection_without_key(self, qapp, fake_keyring, qtbot) -> None:
        controller = CloudProvidersController(engine_factory=lambda p, k: FakeEngine())
        with qtbot.waitSignal(controller.testResult, timeout=5000) as blocker:
            controller.testConnection("groq")
        assert blocker.args[1] is False


class TestHostToken:
    def test_generated_once_and_stored_in_the_keyring(self, fake_keyring, monkeypatch) -> None:
        monkeypatch.delenv("VISKA_HOST_TOKEN", raising=False)
        assert secrets_mod.get_host_token() is None
        token = secrets_mod.ensure_host_token()
        assert token is not None and len(token) >= 43  # token_urlsafe(32)
        assert fake_keyring.store[(secrets_mod.SERVICE, "viska-host")] == token
        assert secrets_mod.ensure_host_token() == token  # stable across calls

    def test_rotation_replaces_the_token(self, fake_keyring, monkeypatch) -> None:
        monkeypatch.delenv("VISKA_HOST_TOKEN", raising=False)
        first = secrets_mod.ensure_host_token()
        second = secrets_mod.rotate_host_token()
        assert second is not None and second != first
        assert secrets_mod.get_host_token() == second

    def test_environment_override_wins_and_is_never_stored(
        self, fake_keyring, monkeypatch
    ) -> None:
        secrets_mod.set_key("viska-host", "from-keyring")
        monkeypatch.setenv("VISKA_HOST_TOKEN", "  from-env-0123456789  ")
        assert secrets_mod.get_host_token() == "from-env-0123456789"
        assert secrets_mod.ensure_host_token() == "from-env-0123456789"
        assert fake_keyring.store[(secrets_mod.SERVICE, "viska-host")] == "from-keyring"

    def test_keyring_error_never_rotates_existing_token(self, fake_keyring, monkeypatch) -> None:
        monkeypatch.delenv("VISKA_HOST_TOKEN", raising=False)
        account = (secrets_mod.SERVICE, secrets_mod.HOST_TOKEN_ACCOUNT)
        fake_keyring.store[account] = "existing"

        def unavailable(_service, _account):
            raise RuntimeError("locked")

        monkeypatch.setattr(fake_keyring, "get_password", unavailable)
        assert secrets_mod.ensure_host_token() is None
        assert fake_keyring.store[account] == "existing"

    def test_null_keyring_is_not_mistaken_for_storage(self, monkeypatch) -> None:
        # The test suite runs on the null backend: writes vanish silently.
        monkeypatch.delenv("VISKA_HOST_TOKEN", raising=False)
        assert secrets_mod.rotate_host_token() is None
        assert secrets_mod.ensure_host_token() is None


def test_remote_token_is_scoped_to_normalized_address(fake_keyring) -> None:
    first = "https://gpu-one.ts.net"
    second = "https://gpu-two.ts.net"
    assert not secrets_mod.set_remote_host_token("", "token")
    assert secrets_mod.get_remote_host_token("") is None
    assert not secrets_mod.delete_remote_host_token("")
    assert secrets_mod.set_remote_host_token(first + "/path", "one")
    assert secrets_mod.set_remote_host_token(second, "two")
    assert fake_keyring.store[(secrets_mod.SERVICE, f"viska-remote-host:{first}")] == "one"
    assert secrets_mod.get_remote_host_token(first) == "one"
    assert secrets_mod.get_remote_host_token(second) == "two"
    assert secrets_mod.delete_remote_host_token(first)
    assert secrets_mod.get_remote_host_token(second) == "two"


def test_remote_token_migrates_legacy_only_after_successful_write(
    fake_keyring, monkeypatch
) -> None:
    url = "https://gpu.ts.net"
    legacy = (secrets_mod.SERVICE, secrets_mod.REMOTE_HOST_ACCOUNT)
    fake_keyring.store[legacy] = "legacy"
    original = secrets_mod.set_key
    monkeypatch.setattr(secrets_mod, "set_key", lambda account, token: False)
    assert secrets_mod.get_remote_host_token(url) == "legacy"
    assert legacy in fake_keyring.store
    monkeypatch.setattr(secrets_mod, "set_key", original)
    assert secrets_mod.get_remote_host_token(url) == "legacy"
    assert legacy not in fake_keyring.store
    assert fake_keyring.store[(secrets_mod.SERVICE, f"viska-remote-host:{url}")] == "legacy"
