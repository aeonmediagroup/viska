"""Host mode B4: the remote GPU client engine, its settings and the dictation fallback."""

import json
import logging
import threading
import time

import httpx
import pytest

np = pytest.importorskip("numpy")

from test_dictation import FAKE_MODEL, FakeEngine, FakeRecorder  # noqa: E402
from test_secrets import FakeKeyring  # noqa: E402

import viska.core.dictation as dictation_mod  # noqa: E402
import viska.core.engines.remote as remote_mod  # noqa: E402
import viska.core.secrets as secrets_mod  # noqa: E402
from viska.core.dictation import DictationService  # noqa: E402
from viska.core.engines.base import EngineNotLoaded, EngineUnavailable  # noqa: E402
from viska.core.engines.remote import (  # noqa: E402
    REMOTE_HOST_ENGINE_ID,
    RemoteHostEngine,
    RemoteHostError,
)
from viska.core.remotehost import RemoteHostController  # noqa: E402
from viska.core.settings import (  # noqa: E402
    ACTIVE_LANGUAGES,
    Settings,
    SettingsService,
    _coerced,
    normalize_remote_host_url,
)
from viska.core.state import AppController, AppState  # noqa: E402
from viska.host.pairing import build_pair_link  # noqa: E402

URL = "https://gpu.tailnet.ts.net"
HEALTH = {"status": "ok", "model": "kb-whisper-large", "device": "cuda", "ready": True}


class Host:
    """A scripted Viska host behind httpx.MockTransport."""

    def __init__(self) -> None:
        self.health: dict = dict(HEALTH)
        self.models: httpx.Response | None = None  # None = 404
        self.transcribe_status = 200
        self.proofread_response: dict = {}
        self.transcript = " hej från värden "
        self.down = False
        self.requests: list[httpx.Request] = []
        self.forms: list[dict[str, str]] = []
        # path -> how many requests fail like a keep-alive connection the host just closed
        self.stale: dict[str, int] = {}
        self.stale_error: type[httpx.TransportError] = httpx.RemoteProtocolError

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("no route", request=request)
        path = request.url.path
        if self.stale.get(path, 0) > 0:
            self.stale[path] -= 1
            raise self.stale_error("Server disconnected without sending a response.",
                                   request=request)
        if path == "/health":
            return httpx.Response(200, json=self.health)
        if request.headers.get("authorization") != "Bearer secret":
            return httpx.Response(401, json={"error": "unauthorized"})
        if path == "/v1/models":
            return self.models or httpx.Response(404)
        if path == "/v1/audio/transcriptions":
            body = request.content.decode("latin-1")
            self.forms.append(
                {
                    name: body.split(f'name="{name}"\r\n\r\n', 1)[1].split("\r\n", 1)[0]
                    for name in ("language", "response_format", "proofread")
                    if f'name="{name}"' in body
                }
            )
            if self.transcribe_status != 200:
                return httpx.Response(self.transcribe_status, json={"error": "x"})
            return httpx.Response(200, json={"text": self.transcript,
                                             **self.proofread_response})
        return httpx.Response(404)


@pytest.fixture
def host() -> Host:
    return Host()


def make_engine(host: Host, token: str = "secret", **kwargs) -> RemoteHostEngine:
    return RemoteHostEngine(URL, token, transport=httpx.MockTransport(host), **kwargs)


AUDIO = np.zeros(16_000, dtype=np.float32)


class TestServedLanguages:
    def test_explicit_languages(self) -> None:
        payload = {"models": [{"id": "s", "languages": ["sv"]},
                              {"id": "e", "languages": ["en"]}],
                   "effective": {"sv": "s", "en": "e"}}
        assert remote_mod.served_languages(payload) == ({"sv", "en"}, {"sv": "s", "en": "e"})

    def test_multilingual_auto_serves_all_languages(self) -> None:
        result = remote_mod.served_languages({
            "models": [{"id": "multi", "languages": ["multi"]}],
            "effective": {"auto": "multi"},
        })
        assert result == (set(ACTIVE_LANGUAGES) | {"auto"}, {"auto": "multi"})

    def test_single_language_auto_is_ignored(self) -> None:
        assert remote_mod.served_languages({
            "models": [{"id": "s", "languages": ["sv"]}],
            "effective": {"auto": "s"},
        }) == (set(), {})

    def test_missing_effective_is_unknown(self) -> None:
        assert remote_mod.served_languages({"models": []}) is None
        assert remote_mod.served_languages([]) is None

    def test_missing_model_row_still_serves_explicit_language(self) -> None:
        assert remote_mod.served_languages({"effective": {"en": "missing"}}) == (
            {"en"}, {"en": "missing"}
        )

    def test_fetch_models_and_legacy_404(self, host) -> None:
        engine = make_engine(host)
        host.models = httpx.Response(200, json={
            "models": [{"id": "e", "languages": ["en"]}], "effective": {"en": "e"},
        })
        assert engine.fetch_languages() == ({"en"}, {"en": "e"})
        assert host.requests[-1].url.path == "/v1/models"
        assert not engine.is_loaded
        host.models = None
        assert engine.fetch_languages() is None



class TestEngine:
    def test_happy_path_sends_language_and_returns_text(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        seen: list[str] = []
        result = engine.transcribe(AUDIO, "sv", lambda segment: seen.append(segment.text))
        assert result.text == "hej från värden"
        assert result.language == "sv"
        assert seen == ["hej från värden"]
        assert host.forms[-1]["language"] == "sv"
        assert host.forms[-1]["response_format"] == "json"
        assert "proofread" not in host.forms[-1]
        assert engine.health["model"] == "kb-whisper-large"

    def test_language_is_sent_even_when_auto(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        assert engine.transcribe(AUDIO, None).language is None
        assert host.forms[-1]["language"] == "auto"

    def test_proofread_is_opt_in(self, host) -> None:
        engine = make_engine(host, proofread=True)
        engine.load()
        engine.transcribe(AUDIO, "sv")
        assert host.forms[-1]["proofread"] == "intuitive"

    def test_transcribe_before_load_raises(self, host) -> None:
        with pytest.raises(EngineNotLoaded):
            make_engine(host).transcribe(AUDIO, "sv")

    def test_unload_closes_client(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        assert engine.is_loaded
        engine.unload()
        assert not engine.is_loaded

    def test_wrong_token_hint(self, host) -> None:
        engine = make_engine(host, token="wrong")
        engine.load()  # /health needs no token
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO, "sv")
        assert caught.value.kind == "auth"
        assert "token" in caught.value.hint.lower()
        assert isinstance(caught.value, EngineUnavailable)

    def test_unreachable_host_hint(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        engine = RemoteHostEngine(URL, "secret", transport=httpx.MockTransport(refuse))
        with pytest.raises(RemoteHostError) as caught:
            engine.load()
        assert caught.value.kind == "unreachable"
        assert "Tailscale" in caught.value.hint
        assert not engine.is_loaded

    def test_health_not_ready_is_503_hint(self, host) -> None:
        host.health["ready"] = False
        with pytest.raises(RemoteHostError) as caught:
            make_engine(host).load()
        assert caught.value.kind == "not_ready"
        assert "loading" in caught.value.hint

    def test_transcribe_503_not_ready(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        host.transcribe_status = 503
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO, "sv")
        assert caught.value.kind == "not_ready"

    def test_recording_over_ten_minutes_is_a_clear_error(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        before = len(host.requests)
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(np.zeros(601 * 16_000, dtype=np.float32), "sv")
        assert caught.value.kind == "too_long"
        assert "10 minutes" in caught.value.hint
        assert len(host.requests) == before  # nothing was uploaded


class TestConnectionTest:
    def test_with_models_endpoint(self, host) -> None:
        host.models = httpx.Response(
            200,
            json={
                "data": [
                    {"id": "kb-whisper-large", "installed": True, "loaded": True},
                    {"id": "whisper-small", "installed": True, "loaded": False},
                ]
            },
        )
        ok, message = make_engine(host).test_connection()
        assert ok
        assert "ms" in message
        assert "kb-whisper-large (cuda)" in message
        assert "Loaded: kb-whisper-large" in message
        assert "whisper-small" not in message

    def test_reports_rtt_models_per_language_and_loaded_models(self, host) -> None:
        host.models = httpx.Response(
            200,
            json={
                "models": [{"id": "kb-whisper-large-ct2", "loaded": True}],
                "loaded": ["kb-whisper-large-ct2"],
                "effective": {
                    "sv": "kb-whisper-large-ct2",
                    "en": "whisper-large-v3-turbo-ct2",
                    "auto": "kb-whisper-large-ct2",
                },
            },
        )
        ok, message = make_engine(host).test_connection()
        lines = message.split("\n")
        assert ok
        assert lines[0].startswith("Connected") and lines[0].endswith(" ms")
        assert "Models per language: sv: kb-whisper-large-ct2, en: whisper-large-v3-turbo-ct2" in (
            lines
        )
        assert "auto:" not in message
        assert "Loaded: kb-whisper-large-ct2" in lines

    def test_without_models_endpoint_still_verifies_token(self, host) -> None:
        ok, message = make_engine(host).test_connection()
        assert ok
        assert "Loaded:" not in message
        assert host.requests[-1].url.path == "/v1/audio/transcriptions"

    def test_wrong_token_fails_even_without_models_endpoint(self, host) -> None:
        ok, message = make_engine(host, token="wrong").test_connection()
        assert not ok
        assert "token" in message.lower()

    def test_wrong_token_with_models_endpoint(self, host) -> None:
        host.models = httpx.Response(200, json={"data": []})
        ok, message = make_engine(host, token="wrong").test_connection()
        assert not ok
        assert "token" in message.lower()

    def test_unreachable(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("slow", request=request)

        ok, message = RemoteHostEngine(
            URL, "secret", transport=httpx.MockTransport(refuse)
        ).test_connection()
        assert not ok
        assert "unreachable" in message


class TestUrlAndSettings:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://gpu.ts.net", "https://gpu.ts.net"),
            ("https://gpu.ts.net/", "https://gpu.ts.net"),
            ("  https://gpu.ts.net:8443/v1/x?y=1 ", "https://gpu.ts.net:8443"),
            ("wss://gpu.ts.net/v1/dictate", "https://gpu.ts.net"),
            ("gpu.ts.net", "https://gpu.ts.net"),
            ("gpu.ts.net:8765", "https://gpu.ts.net:8765"),
            ("http://100.64.0.5:8765", "http://100.64.0.5:8765"),
            ("ws://100.64.0.5:8765", "http://100.64.0.5:8765"),
            ("https://user:pw@gpu.ts.net", "https://gpu.ts.net"),
            ("ftp://gpu.ts.net", ""),
            ("https://", ""),
            ("https://host:notaport", ""),
            ("", ""),
        ],
    )
    def test_normalisation(self, raw: str, expected: str) -> None:
        assert normalize_remote_host_url(raw) == expected

    def test_defaults(self) -> None:
        defaults = Settings()
        assert defaults.schema_version == 27
        assert defaults.remote_host_url == ""
        assert defaults.remote_host_fallback_local is True
        assert defaults.remote_proofread_where == "host"

    def test_validation_of_untrusted_json(self) -> None:
        settings = _coerced(
            {
                "remote_host_url": "wss://gpu.ts.net/x",
                "remote_host_fallback_local": "yes",
                "remote_host_proofread": 1,
            }
        )
        assert settings.remote_host_url == "https://gpu.ts.net"
        assert settings.remote_host_fallback_local is True
        assert settings.remote_proofread_where == "host"
        assert _coerced({"remote_host_url": 5}).remote_host_url == ""
        assert _coerced({"remote_host_url": "ftp://x"}).remote_host_url == ""

    def test_service_normalises_persists_and_emits(self, qapp, tmp_path) -> None:
        path = tmp_path / "config.json"
        service = SettingsService(path)
        emitted: list[str] = []
        service.remoteHostUrlChanged.connect(emitted.append)
        service.remoteHostUrl = "wss://gpu.ts.net/"
        service.remoteHostUrl = "https://gpu.ts.net"  # same after normalising
        service.remoteHostFallbackLocal = False
        assert emitted == ["https://gpu.ts.net"]
        data = json.loads(path.read_text())
        assert data["remote_host_url"] == "https://gpu.ts.net"
        assert data["remote_host_fallback_local"] is False
        assert "remote_host_token" not in data
        assert data["portal_restore_token"] == ""
        assert SettingsService(path).remote_host_url_value() == "https://gpu.ts.net"


@pytest.fixture
def fake_keyring(monkeypatch):
    import keyring.errors as real_errors

    fake = FakeKeyring()
    fake.errors = real_errors
    monkeypatch.setattr(secrets_mod, "keyring", fake, raising=False)
    import viska.core.keyring_guard as guard

    monkeypatch.setattr(guard, "keyring", fake)
    return fake


class TestTokenAndController:
    def test_token_round_trip_uses_dedicated_account(self, fake_keyring) -> None:
        assert secrets_mod.get_remote_host_token(URL) is None
        assert secrets_mod.set_remote_host_token(URL, "tok")
        assert fake_keyring.store == {(secrets_mod.SERVICE, f"viska-remote-host:{URL}"): "tok"}
        assert secrets_mod.get_remote_host_token(URL) == "tok"
        assert secrets_mod.delete_remote_host_token(URL)
        assert secrets_mod.get_remote_host_token(URL) is None

    def test_controller_never_exposes_the_token(self, qapp, tmp_path, fake_keyring) -> None:
        settings = SettingsService(tmp_path / "config.json")
        controller = RemoteHostController(settings)
        changed: list[bool] = []
        controller.hasTokenChanged.connect(lambda: changed.append(True))
        assert not controller.hasToken
        assert not controller.setToken("   ")
        controller.url = URL
        assert controller.setToken(" tok ")
        assert controller.hasToken
        assert secrets_mod.get_remote_host_token(URL) == "tok"
        controller.url = "wss://gpu.ts.net"
        assert controller.url == "https://gpu.ts.net"
        assert settings.remote_host_url_value() == "https://gpu.ts.net"
        controller.clearToken()
        assert not controller.hasToken
        assert len(changed) >= 2

    def test_pasted_pairing_link_fills_in_address_and_token(
        self, qapp, tmp_path, fake_keyring
    ) -> None:
        settings = SettingsService(tmp_path / "config.json")
        controller = RemoteHostController(settings)
        changed: list[bool] = []
        controller.hasTokenChanged.connect(lambda: changed.append(True))
        link = build_pair_link("https://gpu.tailnet.ts.net:8765", "s3cret/+token")
        assert controller.applyAddress(link) is True
        assert controller.url == "https://gpu.tailnet.ts.net:8765"
        assert (secrets_mod.get_remote_host_token("https://gpu.tailnet.ts.net:8765")
                == "s3cret/+token")
        assert changed and controller.hasToken
        assert "s3cret" not in (tmp_path / "config.json").read_text()  # keyring only

    def test_short_scheme_link_and_plain_addresses(self, qapp, tmp_path, fake_keyring) -> None:
        settings = SettingsService(tmp_path / "config.json")
        controller = RemoteHostController(settings)
        link = build_pair_link("https://gpu.tailnet.ts.net", "tok").replace("viska-voice", "viska")
        assert controller.applyAddress(link) is True
        assert secrets_mod.get_remote_host_token(URL) == "tok"
        assert controller.applyAddress("wss://other.ts.net/") is False  # a plain address
        assert controller.url == "https://other.ts.net"
        assert secrets_mod.get_remote_host_token(URL) == "tok"  # untouched
        assert controller.applyAddress("viska-voice://pair?url=x") is False  # broken link
        assert controller.url == "https://other.ts.net"
        assert controller.addressError

    def test_controller_test_connection(self, qapp, tmp_path, fake_keyring, host, qtbot) -> None:
        settings = SettingsService(tmp_path / "config.json")
        controller = RemoteHostController(
            settings,
            engine_factory=lambda url, token: RemoteHostEngine(
                url, token, transport=httpx.MockTransport(host)
            ),
        )
        with qtbot.waitSignal(controller.testResult, timeout=2000) as blocker:
            controller.testConnection()
        assert blocker.args[0] is False  # no address yet
        settings.remoteHostUrl = URL
        with qtbot.waitSignal(controller.testResult, timeout=2000) as blocker:
            controller.testConnection()
        assert blocker.args[0] is False  # no token yet
        controller.setToken("secret")
        with qtbot.waitSignal(controller.testResult, timeout=5000) as blocker:
            controller.testConnection()
        assert blocker.args[0] is True
        assert "kb-whisper-large" in blocker.args[1]


    def test_language_refresh_preserves_value_on_exception(
        self, qapp, qtbot, tmp_path, fake_keyring, monkeypatch
    ) -> None:
        class FakeEngine:
            fail = False

            def fetch_languages(self):
                if self.fail:
                    raise RuntimeError("secret URL and token")
                return {"sv", "en"}, {"sv": "model-s", "en": "model-e"}

            def unload(self):
                pass

        engine = FakeEngine()
        settings = SettingsService(tmp_path / "config.json")
        settings.engine = "remote-host"
        settings.remoteHostUrl = URL
        secrets_mod.set_remote_host_token(URL, "secret")
        controller = RemoteHostController(settings, engine_factory=lambda u, t: engine,
                                          start_timers=False)
        changed: list[bool] = []
        controller.languagesChanged.connect(lambda: changed.append(True))
        controller.refreshLanguages()
        qtbot.waitUntil(lambda: controller.served_languages() == {"sv", "en"}, timeout=3000)
        assert controller.served_models() == {"sv": "model-s", "en": "model-e"}
        assert changed == [True]
        qtbot.waitUntil(lambda: controller._fetch_thread is None, timeout=3000)
        engine.fail = True
        controller.refreshLanguages()
        qtbot.waitUntil(lambda: controller._fetch_thread is None, timeout=3000)
        qapp.processEvents()
        assert controller.served_languages() == {"sv", "en"}
        assert changed == [True]



@pytest.fixture
def remote_service(qapp, tmp_path, monkeypatch, fake_keyring, host):
    import viska.core.engines.whispercpp as wcpp

    FakeEngine.instances = []
    FakeEngine.fail_with = None
    monkeypatch.setattr(wcpp, "WhisperCppEngine", FakeEngine)
    monkeypatch.setattr(dictation_mod, "select_model", lambda *a, **kw: FAKE_MODEL)
    secrets_mod.set_remote_host_token(URL, "secret")

    original_init = remote_mod.RemoteHostEngine.__init__

    def patched_init(self, url, token, proofread=False, transport=None, **kwargs):
        original_init(self, url, token, proofread, transport=httpx.MockTransport(host), **kwargs)

    monkeypatch.setattr(remote_mod.RemoteHostEngine, "__init__", patched_init)

    class Tracker:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def record(self, *args, **kwargs) -> None:
            self.calls.append(args)

    settings = SettingsService(tmp_path / "config.json")
    settings.vadEnabled = False
    settings.engine = "remote-host"
    settings.remoteHostUrl = URL
    settings.usageTrackingEnabled = True
    tracker = Tracker()
    controller = AppController()
    svc = DictationService(controller, settings, tracker=tracker)
    svc._recorder = FakeRecorder()
    svc._recorder.levelChanged.connect(svc._set_level)
    svc._recorder.errorOccurred.connect(svc._on_recorder_error)
    yield svc, controller, settings, tracker
    svc.shutdown()


def dictate(svc, qtbot) -> str:
    svc.startListening()
    with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
        svc.stopListening()
    return blocker.args[0]


class TestDictationIntegration:
    def test_remote_host_is_not_cloud_and_records_no_usage(self, remote_service, qtbot) -> None:
        svc, controller, settings, tracker = remote_service
        assert svc.isRemoteHost
        assert not svc.isCloud
        assert "gpu.tailnet.ts.net" in svc.modelName
        assert dictate(svc, qtbot) == "hej från värden"
        assert tracker.calls == []
        assert FakeEngine.instances == []  # the local model was never loaded

    def test_local_engine_is_not_remote(self, remote_service) -> None:
        svc, _, settings, _ = remote_service
        settings.engine = "local"
        assert not svc.isRemoteHost
        assert not svc.isCloud

    def test_unreachable_host_falls_back_to_local_with_notice(
        self, remote_service, host, qtbot
    ) -> None:
        svc, controller, settings, tracker = remote_service
        host.down = True
        notices: list[tuple[str, str]] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append((message, detail)))
        errors: list[str] = []
        svc.errorOccurred.connect(lambda message, hint: errors.append(message))
        assert dictate(svc, qtbot) == "Hej världen"  # the local FakeEngine transcript
        assert errors == []
        assert controller.app_state is AppState.IDLE
        assert len(notices) == 1
        assert "using the local model" in notices[0][0]
        assert "Tailscale" in notices[0][1]
        assert tracker.calls[-1][0] == "local"  # local use is recorded as local

    def test_mid_request_failure_falls_back_and_backs_off(
        self, remote_service, host, qtbot
    ) -> None:
        svc, _, _, _ = remote_service
        host.transcribe_status = 503
        notices: list[str] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append(message))
        assert dictate(svc, qtbot) == "Hej världen"
        assert len(notices) == 1
        assert svc._remote_host_backed_off()
        # Within the backoff window the host is not contacted at all.
        host.transcribe_status = 200
        requests_before = len(host.requests)
        assert dictate(svc, qtbot) == "Hej världen"
        assert len(host.requests) == requests_before
        # After the backoff the host is tried again and serves the request.
        svc._remote_host_down_until = time.monotonic() - 1
        assert dictate(svc, qtbot) == "hej från värden"

    def test_no_fallback_surfaces_the_error_and_never_loads_local(
        self, remote_service, host, qtbot
    ) -> None:
        svc, controller, settings, _ = remote_service
        settings.remoteHostFallbackLocal = False
        host.transcribe_status = 503
        svc.startListening()
        with qtbot.waitSignal(svc.errorOccurred, timeout=5000) as blocker:
            svc.stopListening()
        assert "not ready" in blocker.args[0]
        assert "loading" in blocker.args[1]
        assert FakeEngine.instances == []
        assert controller.app_state is AppState.ERROR

    def test_missing_token_falls_back(self, remote_service, qtbot) -> None:
        svc, _, _, _ = remote_service
        secrets_mod.delete_remote_host_token(URL)
        notices: list[str] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append(detail))
        assert dictate(svc, qtbot) == "Hej världen"
        assert "token" in notices[0].lower()

    def test_long_recording_uses_local_without_backoff(
        self, remote_service, qtbot, monkeypatch
    ) -> None:
        svc, _, _, _ = remote_service
        # A Whisper-like id would split 601 s into long-form chunks, each echoing the fake text.
        monkeypatch.setattr(FakeEngine, "id", "fake")
        svc._recorder.utterance = np.zeros(601 * 16_000, dtype=np.float32)
        notices: list[str] = []
        svc.noticeOccurred.connect(lambda message, detail: notices.append(message))
        assert dictate(svc, qtbot) == "Hej världen"
        assert "too long" in notices[0]
        assert not svc._remote_host_backed_off()

    def test_auth_failure_reports_token_without_backoff(self, remote_service, host, qtbot) -> None:
        svc, _, _, _ = remote_service
        host.transcribe_status = 401
        notices: list[tuple[str, str]] = []
        svc.noticeOccurred.connect(lambda message, hint: notices.append((message, hint)))
        assert dictate(svc, qtbot) == "Hej världen"
        assert notices == [
            ("The host rejected the token.",
             "Enter the current token under Remote GPU settings.")
        ]
        assert not svc._remote_host_backed_off()

    def test_url_change_resets_backoff(self, remote_service) -> None:
        svc, _, settings, _ = remote_service
        svc._remote_host_down_until = time.monotonic() + 60
        settings.remoteHostUrl = "https://other.ts.net"
        assert not svc._remote_host_backed_off()


def test_progressive_backoff_never_opens_stream(remote_service, qtbot, monkeypatch) -> None:
    svc, _, settings, _ = remote_service
    settings.progressiveTranscription = True
    svc._remote_host_down_until = time.monotonic() + 60
    monkeypatch.setattr(svc, "_start_remote_stream", lambda: pytest.fail("stream opened"))
    assert dictate(svc, qtbot) == "Hej världen"
    assert svc._remote_thread is None


def test_late_stream_is_cancelled_after_post_fallback(remote_service, qtbot,
                                                       monkeypatch) -> None:
    svc, _, settings, _ = remote_service
    settings.progressiveTranscription = True
    opening = threading.Event()
    release = threading.Event()
    cancelled = threading.Event()

    class LateStream:
        def cancel(self):
            cancelled.set()

    class LateEngine:
        def open_stream(self, *args, **kwargs):
            opening.set()
            release.wait(timeout=8)
            return LateStream()

        def unload(self):
            pass

    original_factory = svc._new_remote_host_engine
    monkeypatch.setattr(
        svc, "_new_remote_host_engine",
        lambda *args: LateEngine() if threading.current_thread() is svc._remote_thread
        else original_factory(*args),
    )
    svc.startListening()
    assert opening.wait(timeout=3)
    with qtbot.waitSignal(svc.finalText, timeout=8000):
        svc.stopListening()
    release.set()
    assert cancelled.wait(timeout=3)
    assert svc._remote_stream is None


def test_remote_stream_feeds_audio_after_last_frame(remote_service, qtbot) -> None:
    svc, _, _, _ = remote_service
    audio = np.zeros(16000, dtype=np.float32)
    received: list[int] = []

    class Stream:
        def feed(self, samples):
            received.append(len(samples))

        def finish(self, language):
            return "complete"

    job = svc._begin_job(True, "remote-host", FAKE_MODEL)
    assert job is not None
    svc._remote_stream = Stream()
    svc._remote_frames = [audio[1000:2000]]
    svc._remote_fed_samples = 1000
    svc._remote_ready.set()
    with qtbot.waitSignal(svc.finalText, timeout=3000):
        svc._transcribe_remote_stream(audio, job)
    assert received == [1000, 14000]


class _FailingStream:
    def feed(self, samples):
        pass

    def finish(self, language):
        raise RemoteHostError("the stream dropped", kind="unreachable")


def _fail_stream_mid_recording(svc, qtbot) -> str:
    audio = np.zeros(16000, dtype=np.float32)
    job = svc._begin_job(True, "remote-host", FAKE_MODEL)
    assert job is not None
    svc._remote_stream = _FailingStream()
    svc._remote_frames = []
    svc._remote_fed_samples = 0
    svc._remote_ready.set()
    with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
        svc._transcribe_remote_stream(audio, job)
    return blocker.args[0]


def test_failed_stream_tries_the_post_reserve_before_backing_off(
    remote_service, host, qtbot
) -> None:
    svc, _, _, _ = remote_service
    assert _fail_stream_mid_recording(svc, qtbot) == "hej från värden"  # POST served it
    assert host.forms  # the host was asked over HTTP
    assert FakeEngine.instances == []  # the local model was never loaded
    assert not svc._remote_host_backed_off()


def test_failed_stream_and_failed_post_fall_back_locally_with_backoff(
    remote_service, host, qtbot
) -> None:
    svc, _, _, _ = remote_service
    host.transcribe_status = 503
    assert _fail_stream_mid_recording(svc, qtbot) == "Hej världen"  # the local FakeEngine
    assert svc._remote_host_backed_off()


class _OpensThenBreaks:
    def __init__(self) -> None:
        self.cancelled = False

    def feed(self, samples):
        pass

    def poll(self):
        raise RemoteHostError("the stream dropped", kind="unreachable")

    def cancel(self):
        self.cancelled = True


class _StreamEngine:
    def __init__(self, stream=None, error=None) -> None:
        self._stream, self._error = stream, error

    def open_stream(self, *args, **kwargs):
        if self._error is not None:
            raise self._error
        return self._stream

    def unload(self):
        pass


@pytest.mark.parametrize("opened", [True, False])
def test_feeder_backs_off_only_a_host_it_could_not_reach(
    remote_service, monkeypatch, opened
) -> None:
    """A stream that broke after it opened leaves the host to the POST reserve."""
    svc, _, _, _ = remote_service
    engine = (_StreamEngine(stream=_OpensThenBreaks()) if opened else
              _StreamEngine(error=RemoteHostError("no answer", kind="unreachable")))
    monkeypatch.setattr(svc, "_new_remote_host_engine", lambda *a: engine)
    svc._controller.startListening()
    with svc._remote_lock:
        svc._remote_thread = threading.current_thread()
    svc._start_remote_stream()
    assert svc._remote_host_backed_off() is (not opened)
    svc._controller.reset()


def _calls(host: Host, path: str) -> int:
    return sum(1 for request in host.requests if request.url.path == path)


class TestStaleConnectionRetry:
    """A keep-alive connection the host just closed is retried once, never more."""

    @pytest.mark.parametrize(
        "error", [httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError]
    )
    @pytest.mark.parametrize("path", ["/health", "/v1/models", "/v1/audio/transcriptions"])
    def test_one_stale_failure_is_retried(self, host, path, error) -> None:
        host.stale_error = error
        host.models = httpx.Response(200, json={"models": [], "effective": {}})
        engine = make_engine(host)
        if path != "/health":
            engine.load()
        host.stale[path] = 1
        if path == "/health":
            engine.load()
        elif path == "/v1/models":
            engine.fetch_languages()
        else:
            assert engine.transcribe(AUDIO).segments[0].text == "hej från värden"
        assert _calls(host, path) == 2  # the failed attempt and its single retry
        assert host.stale[path] == 0
        engine.unload()

    def test_two_failures_in_a_row_are_unreachable_as_before(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        host.stale["/v1/audio/transcriptions"] = 2
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO)
        assert caught.value.kind == "unreachable"
        assert _calls(host, "/v1/audio/transcriptions") == 2  # one retry, no more
        engine.unload()

    def test_a_link_that_breaks_late_is_not_retried(self, host, monkeypatch) -> None:
        """Retrying a long request that broke midway would only double the wait."""
        engine = make_engine(host)
        engine.load()
        clock = iter([100.0, 100.0 + remote_mod.STALE_RETRY_WINDOW_S + 1])
        monkeypatch.setattr(remote_mod.time, "monotonic", lambda: next(clock))
        host.stale_error = httpx.ReadError
        host.stale["/v1/audio/transcriptions"] = 1
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO)
        assert caught.value.kind == "unreachable"
        assert _calls(host, "/v1/audio/transcriptions") == 1
        monkeypatch.undo()
        engine.unload()

    def test_timeouts_and_http_answers_are_not_retried(self, host) -> None:
        engine = make_engine(host)
        engine.load()
        host.stale_error = httpx.ReadTimeout
        host.stale["/v1/audio/transcriptions"] = 1
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO)
        assert caught.value.kind == "unreachable"
        assert _calls(host, "/v1/audio/transcriptions") == 1
        host.transcribe_status = 503
        with pytest.raises(RemoteHostError) as caught:
            engine.transcribe(AUDIO)
        assert caught.value.kind == "not_ready"
        assert _calls(host, "/v1/audio/transcriptions") == 2  # one more call, no retry
        engine.unload()

    def test_a_stale_connection_does_not_back_off_the_host(self, remote_service, host, qtbot):
        svc, _, _, _ = remote_service
        host.stale["/v1/audio/transcriptions"] = 1
        assert dictate(svc, qtbot) == "hej från värden"
        assert not svc._remote_host_backed_off()
        assert FakeEngine.instances == []

    def test_two_stale_failures_still_back_off_and_fall_back(self, remote_service, host, qtbot):
        svc, _, _, _ = remote_service
        host.stale["/v1/audio/transcriptions"] = 2
        assert dictate(svc, qtbot) == "Hej världen"
        assert svc._remote_host_backed_off()


def test_remote_extensions_require_feature_negotiation(host):
    engine = make_engine(host, proofread=True, prompt="private custom", progressive=True)
    engine.load()
    engine.transcribe(AUDIO)
    assert "prompt" not in host.forms[-1]
    assert engine.open_stream() is None
    engine.unload()
    host.health["features"] = ["client_prompt"]
    engine.load()
    engine.transcribe(AUDIO)
    assert 'name="prompt"' in host.requests[-1].content.decode("latin-1")
    assert engine.open_stream() is None
    engine.unload()


def test_remote_prompt_over_host_limit_is_not_sent(host, caplog):
    """A prompt the host would reject must not cost the dictation."""
    caplog.set_level(logging.INFO, logger="viska.remote")
    host.health["features"] = ["client_prompt"]
    long_prompt = "x" * 4_001
    engine = make_engine(host, proofread=True, prompt=long_prompt)
    engine.load()
    engine.transcribe(AUDIO)
    assert 'name="prompt"' not in host.requests[-1].content.decode("latin-1")
    assert "client_prompt_too_long chars=4001 limit=4000" in caplog.text
    assert long_prompt not in caplog.text
    engine.unload()
    host.health["max_prompt_chars"] = 16_000
    engine.load()
    engine.transcribe(AUDIO)
    assert 'name="prompt"' in host.requests[-1].content.decode("latin-1")
    engine.unload()


def test_remote_prompt_disabled_without_proofread(host):
    host.health["features"] = ["client_prompt", "progressive"]
    engine = make_engine(host, proofread=False, prompt="not sent")
    engine.load()
    engine.transcribe(AUDIO)
    assert 'name="prompt"' not in host.requests[-1].content.decode("latin-1")
    engine.unload()


@pytest.mark.parametrize("engine", ["local", "remote-host"])
@pytest.mark.parametrize("old_host", [True, False, None])
@pytest.mark.parametrize("enabled", [True, False])
def test_legacy_proofreading_migration_matrix(engine, old_host, enabled) -> None:
    raw = {"schema_version": 18, "engine": engine, "proofread_auto": enabled}
    if old_host is not None:
        raw["remote_host_proofread"] = old_host
    migrated = _coerced(raw)
    assert migrated.proofread_auto is (enabled or engine == "remote-host" and old_host is True)
    assert migrated.remote_proofread_where == (
        "local" if engine == "remote-host" and old_host is not True and enabled else "host"
    )


def test_remote_settings_migration_and_validated_where(qapp, tmp_path) -> None:
    migrated = _coerced({"schema_version": 18, "engine": "remote-host",
                         "remote_host_proofread": True, "proofread_auto": False})
    assert migrated.proofread_auto and migrated.remote_proofread_where == "host"
    assert not _coerced({"schema_version": 18, "engine": "remote-host",
                         "remote_host_proofread": False, "proofread_auto": False}).proofread_auto
    assert not _coerced({"schema_version": 18, "engine": "local",
                         "remote_host_proofread": True, "proofread_auto": False}).proofread_auto
    assert _coerced({"remote_proofread_where": "bad"}).remote_proofread_where == "host"
    settings = SettingsService(tmp_path / "config.json")
    settings.remoteProofreadWhere = "local"
    assert settings.remote_proofread_where_value() == "local"
    settings.remoteProofreadWhere = "bad"
    assert settings.remoteProofreadWhere == "local"


def test_proofread_per_post_and_host_warning(host) -> None:
    requests: list[httpx.Request] = []

    def response(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/health":
            return httpx.Response(200, json={**HEALTH, "features": ["client_prompt"]})
        return httpx.Response(200, json={"text": "raw", "proofread_applied": False,
                                         "warning": "proofread_timeout"})

    engine = RemoteHostEngine(URL, "secret", transport=httpx.MockTransport(response))
    engine.load()
    engine.transcribe(AUDIO, proofread=True, prompt="first")
    assert b'name="proofread"' in requests[-1].content
    assert b'name="prompt"' in requests[-1].content
    assert b"first" in requests[-1].content
    assert engine.last_proofread_warning == "proofread_timeout"
    engine.transcribe(AUDIO, proofread=False, prompt="second")
    assert b'name="proofread"' not in requests[-1].content
    assert b'name="prompt"' not in requests[-1].content
    assert engine.last_proofread_warning is None


def test_host_proofread_choice_is_per_recording(remote_service, host, qtbot) -> None:
    svc, _, settings, _ = remote_service
    settings.proofreadAuto = True
    settings.remoteProofreadWhere = "host"
    svc.toggleAlternate()
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000) as received:
        svc.stopListening()
    assert "proofread" not in host.forms[-1]
    assert received.args[2] is True
    assert dictate(svc, qtbot) == "hej från värden"
    assert host.forms[-1]["proofread"] == "intuitive"
    settings.remoteProofreadWhere = "local"
    with qtbot.waitSignal(svc.finalTextForDelivery, timeout=5000) as received:
        svc.startListening()
        svc.stopListening()
    assert "proofread" not in host.forms[-1]
    assert received.args[2] is False


def test_remote_address_error_and_token_tracks_url(qapp, tmp_path, fake_keyring) -> None:
    settings = SettingsService(tmp_path / "config.json")
    controller = RemoteHostController(settings, start_timers=False)
    assert not controller.setToken("token")
    controller.applyAddress("https://one.ts.net")
    assert controller.setToken("one")
    assert controller.hasToken
    controller.applyAddress("ftp://x")
    assert controller.addressError and controller.url == "https://one.ts.net"
    controller.applyAddress("https://two.ts.net")
    assert controller.addressError == "" and not controller.hasToken
    assert controller.setToken("two")
    controller.applyAddress("https://one.ts.net")
    assert controller.hasToken
    controller.clearToken()
    assert not controller.hasToken
    controller.applyAddress("https://two.ts.net")
    assert controller.hasToken


def test_remote_proofread_status_from_health(qapp, qtbot, tmp_path, fake_keyring, host) -> None:
    settings = SettingsService(tmp_path / "config.json")
    settings.engine = "remote-host"
    settings.remoteHostUrl = URL
    secrets_mod.set_remote_host_token(URL, "secret")
    controller = RemoteHostController(settings, engine_factory=lambda url, token:
                                      RemoteHostEngine(url, token,
                                          transport=httpx.MockTransport(host)),
                                      start_timers=False)
    for health, expected in [({"proofread": True}, "ok"),
                             ({"proofread": False, "proofread_reason": "no_api_key"},
                              "no_api_key"), ({"proofread": False}, "disabled")]:
        host.health.update(health)
        host.health.pop("proofread_reason", None)
        host.health.update(health)
        controller.refreshLanguages()
        qtbot.waitUntil(
            lambda expected=expected: controller.proofreadStatus == expected, timeout=3000
        )
        qtbot.waitUntil(lambda: controller._fetch_thread is None, timeout=3000)
    host.down = True
    controller.refreshLanguages()
    qtbot.waitUntil(lambda: controller.proofreadStatus == "", timeout=3000)


def test_stream_proofread_and_warning_per_call(host, monkeypatch) -> None:
    import sys
    from types import SimpleNamespace

    class Socket:
        def __init__(self):
            self.sent: list[str] = []

        def send(self, value, **kwargs):
            self.sent.append(value)

        def settimeout(self, timeout):
            pass

        def recv(self):
            return json.dumps({"type": "result", "text": "raw", "proofread_applied": False,
                               "warning": "proofread_failed"})

        def close(self):
            pass

    sockets: list[Socket] = []

    def connect(*args, **kwargs):
        socket = Socket()
        sockets.append(socket)
        return socket

    monkeypatch.setitem(sys.modules, "websocket", SimpleNamespace(create_connection=connect))
    host.health["features"] = ["progressive", "client_prompt"]
    engine = make_engine(host, progressive=True)
    engine.load()
    stream = engine.open_stream(language="sv", proofread=True, prompt="private")
    start = json.loads(sockets[-1].sent[0])
    assert start["proofread"] == "intuitive" and start["prompt"] == "private"
    assert stream.finish("sv") == "raw"
    assert engine.last_proofread_warning == "proofread_failed"
    stream = engine.open_stream(proofread=False, prompt="private")
    start = json.loads(sockets[-1].sent[0])
    assert start["proofread"] == "off" and "prompt" not in start
    assert engine.last_proofread_warning is None
    stream.socket.close()


def test_stream_connects_with_short_timeout_then_allows_long_result(host, monkeypatch) -> None:
    class Socket:
        def __init__(self) -> None:
            self.timeouts: list[float] = []

        def send(self, value, **kwargs):
            pass

        def settimeout(self, timeout):
            self.timeouts.append(timeout)

        def close(self):
            pass

    connects: list[float] = []
    socket = Socket()

    def connect(address, token, pin, timeout):
        connects.append(timeout)
        return socket

    monkeypatch.setattr(remote_mod, "host_ws_connect", connect)
    host.health["features"] = ["progressive"]
    engine = make_engine(host, progressive=True)
    engine.load()
    assert engine.open_stream() is not None
    assert connects == [remote_mod.STREAM_CONNECT_TIMEOUT_S] == [5.0]
    assert socket.timeouts == [remote_mod.RESULT_TIMEOUT_S] == [750.0]


def test_remote_engine_key_is_stable_across_proofreading(remote_service) -> None:
    svc, _, settings, _ = remote_service
    lease = svc._acquire_remote_host_engine(lambda: False)
    try:
        key = svc._gui_key
        settings.remoteProofreadWhere = "local"
        settings.proofreadAuto = True
        assert svc._gui_key == key == (REMOTE_HOST_ENGINE_ID, URL, "remote")
    finally:
        lease.release()


def test_host_proofread_failure_uses_existing_notice_channel(remote_service, host, qtbot) -> None:
    svc, _, settings, _ = remote_service
    settings.proofreadAuto = True
    host.proofread_response = {"proofread_applied": False, "warning": "proofread_failed"}
    notices: list[str] = []
    svc.noticeOccurred.connect(lambda message, detail: notices.append(message))
    assert dictate(svc, qtbot) == "hej från värden"
    assert notices == [
        "The host could not proofread (proofreading failed on the host). "
        "The text was inserted without proofreading."
    ]



def test_health_is_public_without_token(qapp, qtbot, tmp_path, fake_keyring, host) -> None:
    settings = SettingsService(tmp_path / "config.json")
    settings.engine = "remote-host"
    settings.remoteHostUrl = URL
    host.health["proofread"] = True
    controller = RemoteHostController(settings, engine_factory=lambda url, token:
                                      RemoteHostEngine(url, token,
                                          transport=httpx.MockTransport(host)),
                                      start_timers=False)
    controller.refreshLanguages()
    qtbot.waitUntil(lambda: controller.proofreadStatus == "ok", timeout=3000)
    assert controller.served_languages() is None


HOST_TEXT = "Hej Anna,\n\nVi ses (rum 3) [A].\n\nHälsningar Erik"


class _ResultSocket:
    """The websocket end of a host that answers `end` with one finished result."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.sent: list = []

    def settimeout(self, timeout) -> None:
        pass

    def send(self, data, opcode=None) -> None:
        self.sent.append(data)

    def recv(self) -> str:
        return json.dumps({"type": "result", "text": self.text})

    def close(self) -> None:
        pass


def test_finished_host_text_is_delivered_byte_for_byte_over_http_and_websocket(
    remote_service, host, qtbot
) -> None:
    svc, _, _, _ = remote_service
    host.transcript = HOST_TEXT
    over_http = dictate(svc, qtbot)

    audio = np.zeros(16000, dtype=np.float32)
    job = svc._begin_job(True, "remote-host", FAKE_MODEL)
    assert job is not None
    svc._remote_stream = remote_mod.RemoteStream(_ResultSocket(HOST_TEXT), None)
    svc._remote_frames = []
    svc._remote_fed_samples = 0
    svc._remote_ready.set()
    with qtbot.waitSignal(svc.finalText, timeout=5000) as blocker:
        svc._transcribe_remote_stream(audio, job)
    over_websocket = blocker.args[0]

    assert over_http == HOST_TEXT
    assert over_websocket == HOST_TEXT


class TestFinalText:
    def test_host_result_keeps_brackets_and_line_breaks(self, host) -> None:
        host.transcript = HOST_TEXT
        engine = make_engine(host)
        engine.load()
        result = engine.transcribe(AUDIO, "sv")
        assert result.final_text == HOST_TEXT
        assert result.text == HOST_TEXT

    def test_raw_asr_text_is_still_cleaned(self) -> None:
        from viska.core.engines.base import Segment, TranscribeResult

        raw = TranscribeResult(segments=[Segment("Hej [MUSIC]\n\n(applause) du", 0, 1)])
        assert raw.final_text is None
        assert raw.text == "Hej du"
