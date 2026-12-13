"""Settings: schema'd dataclass persisted as JSON in the XDG config dir.

The JSON file holds non-secret configuration only (API keys go to the
system keyring, see docs/ARCHITECTURE.md D6). A corrupt file is moved
aside and replaced with defaults — settings trouble must never prevent
the app from starting.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

import platformdirs
from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.appmodes import APP_MODE_STYLES
from viska.core.hotkeys.shortcut_capture import same_combo
from viska.core.proofread.base import LEGACY_LEVELS, LEVELS
from viska.core.translate import normalize_translation_language
from viska.host.tls import parse_pin

THEMES = ("system", "light", "dark")

# "system" or an ISO 639-1 code with a bundled translation (en is the source).
UI_LANGUAGES = ("system", "en", "sv", "de", "es", "fr", "pt_BR")

OUTPUT_MODES = ("type", "clipboard", "both", "in_app")

DISPLAY_CURRENCIES = ("USD", "SEK", "EUR")

TRANSCRIPTION_MODES = ("streaming", "batch")

RECORDING_SAVE_MODES = ("ask", "folder")
RECORDING_FORMATS = ("ogg", "wav")
ACTIVE_LANGUAGES = (
    "sv", "en", "fr", "de", "es", "it", "ru", "zh", "ja",
    "pt", "nl", "pl", "el", "ar", "ko", "vi", "auto",
)
AUTO_PROOFREAD_MODES = ("off", "local", "cloud")
PROOFREAD_TARGETS = ("local", "cloud")
REMOTE_PROOFREAD_WHERE = ("host", "local")
HOST_PUBLIC_PORTS = (443, 8443, 10000)
HOST_PROOFREAD_PROVIDERS = ("auto", "ollama_cloud", "local")
WINDOW_DIMENSION_MIN = 320
WINDOW_DIMENSION_MAX = 7680


@dataclass
class Settings:
    """Everything Viska persists between runs. One field per setting."""

    schema_version: int = 27
    language: str = "system"  # UI language: one of UI_LANGUAGES
    theme: str = "system"  # one of THEMES
    audio_device: str = "default"  # input device name, "default" = system default
    vad_enabled: bool = True  # Silero when available, amplitude fallback otherwise
    # Drop whole leading/trailing segments that match known subtitle lines
    # ("Tack för att du tittade", "Textning: …") which Whisper invents from noise.
    filter_subtitle_phrases: bool = True
    silence_autostop_seconds: float = 0.0  # 0 = stop only when the user stops recording
    # Transcribe pause-cut pieces while recording (measured 2026-11-14 on FLEURS sv:
    # lower WER than one pass and about a second's wait after stop instead of ~6 s).
    progressive_transcription: bool = True
    transcription_mode: str = "streaming"  # streaming preview after stop | batch result only
    model_id: str = ""  # selected catalog model; "" = best installed/recommended
    models_dir: str = ""  # storage override; "" = XDG data dir
    language_hint: str = "auto"  # transcription language, "auto" = detect
    stt_threads: int = 0  # whisper.cpp threads; 0 = cpu_count - 1
    stt_device: str = "auto"  # auto | cpu | metal | vulkan | cuda
    engine_idle_unload_minutes: int = 20  # unload idle loaded models; 0 = never
    auto_copy: bool = True  # copy the transcript to the clipboard automatically
    auto_paste: bool = False  # macOS only; paste into a captured external target
    sound_cues: bool = True  # start/stop/error beeps
    notifications_enabled: bool = True  # transcript-ready notification via the tray
    onboarding_done: bool = False  # first-run wizard completed
    welcome_seen: bool = False  # first-run welcome dialog acknowledged
    portal_restore_token: str = ""  # RemoteDesktop portal grant (not a secret)
    hotkeys_enabled: bool = True  # global hotkeys (portal/X11/evdev ladder)
    hotkey_toggle: str = "ctrl+alt+d"
    hotkey_toggle_alt: str = "ctrl+alt+shift+d"  # record with the opposite proofread choice
    hotkey_translate: str = ""  # empty means no translate shortcut
    hotkey_command: str = ""  # empty means no rewrite shortcut
    translate_to: str = "en"
    hotkey_ptt: str = "ctrl+shift+space"
    hotkey_language: str = "ctrl+alt+shift+l"
    evdev_enabled: bool = False  # opt-in only, behind the explicit consent screen
    evdev_modifier: str = "ctrl"  # double-tap / hold-PTT modifier
    # macOS uses a clean double-tap of left Command (the PC Windows/Meta key
    # maps here) by default. Existing explicit opt-outs remain respected.
    macos_double_tap_enabled: bool = True
    macos_fallback_hotkey: str = "cmd+shift+d"
    macos_alt_hotkey: str = "cmd+alt+shift+d"
    macos_language_hotkey: str = "ctrl+alt+shift+l"
    # Opt-in: a low-level keyboard hook, behind its own consent screen —
    # the same keylogging-equivalent capability as Linux evdev (CLAUDE.md).
    windows_double_tap_enabled: bool = False
    output_mode: str = "type"  # one of OUTPUT_MODES
    engine: str = "local"  # "local", "remote-host" or a cloud provider id (explicit opt-in)
    usage_tracking_enabled: bool = False  # opt-in, local SQLite only
    display_currency: str = "USD"  # USD | SEK | EUR (display only)
    proofread_cloud_provider: str = "ollama-cloud"  # the cloud quick-button target
    proofread_model: str = ""  # cloud model; "" = the provider's default
    # OpenRouter provider slug or endpoint tag ("river", "nebius/fp4"); "" = any
    # provider with zero data retention.
    proofread_openrouter_provider: str = ""
    proofread_local_model: str = ""  # Ollama tag; "" = best installed model
    replacements: list[dict[str, str]] = field(default_factory=list)
    app_modes: list[dict[str, str]] = field(default_factory=list)
    vocabulary: list[str] = field(default_factory=list)
    spoken_punctuation: bool = False
    voice_submit: bool = False
    post_command: str = ""
    pause_media: bool = False
    proofread_auto: bool = False  # proofread automatically after recording
    proofread_target: str = "local"  # one of PROOFREAD_TARGETS
    proofread_level: str = "grammar"  # one of LEVELS; shared by manual and automatic
    proofread_custom_prompt: str = ""  # "" = the bundled prompt for the level
    history_enabled: bool = False  # opt-in (privacy rule: nothing persists otherwise)
    history_retention_days: int = 30
    recent_segments_enabled: bool = True  # session-only working clipboard
    recent_segments_limit: int = 5  # kept in memory, newest first
    language_models: dict[str, str] = field(default_factory=dict)  # lang code → model id
    active_language: str = "sv"  # the dictation language the toggle switches (S5-8)
    language_favorites: list[str] = field(default_factory=lambda: ["sv", "en"])
    recording_save_mode: str = "ask"  # ask | folder
    recording_format: str = "ogg"  # ogg | wav
    recording_save_dir: str = ""  # "" = XDG Downloads/Home fallback
    # Host mode (docs/ARCHITECTURE.md D14): serve the local Whisper engines to
    # other devices on the tailnet. Off by default; binds 127.0.0.1 only.
    host_enabled: bool = False
    host_port: int = 8765
    host_public_port: int = 8443  # tailscale serve HTTPS port: 443 | 8443 | 10000
    host_allow_client_prompt: bool = True
    host_progressive: bool = True
    host_allow_proofread: bool = True  # honour proofread requests from clients
    host_models: dict[str, str] = field(default_factory=dict)  # lang → model id; {} = suggest
    host_proofread_provider: str = "auto"  # auto | ollama_cloud | local (host proofreading)
    use_local_host_service: bool = True  # route own dictation to a local background host
    # Local-network listener (docs/HOST_PROTOCOL.md, 0.9.0): HTTPS with a self-signed
    # certificate, off by default. "" address = the address of the default route.
    host_lan_enabled: bool = False
    host_lan_port: int = 8766
    host_lan_address: str = ""
    # -- remote GPU client mode (host mode B4) -----------------------------
    remote_host_url: str = ""  # https://host[:port]; the token lives in the keyring
    remote_host_pin: str = ""  # cert-sha256:... of a host on the local network; "" = none
    remote_host_fallback_local: bool = True  # use the local model when the host fails
    remote_proofread_where: str = "host"  # one of REMOTE_PROOFREAD_WHERE
    models_window_width: int = 900
    models_window_height: int = 700
    settings_window_width: int = 820
    settings_window_height: int = 680


def normalize_remote_host_url(value: str) -> str:
    """Reduce a host address to ``scheme://host[:port]``; "" when unusable.

    wss:// (and a missing scheme) become https://, ws:// becomes http://.
    Paths, queries and credentials are dropped.
    """
    text = value.strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        return ""
    scheme = {"https": "https", "wss": "https", "http": "http", "ws": "http"}.get(parts.scheme)
    if scheme is None or not host:
        return ""
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    return f"{scheme}://{host}" + (f":{port}" if port else "")


def normalize_lan_address(value: str) -> str:
    """A usable override of the local-network address: a private IPv4 literal, else ""."""
    from viska.host.lan import is_advertisable

    text = value.strip()
    return text if is_advertisable(text) and str(ipaddress.IPv4Address(text)) == text else ""


def _accepted(default: object, value: object) -> object | None:
    """Exact-type check (bool is not int here); ints promote to float fields."""
    if isinstance(default, bool):
        return value if type(value) is bool else None
    if isinstance(default, int):
        return value if type(value) is int else None
    if isinstance(default, float):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None
    if isinstance(default, dict):
        if isinstance(value, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in value.items()
        ):
            return dict(value)
        return None
    if isinstance(default, list):
        return list(value) if isinstance(value, list) and all(
            isinstance(item, str) for item in value
        ) else None
    return value if type(value) is type(default) else None


OPENROUTER_PROVIDER_MAX_LENGTH = 80
_OPENROUTER_PROVIDER = re.compile(r"[a-z0-9._/-]+")


def clean_openrouter_provider(value: object) -> str:
    """A valid OpenRouter provider slug or endpoint tag, or "" (any provider)."""
    if not isinstance(value, str):
        return ""
    cleaned = value.strip().lower()
    if len(cleaned) > OPENROUTER_PROVIDER_MAX_LENGTH or not _OPENROUTER_PROVIDER.fullmatch(cleaned):
        return ""
    return cleaned


def _valid_replacement(source: object, target: object) -> dict[str, str] | None:
    if not isinstance(source, str) or not isinstance(target, str):
        return None
    source = source.strip()
    if not 1 <= len(source) <= 200 or len(target) > 200:
        return None
    return {"from": source, "to": target}


def _valid_app_mode(item: object) -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    app = item.get("app")
    if not isinstance(app, str) or not 1 <= len(app := app.strip()) <= 200:
        return None
    style = item.get("style")
    prompt = item.get("prompt")
    return {"app": app, "style": style if style in APP_MODE_STYLES else "chat",
            "prompt": prompt[:4000] if isinstance(prompt, str) else ""}


def _clean_vocabulary(values: object) -> list[str]:
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(
        term for value in values if isinstance(value, str)
        if 1 <= len(term := value.strip()) <= 60
    ))[:200]


def _coerced(raw: dict[str, object]) -> Settings:
    """Build Settings from untrusted JSON: bad types/values fall back per field."""
    defaults = Settings()
    settings = Settings()
    raw_schema = raw.get("schema_version", 1)
    has_active_language = "active_language" in raw
    legacy_auto_proofread = raw.get("proofread_auto_level")
    raw_proofread_auto = raw.get("proofread_auto")
    for spec in fields(Settings):
        value = _accepted(getattr(defaults, spec.name), raw.get(spec.name))
        if value is not None:
            setattr(settings, spec.name, value)
    entries = raw.get("replacements")
    if isinstance(entries, list):
        settings.replacements = [entry for item in entries if isinstance(item, dict)
                                 if (entry := _valid_replacement(
                                     item.get("from"), item.get("to"))) is not None][:200]
    modes = raw.get("app_modes")
    if isinstance(modes, list):
        settings.app_modes = [app_mode for item in modes
                              if (app_mode := _valid_app_mode(item)) is not None][:50]
    settings.vocabulary = _clean_vocabulary(raw.get("vocabulary"))
    settings.post_command = settings.post_command[:500]
    settings.hotkey_translate = settings.hotkey_translate.strip()
    settings.hotkey_command = settings.hotkey_command.strip()
    settings.translate_to = normalize_translation_language(settings.translate_to)
    if settings.theme not in THEMES:
        settings.theme = defaults.theme
    if settings.language not in UI_LANGUAGES:
        settings.language = defaults.language
    if settings.output_mode not in OUTPUT_MODES:
        settings.output_mode = defaults.output_mode
    if settings.display_currency not in DISPLAY_CURRENCIES:
        settings.display_currency = defaults.display_currency
    if settings.transcription_mode not in TRANSCRIPTION_MODES:
        settings.transcription_mode = defaults.transcription_mode
    if settings.recording_save_mode not in RECORDING_SAVE_MODES:
        settings.recording_save_mode = defaults.recording_save_mode
    if settings.recording_format not in RECORDING_FORMATS:
        settings.recording_format = defaults.recording_format
    if settings.stt_device not in ("auto", "cpu", "metal", "vulkan", "cuda"):
        settings.stt_device = defaults.stt_device
    if not 1 <= settings.host_port <= 65535:
        settings.host_port = defaults.host_port
    if settings.host_public_port not in HOST_PUBLIC_PORTS:
        settings.host_public_port = defaults.host_public_port
    if settings.host_proofread_provider not in HOST_PROOFREAD_PROVIDERS:
        settings.host_proofread_provider = defaults.host_proofread_provider
    settings.proofread_openrouter_provider = clean_openrouter_provider(
        settings.proofread_openrouter_provider
    )
    settings.remote_host_url = normalize_remote_host_url(settings.remote_host_url)
    if not 1 <= settings.host_lan_port <= 65535:
        settings.host_lan_port = defaults.host_lan_port
    settings.host_lan_address = normalize_lan_address(settings.host_lan_address)
    if (parse_pin(settings.remote_host_pin) is None
            or not settings.remote_host_url.startswith("https://")):
        settings.remote_host_pin = defaults.remote_host_pin  # a pin needs an https address
    if settings.remote_proofread_where not in REMOTE_PROOFREAD_WHERE:
        settings.remote_proofread_where = defaults.remote_proofread_where
    if not 0 <= settings.engine_idle_unload_minutes <= 1440:
        settings.engine_idle_unload_minutes = defaults.engine_idle_unload_minutes
    # -- proofreading level: the new field wins; else map the legacy name ---
    # (settings.proofread_level's default happens to be a valid LEVELS member,
    # so the presence check must be against raw, not the coerced value.)
    raw_level = raw.get("proofread_level")
    if not (isinstance(raw_level, str) and raw_level in LEVELS):
        if isinstance(legacy_auto_proofread, str) and legacy_auto_proofread in LEGACY_LEVELS:
            settings.proofread_level = LEGACY_LEVELS[legacy_auto_proofread]
        else:
            settings.proofread_level = defaults.proofread_level
    # -- proofreading switch/target: the new keys win; else derive from the
    # legacy off/local/cloud mode exactly as before. --------------------
    if isinstance(raw_proofread_auto, bool):
        settings.proofread_auto = raw_proofread_auto
        if settings.proofread_target not in PROOFREAD_TARGETS:
            settings.proofread_target = defaults.proofread_target
    else:
        raw_mode = raw.get("auto_proofread_mode")
        legacy_enabled = raw.get("auto_proofread_enabled")
        mode: str
        if isinstance(raw_mode, str) and raw_mode in AUTO_PROOFREAD_MODES:
            mode = raw_mode
        elif type(legacy_enabled) is bool:
            mode = "local" if legacy_enabled else "off"
        elif legacy_auto_proofread in ("light", "standard", "rewrite"):
            mode = "local"
        else:
            mode = "off"
        settings.proofread_auto = mode != "off"
        settings.proofread_target = "cloud" if mode == "cloud" else "local"
    # Preserve proofreading for users who previously enabled it on the remote host.
    if (isinstance(raw_schema, int) and raw_schema < 19
            and raw.get("remote_host_proofread") is True
            and raw.get("engine") == "remote-host" and not settings.proofread_auto):
        settings.proofread_auto = True
    if (isinstance(raw_schema, int) and raw_schema < 19
            and raw.get("engine") == "remote-host"
            and raw.get("remote_host_proofread") is not True
            and settings.proofread_auto):
        settings.remote_proofread_where = "local"
    if settings.active_language == "ml":
        settings.active_language = "auto"
    if settings.active_language not in ACTIVE_LANGUAGES:
        settings.active_language = defaults.active_language
    if isinstance(raw_schema, int) and raw_schema < 11:
        legacy_hint = settings.language_hint
        if legacy_hint in ACTIVE_LANGUAGES and legacy_hint != "auto":
            settings.active_language = legacy_hint
            settings.language_hint = "auto"
    if "auto" not in settings.language_models and "ml" in settings.language_models:
        settings.language_models["auto"] = settings.language_models["ml"]
    favorites = ["auto" if code == "ml" else code for code in settings.language_favorites]
    if "language_favorites" not in raw:
        favorites = [code for code in ("sv", "en", "auto") if code in settings.language_models]
        if not favorites:
            favorites = defaults.language_favorites.copy()
        if settings.active_language not in favorites:
            favorites.insert(0, settings.active_language)
    settings.language_favorites = list(dict.fromkeys(
        code for code in favorites if code in ACTIVE_LANGUAGES
    )) or [settings.active_language]
    for name in (
        "models_window_width",
        "models_window_height",
        "settings_window_width",
        "settings_window_height",
    ):
        value = getattr(settings, name)
        default = getattr(defaults, name)
        setattr(
            settings,
            name,
            value if WINDOW_DIMENSION_MIN <= value <= WINDOW_DIMENSION_MAX else default,
        )
    settings.recent_segments_limit = max(1, min(50, settings.recent_segments_limit))
    if (
        not has_active_language
        and settings.language in ("sv", "en")
        and settings.active_language == defaults.active_language
    ):
        settings.active_language = settings.language
    if (
        isinstance(raw_schema, int)
        and raw_schema < 2
        and raw.get("silence_autostop_seconds") in (None, 2, 2.0)
    ):
        settings.silence_autostop_seconds = defaults.silence_autostop_seconds
    if (
        isinstance(raw_schema, int)
        and raw_schema < 16
        and settings.proofread_cloud_provider == "ollama-cloud"
        and settings.proofread_model == "deepseek-v4.1-flash"
    ):
        # The untagged name is the September build; 0.7.2 recommends the 1017 build.
        settings.proofread_model = "deepseek-v4.1-flash:1017"
    if isinstance(raw_schema, int) and raw_schema < 25:
        # Transcribe-while-speaking was opt-in before 0.8.1; it is now the default
        # for everyone, also when this machine serves other devices as a host.
        settings.progressive_transcription = True
        settings.host_progressive = True
    if (
        isinstance(raw_schema, int)
        and raw_schema < 27
        and settings.proofread_cloud_provider == "ollama-cloud"
        and settings.proofread_model in ("deepseek-v4.1-flash:1017", "deepseek-v4.1-flash", "")
    ):
        # Kimi K3 replaced DeepSeek V4.1 Flash as the recommended Ollama Cloud model;
        # a model the user picked themselves is left alone.
        settings.proofread_model = "kimi-k3"
    # 26 (0.9.0) added host_lan_* and remote_host_pin; older files take their defaults.
    # New fields use dataclass defaults for older files.
    settings.schema_version = defaults.schema_version
    return settings


def default_config_path() -> Path:
    # ~/.config/viska/config.json on Linux (XDG), the platform dir elsewhere.
    return Path(platformdirs.user_config_dir("viska")) / "config.json"


class SettingsService(QObject):
    """Loads, validates and persists Settings; emits per-field change signals."""

    languageChanged = Signal(str)
    themeChanged = Signal(str)
    audioDeviceChanged = Signal(str)
    modelIdChanged = Signal(str)
    languageHintChanged = Signal(str)
    autoCopyChanged = Signal(bool)
    autoPasteChanged = Signal(bool)
    soundCuesChanged = Signal(bool)
    notificationsEnabledChanged = Signal(bool)
    onboardingDoneChanged = Signal(bool)
    welcomeSeenChanged = Signal(bool)
    vadEnabledChanged = Signal(bool)
    filterSubtitlePhrasesChanged = Signal(bool)
    silenceAutostopChanged = Signal(float)
    transcriptionModeChanged = Signal(str)
    progressiveTranscriptionChanged = Signal(bool)
    evdevEnabledChanged = Signal(bool)
    outputModeChanged = Signal(str)
    engineChanged = Signal(str)
    remoteHostUrlChanged = Signal(str)
    remoteHostFallbackLocalChanged = Signal(bool)
    remoteProofreadWhereChanged = Signal(str)
    usageTrackingChanged = Signal(bool)
    displayCurrencyChanged = Signal(str)
    proofreadProviderChanged = Signal(str)
    proofreadModelChanged = Signal(str)
    proofreadOpenRouterProviderChanged = Signal(str)
    proofreadLocalModelChanged = Signal(str)
    proofreadAutoLevelChanged = Signal(str)
    autoProofreadModeChanged = Signal(str)
    autoProofreadEnabledChanged = Signal(bool)
    proofreadAutoChanged = Signal(bool)
    proofreadTargetChanged = Signal(str)
    proofreadLevelChanged = Signal(str)
    proofreadCustomPromptChanged = Signal(str)
    recordingSaveModeChanged = Signal(str)
    recordingFormatChanged = Signal(str)
    recordingSaveDirChanged = Signal(str)
    historyEnabledChanged = Signal(bool)
    historyRetentionChanged = Signal(int)
    recentSegmentsEnabledChanged = Signal(bool)
    recentSegmentsLimitChanged = Signal(int)
    activeLanguageChanged = Signal(str)
    languageModelsChanged = Signal()
    languageFavoritesChanged = Signal()
    hotkeyLanguageChanged = Signal(str)
    macosLanguageHotkeyChanged = Signal(str)
    sttDeviceChanged = Signal(str)
    engineIdleUnloadMinutesChanged = Signal(int)
    hotkeysEnabledChanged = Signal(bool)
    hostEnabledChanged = Signal(bool)
    hostPortChanged = Signal(int)
    hostLanEnabledChanged = Signal(bool)
    hostLanPortChanged = Signal(int)
    hostLanAddressChanged = Signal(str)
    remoteHostPinChanged = Signal(str)
    hostPublicPortChanged = Signal(int)
    hostAllowProofreadChanged = Signal(bool)
    hostAllowClientPromptChanged = Signal(bool)
    hostProgressiveChanged = Signal(bool)
    hostModelsChanged = Signal()
    hostProofreadProviderChanged = Signal(str)
    useLocalHostServiceChanged = Signal(bool)
    hotkeyToggleChanged = Signal(str)
    hotkeyToggleAltChanged = Signal(str)
    hotkeyTranslateChanged = Signal(str)
    hotkeyCommandChanged = Signal(str)
    translateToChanged = Signal(str)
    hotkeyPttChanged = Signal(str)
    evdevModifierChanged = Signal(str)
    macosDoubleTapEnabledChanged = Signal(bool)
    macosFallbackHotkeyChanged = Signal(str)
    macosAltHotkeyChanged = Signal(str)
    windowsDoubleTapEnabledChanged = Signal(bool)
    modelsWindowWidthChanged = Signal(int)
    modelsWindowHeightChanged = Signal(int)
    settingsWindowWidthChanged = Signal(int)
    settingsWindowHeightChanged = Signal(int)
    replacementsChanged = Signal()
    appModesChanged = Signal()
    vocabularyChanged = Signal()
    spokenPunctuationChanged = Signal(bool)
    voiceSubmitChanged = Signal(bool)
    postCommandChanged = Signal(str)
    pauseMediaChanged = Signal(bool)

    def __init__(self, path: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = path or default_config_path()
        self._settings = self._load()

    @property
    def path(self) -> Path:
        return self._path

    # Typed accessors for fields without Qt properties (Python-side consumers).
    def portal_restore_token_value(self) -> str:
        return self._settings.portal_restore_token

    def set_portal_restore_token(self, token: str) -> None:
        if token != self._settings.portal_restore_token:
            self._settings.portal_restore_token = token
            self.save()

    def models_dir_value(self) -> str:
        return self._settings.models_dir

    def stt_threads_value(self) -> int:
        return self._settings.stt_threads

    def stt_device_value(self) -> str:
        return self._settings.stt_device

    def engine_idle_unload_minutes_value(self) -> int:
        return self._settings.engine_idle_unload_minutes

    def vad_enabled_value(self) -> bool:
        return self._settings.vad_enabled

    def filter_subtitle_phrases_value(self) -> bool:
        return self._settings.filter_subtitle_phrases

    def host_enabled_value(self) -> bool:
        return self._settings.host_enabled

    def host_port_value(self) -> int:
        return self._settings.host_port

    def host_lan_enabled_value(self) -> bool:
        return self._settings.host_lan_enabled

    def host_lan_port_value(self) -> int:
        return self._settings.host_lan_port

    def host_lan_address_value(self) -> str:
        return self._settings.host_lan_address

    def remote_host_pin_value(self) -> str:
        return self._settings.remote_host_pin

    def host_public_port_value(self) -> int:
        return self._settings.host_public_port

    def host_allow_client_prompt_value(self) -> bool:
        return self._settings.host_allow_client_prompt

    def host_progressive_value(self) -> bool:
        return self._settings.host_progressive

    def progressive_transcription_value(self) -> bool:
        return self._settings.progressive_transcription

    def host_allow_proofread_value(self) -> bool:
        return self._settings.host_allow_proofread

    def host_proofread_provider_value(self) -> str:
        return self._settings.host_proofread_provider

    def use_local_host_service_value(self) -> bool:
        return self._settings.use_local_host_service

    def host_models_value(self) -> dict[str, str]:
        return dict(self._settings.host_models)

    def set_host_model(self, code: str, model_id: str) -> None:
        """model_id "" clears the slot (that language falls back to the suggestion)."""
        current = self._settings.host_models
        if model_id:
            if current.get(code) == model_id:
                return
            current[code] = model_id
        elif code in current:
            del current[code]
        else:
            return
        self.save()
        self.hostModelsChanged.emit()

    def transcription_mode_value(self) -> str:
        return self._settings.transcription_mode

    def hotkeys_enabled_value(self) -> bool:
        return self._settings.hotkeys_enabled

    def hotkey_toggle_value(self) -> str:
        return self._settings.hotkey_toggle

    def hotkey_toggle_alt_value(self) -> str:
        return self._settings.hotkey_toggle_alt

    def hotkey_translate_value(self) -> str:
        return self._settings.hotkey_translate

    def hotkey_command_value(self) -> str:
        return self._settings.hotkey_command

    def translate_to_value(self) -> str:
        return self._settings.translate_to

    def hotkey_ptt_value(self) -> str:
        return self._settings.hotkey_ptt

    def hotkey_language_value(self) -> str:
        return self._settings.hotkey_language

    def evdev_enabled_value(self) -> bool:
        return self._settings.evdev_enabled

    def evdev_modifier_value(self) -> str:
        return self._settings.evdev_modifier

    def macos_double_tap_enabled_value(self) -> bool:
        return self._settings.macos_double_tap_enabled

    def macos_fallback_hotkey_value(self) -> str:
        return self._settings.macos_fallback_hotkey

    def macos_alt_hotkey_value(self) -> str:
        return self._settings.macos_alt_hotkey

    def macos_language_hotkey_value(self) -> str:
        return self._settings.macos_language_hotkey

    def windows_double_tap_enabled_value(self) -> bool:
        return self._settings.windows_double_tap_enabled

    def usage_tracking_enabled_value(self) -> bool:
        return self._settings.usage_tracking_enabled

    def engine_value(self) -> str:
        return self._settings.engine

    def remote_host_url_value(self) -> str:
        return self._settings.remote_host_url

    def remote_host_fallback_local_value(self) -> bool:
        return self._settings.remote_host_fallback_local

    def remote_proofread_where_value(self) -> str:
        return self._settings.remote_proofread_where

    def proofread_model_value(self) -> str:
        return self._settings.proofread_model

    def proofread_openrouter_provider_value(self) -> str:
        return self._settings.proofread_openrouter_provider

    def replacements_value(self) -> list[dict[str, str]]:
        return [dict(entry) for entry in self._settings.replacements]

    def app_modes_value(self) -> list[dict[str, str]]:
        return [dict(entry) for entry in self._settings.app_modes]

    def vocabulary_value(self) -> list[str]:
        return self._settings.vocabulary.copy()

    def spoken_punctuation_value(self) -> bool:
        return self._settings.spoken_punctuation

    def voice_submit_value(self) -> bool:
        return self._settings.voice_submit

    def post_command_value(self) -> str:
        return self._settings.post_command

    def pause_media_value(self) -> bool:
        return self._settings.pause_media

    @Slot(str, str, result=bool)
    def addReplacement(self, source: str, target: str) -> bool:
        entry = _valid_replacement(source, target)
        if entry is None or len(self._settings.replacements) >= 200:
            return False
        self._settings.replacements.append(entry)
        self.save()
        self.replacementsChanged.emit()
        return True

    @Slot(int, str, str, result=bool)
    def setReplacement(self, index: int, source: str, target: str) -> bool:
        entry = _valid_replacement(source, target)
        if entry is None or not 0 <= index < len(self._settings.replacements):
            return False
        self._settings.replacements[index] = entry
        self.save()
        self.replacementsChanged.emit()
        return True

    @Slot(int)
    def removeReplacement(self, index: int) -> None:
        if 0 <= index < len(self._settings.replacements):
            del self._settings.replacements[index]
            self.save()
            self.replacementsChanged.emit()

    @Slot(str, result=bool)
    def addAppMode(self, app: str) -> bool:
        name = app.strip()[:200]
        if (not name or len(self._settings.app_modes) >= 50 or
                any(row["app"].casefold() == name.casefold()
                    for row in self._settings.app_modes)):
            return False
        self._settings.app_modes.append({"app": name, "style": "chat", "prompt": ""})
        self.save()
        self.appModesChanged.emit()
        return True

    @Slot(int, str)
    def setAppModeApp(self, index: int, app: str) -> None:
        name = app.strip()[:200]
        if (not name or not 0 <= index < len(self._settings.app_modes) or
                any(i != index and row["app"].casefold() == name.casefold()
                    for i, row in enumerate(self._settings.app_modes))):
            return
        self._settings.app_modes[index]["app"] = name
        self.save()
        self.appModesChanged.emit()

    @Slot(int, str)
    def setAppModeStyle(self, index: int, style: str) -> None:
        if style not in APP_MODE_STYLES or not 0 <= index < len(self._settings.app_modes):
            return
        self._settings.app_modes[index]["style"] = style
        self.save()
        self.appModesChanged.emit()

    @Slot(int, str)
    def setAppModePrompt(self, index: int, prompt: str) -> None:
        if not 0 <= index < len(self._settings.app_modes):
            return
        self._settings.app_modes[index]["prompt"] = prompt[:4000]
        self.save()
        self.appModesChanged.emit()

    @Slot(int)
    def removeAppMode(self, index: int) -> None:
        if 0 <= index < len(self._settings.app_modes):
            del self._settings.app_modes[index]
            self.save()
            self.appModesChanged.emit()

    def _get_vocabulary_text(self) -> str:
        return "\n".join(self._settings.vocabulary)

    def _set_vocabulary_text(self, text: str) -> None:
        terms = _clean_vocabulary(re.split(r"[,\n]", text))
        if terms != self._settings.vocabulary:
            self._settings.vocabulary = terms
            self.save()
            self.vocabularyChanged.emit()

    def _get_spoken_punctuation(self) -> bool:
        return self._settings.spoken_punctuation

    def _set_spoken_punctuation(self, value: bool) -> None:
        if value != self._settings.spoken_punctuation:
            self._settings.spoken_punctuation = value
            self.save()
            self.spokenPunctuationChanged.emit(value)

    def _get_voice_submit(self) -> bool:
        return self._settings.voice_submit

    def _set_voice_submit(self, value: bool) -> None:
        if value != self._settings.voice_submit:
            self._settings.voice_submit = value
            self.save()
            self.voiceSubmitChanged.emit(value)

    def _get_post_command(self) -> str:
        return self._settings.post_command

    def _set_post_command(self, value: str) -> None:
        value = value[:500]
        if value != self._settings.post_command:
            self._settings.post_command = value
            self.save()
            self.postCommandChanged.emit(value)

    def _get_pause_media(self) -> bool:
        return self._settings.pause_media

    def _set_pause_media(self, value: bool) -> None:
        if value != self._settings.pause_media:
            self._settings.pause_media = value
            self.save()
            self.pauseMediaChanged.emit(value)

    replacements = Property(
        "QVariantList", replacements_value, notify=replacementsChanged  # type: ignore[arg-type]
    )
    appModes = Property(
        "QVariantList", app_modes_value, notify=appModesChanged  # type: ignore[arg-type]
    )
    vocabularyText = Property(
        str, _get_vocabulary_text, _set_vocabulary_text, notify=vocabularyChanged
    )
    spokenPunctuation = Property(
        bool, _get_spoken_punctuation, _set_spoken_punctuation,
        notify=spokenPunctuationChanged,
    )
    voiceSubmit = Property(bool, _get_voice_submit, _set_voice_submit, notify=voiceSubmitChanged)
    postCommand = Property(str, _get_post_command, _set_post_command, notify=postCommandChanged)
    pauseMedia = Property(bool, _get_pause_media, _set_pause_media, notify=pauseMediaChanged)
    pauseMediaSupported = Property(bool, lambda self: sys.platform == "linux", constant=True)

    def proofread_local_model_value(self) -> str:
        return self._settings.proofread_local_model

    def proofread_custom_prompt_value(self) -> str:
        return self._settings.proofread_custom_prompt

    def proofread_prompt_language(self) -> str:
        """The dictation language drives the prompt language when explicit.

        active_language wins over language_hint; "" means neither is
        explicit and the caller should fall back to the UI language.
        """
        if self._settings.active_language in ("sv", "en"):
            return self._settings.active_language
        if self._settings.active_language != "auto":
            # Another explicit dictation language: the English prompt, which
            # tells the model to keep the text's own language.
            return "en"
        if self._settings.language_hint in ("sv", "en"):
            return self._settings.language_hint
        return ""

    def proofread_auto_value(self) -> bool:
        return self._settings.proofread_auto

    def proofread_target_value(self) -> str:
        return self._settings.proofread_target

    def proofread_level_value(self) -> str:
        return self._settings.proofread_level

    def notifications_enabled_value(self) -> bool:
        return self._settings.notifications_enabled

    def history_enabled_value(self) -> bool:
        return self._settings.history_enabled

    def history_retention_days_value(self) -> int:
        return self._settings.history_retention_days

    def recent_segments_enabled_value(self) -> bool:
        return self._settings.recent_segments_enabled

    def recent_segments_limit_value(self) -> int:
        return self._settings.recent_segments_limit

    # -- language → model mapping (S5-8) ---------------------------------

    def active_language_value(self) -> str:
        return self._settings.active_language

    def language_model_for(self, code: str) -> str:
        return self._settings.language_models.get(code, "")

    @Slot(str, result=str)
    def languageModelFor(self, code: str) -> str:
        return self.language_model_for(code)

    @Slot(str, str)
    def setLanguageModel(self, code: str, model_id: str) -> None:
        self.set_language_model(code, model_id)

    def set_language_model(self, code: str, model_id: str) -> None:
        """model_id "" clears the slot."""
        current = self._settings.language_models
        if model_id:
            if current.get(code) == model_id:
                return
            current[code] = model_id
        elif code in current:
            del current[code]
        else:
            return
        self.save()
        self.languageModelsChanged.emit()

    def language_favorites_value(self) -> list[str]:
        return self._settings.language_favorites.copy()

    @Slot(str, bool)
    def setLanguageFavorite(self, code: str, enabled: bool) -> None:
        current = self._settings.language_favorites.copy()
        if code not in ACTIVE_LANGUAGES:
            return
        if enabled and code not in current:
            current.append(code)
        elif not enabled and code in current and len(current) > 1:
            current.remove(code)
        else:
            return
        self._settings.language_favorites = current
        self.save()
        self.languageFavoritesChanged.emit()

    @Slot(str, int)
    def moveLanguageFavorite(self, code: str, target: int) -> None:
        current = self._settings.language_favorites.copy()
        if code not in current or not 0 <= target < len(current):
            return
        current.remove(code)
        current.insert(target, code)
        self._settings.language_favorites = current
        self.save()
        self.languageFavoritesChanged.emit()

    def _load(self) -> Settings:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            self._back_up_corrupt_file()
            return Settings()
        if not isinstance(raw, dict):
            self._back_up_corrupt_file()
            return Settings()
        return _coerced(raw)

    def _back_up_corrupt_file(self) -> None:
        backup = self._path.with_suffix(".json.bak")
        with contextlib.suppress(OSError):
            os.replace(self._path, backup)

    def reload_from_disk(self) -> None:
        """Reapply on-disk settings using the same coercion path as startup."""
        previous = self._settings
        self._settings = self._load()
        if previous.replacements != self._settings.replacements:
            self.replacementsChanged.emit()
        if previous.app_modes != self._settings.app_modes:
            self.appModesChanged.emit()
        if previous.vocabulary != self._settings.vocabulary:
            self.vocabularyChanged.emit()
        for name, signal in (
            ("spoken_punctuation", self.spokenPunctuationChanged),
            ("voice_submit", self.voiceSubmitChanged),
            ("post_command", self.postCommandChanged),
            ("pause_media", self.pauseMediaChanged),
        ):
            if getattr(previous, name) != getattr(self._settings, name):
                signal.emit(getattr(self._settings, name))
        if previous.host_models != self._settings.host_models:
            self.hostModelsChanged.emit()
        if previous.stt_device != self._settings.stt_device:
            self.sttDeviceChanged.emit(self._settings.stt_device)
        for setting_name, signal in (
            ("host_allow_client_prompt", self.hostAllowClientPromptChanged),
            ("host_progressive", self.hostProgressiveChanged),
            ("host_lan_enabled", self.hostLanEnabledChanged),
            ("host_lan_port", self.hostLanPortChanged),
            ("host_lan_address", self.hostLanAddressChanged),
            ("remote_host_pin", self.remoteHostPinChanged),
            ("progressive_transcription", self.progressiveTranscriptionChanged),
        ):
            if getattr(previous, setting_name) != getattr(self._settings, setting_name):
                signal.emit(getattr(self._settings, setting_name))
        if previous.host_allow_proofread != self._settings.host_allow_proofread:
            self.hostAllowProofreadChanged.emit(self._settings.host_allow_proofread)
        if previous.host_proofread_provider != self._settings.host_proofread_provider:
            self.hostProofreadProviderChanged.emit(self._settings.host_proofread_provider)

    def save(self) -> None:
        """Atomic write: never leave a half-written config behind."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        body = json.dumps(asdict(self._settings), indent=2, sort_keys=True) + "\n"
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self._path)

    def _get_language(self) -> str:
        return self._settings.language

    def _set_language(self, value: str) -> None:
        if value not in UI_LANGUAGES or value == self._settings.language:
            return
        self._settings.language = value
        self.save()
        self.languageChanged.emit(value)

    def _get_theme(self) -> str:
        return self._settings.theme

    def _set_theme(self, value: str) -> None:
        if value not in THEMES or value == self._settings.theme:
            return
        self._settings.theme = value
        self.save()
        self.themeChanged.emit(value)

    def _get_audio_device(self) -> str:
        return self._settings.audio_device

    def _set_audio_device(self, value: str) -> None:
        if not value or value == self._settings.audio_device:
            return
        self._settings.audio_device = value
        self.save()
        self.audioDeviceChanged.emit(value)

    def _shortcut_conflicts(self, value: str, field_name: str) -> bool:
        if not value.strip():
            return False
        platform = "macos" if sys.platform == "darwin" else (
            "windows" if sys.platform == "win32" else "linux"
        )
        fields_to_check = (
            "hotkey_toggle", "hotkey_toggle_alt", "hotkey_translate",
            "hotkey_command", "hotkey_ptt", "hotkey_language",
            "macos_fallback_hotkey", "macos_alt_hotkey", "macos_language_hotkey",
        ) if field_name == "hotkey_command" else ("hotkey_command",)
        for other in fields_to_check:
            if other == field_name:
                continue
            if other.startswith("macos_") and platform != "macos":
                continue
            if same_combo(value, getattr(self._settings, other), platform):
                return True
        return False

    def _make_str(field_name: str, signal_attr: str):  # type: ignore[misc]  # noqa: N805
        def getter(self: SettingsService) -> str:
            return getattr(self._settings, field_name)

        def setter(self: SettingsService, value: str) -> None:
            if value == getattr(self._settings, field_name):
                return
            if field_name.startswith(("hotkey_", "macos_")) and (
                field_name == "hotkey_command" or self._settings.hotkey_command
            ) and self._shortcut_conflicts(value, field_name):
                return
            setattr(self._settings, field_name, value)
            self.save()
            getattr(self, signal_attr).emit(value)

        return getter, setter

    def _make_bool(field_name: str, signal_attr: str):  # type: ignore[misc]  # noqa: N805
        def getter(self: SettingsService) -> bool:
            return getattr(self._settings, field_name)

        def setter(self: SettingsService, value: bool) -> None:
            if bool(value) == getattr(self._settings, field_name):
                return
            setattr(self._settings, field_name, bool(value))
            self.save()
            getattr(self, signal_attr).emit(bool(value))

        return getter, setter

    def _make_window_dimension(field_name: str, signal_attr: str):  # type: ignore[misc]  # noqa: N805
        def getter(self: SettingsService) -> int:
            return getattr(self._settings, field_name)

        def setter(self: SettingsService, value: int) -> None:
            if type(value) is not int:
                return
            clamped = max(WINDOW_DIMENSION_MIN, min(WINDOW_DIMENSION_MAX, value))
            if clamped == getattr(self._settings, field_name):
                return
            setattr(self._settings, field_name, clamped)
            self.save()
            getattr(self, signal_attr).emit(clamped)

        return getter, setter

    _get_model_id, _set_model_id = _make_str("model_id", "modelIdChanged")
    _get_language_hint, _set_language_hint = _make_str("language_hint", "languageHintChanged")
    _get_auto_copy, _set_auto_copy = _make_bool("auto_copy", "autoCopyChanged")
    _get_auto_paste, _set_auto_paste = _make_bool("auto_paste", "autoPasteChanged")
    _get_sound_cues, _set_sound_cues = _make_bool("sound_cues", "soundCuesChanged")
    _get_notifications, _set_notifications = _make_bool(
        "notifications_enabled", "notificationsEnabledChanged"
    )
    _get_onboarding_done, _set_onboarding_done = _make_bool(
        "onboarding_done", "onboardingDoneChanged"
    )
    _get_welcome_seen, _set_welcome_seen = _make_bool("welcome_seen", "welcomeSeenChanged")
    _get_vad_enabled, _set_vad_enabled = _make_bool("vad_enabled", "vadEnabledChanged")
    _get_filter_subtitles, _set_filter_subtitles = _make_bool(
        "filter_subtitle_phrases", "filterSubtitlePhrasesChanged"
    )
    _get_evdev_enabled, _set_evdev_enabled = _make_bool("evdev_enabled", "evdevEnabledChanged")
    _get_hotkeys_enabled, _set_hotkeys_enabled = _make_bool(
        "hotkeys_enabled", "hotkeysEnabledChanged"
    )
    _get_hotkey_toggle, _set_hotkey_toggle = _make_str("hotkey_toggle", "hotkeyToggleChanged")
    _get_hotkey_toggle_alt, _set_hotkey_toggle_alt = _make_str(
        "hotkey_toggle_alt", "hotkeyToggleAltChanged"
    )
    def _get_hotkey_translate(self) -> str:
        return self._settings.hotkey_translate

    def _set_hotkey_translate(self, value: str) -> None:
        value = value.strip()
        if value != self._settings.hotkey_translate:
            if self._settings.hotkey_command and self._shortcut_conflicts(
                value, "hotkey_translate"
            ):
                return
            self._settings.hotkey_translate = value
            self.save()
            self.hotkeyTranslateChanged.emit(value)

    def _get_hotkey_command(self) -> str:
        return self._settings.hotkey_command

    def _set_hotkey_command(self, value: str) -> None:
        value = value.strip()
        if value != self._settings.hotkey_command:
            if self._shortcut_conflicts(value, "hotkey_command"):
                return
            self._settings.hotkey_command = value
            self.save()
            self.hotkeyCommandChanged.emit(value)

    def _get_translate_to(self) -> str:
        return self._settings.translate_to

    def _set_translate_to(self, value: str) -> None:
        code = normalize_translation_language(value)
        if code != self._settings.translate_to:
            self._settings.translate_to = code
            self.save()
            self.translateToChanged.emit(code)

    _get_hotkey_ptt, _set_hotkey_ptt = _make_str("hotkey_ptt", "hotkeyPttChanged")
    _get_hotkey_language, _set_hotkey_language = _make_str(
        "hotkey_language", "hotkeyLanguageChanged"
    )
    _get_macos_double_tap, _set_macos_double_tap = _make_bool(
        "macos_double_tap_enabled", "macosDoubleTapEnabledChanged"
    )
    _get_macos_fallback_hotkey, _set_macos_fallback_hotkey = _make_str(
        "macos_fallback_hotkey", "macosFallbackHotkeyChanged"
    )
    _get_macos_alt_hotkey, _set_macos_alt_hotkey = _make_str(
        "macos_alt_hotkey", "macosAltHotkeyChanged"
    )
    _get_macos_language_hotkey, _set_macos_language_hotkey = _make_str(
        "macos_language_hotkey", "macosLanguageHotkeyChanged"
    )
    _get_windows_double_tap, _set_windows_double_tap = _make_bool(
        "windows_double_tap_enabled", "windowsDoubleTapEnabledChanged"
    )
    _get_host_enabled, _set_host_enabled = _make_bool("host_enabled", "hostEnabledChanged")
    _get_host_lan_enabled, _set_host_lan_enabled = _make_bool(
        "host_lan_enabled", "hostLanEnabledChanged"
    )
    _get_host_allow_client_prompt, _set_host_allow_client_prompt = _make_bool(
        "host_allow_client_prompt", "hostAllowClientPromptChanged"
    )
    _get_host_progressive, _set_host_progressive = _make_bool(
        "host_progressive", "hostProgressiveChanged"
    )
    _get_progressive_transcription, _set_progressive_transcription = _make_bool(
        "progressive_transcription", "progressiveTranscriptionChanged"
    )
    _get_host_allow_proofread, _set_host_allow_proofread = _make_bool(
        "host_allow_proofread", "hostAllowProofreadChanged"
    )
    _get_use_local_host_service, _set_use_local_host_service = _make_bool(
        "use_local_host_service", "useLocalHostServiceChanged"
    )
    _get_models_window_width, _set_models_window_width = _make_window_dimension(
        "models_window_width", "modelsWindowWidthChanged"
    )
    _get_models_window_height, _set_models_window_height = _make_window_dimension(
        "models_window_height", "modelsWindowHeightChanged"
    )
    _get_settings_window_width, _set_settings_window_width = _make_window_dimension(
        "settings_window_width", "settingsWindowWidthChanged"
    )
    _get_settings_window_height, _set_settings_window_height = _make_window_dimension(
        "settings_window_height", "settingsWindowHeightChanged"
    )

    def _get_evdev_modifier(self) -> str:
        return self._settings.evdev_modifier

    def _set_evdev_modifier(self, value: str) -> None:
        if value not in ("ctrl", "alt", "shift") or value == self._settings.evdev_modifier:
            return
        self._settings.evdev_modifier = value
        self.save()
        self.evdevModifierChanged.emit(value)

    def _get_output_mode(self) -> str:
        return self._settings.output_mode

    def _set_output_mode(self, value: str) -> None:
        if value not in OUTPUT_MODES or value == self._settings.output_mode:
            return
        self._settings.output_mode = value
        self.save()
        self.outputModeChanged.emit(value)

    _get_engine, _set_engine = _make_str("engine", "engineChanged")

    _get_remote_host_fallback, _set_remote_host_fallback = _make_bool(
        "remote_host_fallback_local", "remoteHostFallbackLocalChanged"
    )
    def _get_remote_proofread_where(self) -> str:
        return self._settings.remote_proofread_where

    def _set_remote_proofread_where(self, value: str) -> None:
        if value not in REMOTE_PROOFREAD_WHERE or value == self._settings.remote_proofread_where:
            return
        self._settings.remote_proofread_where = value
        self.save()
        self.remoteProofreadWhereChanged.emit(value)

    def _get_remote_host_url(self) -> str:
        return self._settings.remote_host_url

    def set_remote_host_url(self, value: str) -> None:
        normalized = normalize_remote_host_url(value)
        if normalized == self._settings.remote_host_url:
            return
        self._settings.remote_host_url = normalized
        # A pin needs an https address; an emptied or http address cannot keep one.
        pin_dropped = bool(self._settings.remote_host_pin) and not normalized.startswith("https://")
        if pin_dropped:
            self._settings.remote_host_pin = ""
        self.save()
        if pin_dropped:
            self.remoteHostPinChanged.emit("")
        self.remoteHostUrlChanged.emit(normalized)

    def set_remote_host_pin(self, value: str) -> None:
        """Store a valid pin (or "" for none); an invalid pin is ignored."""
        pin = value.strip()
        if pin and parse_pin(pin) is None:
            return
        if pin == self._settings.remote_host_pin:
            return
        self._settings.remote_host_pin = pin
        self.save()
        self.remoteHostPinChanged.emit(pin)
    _get_proofread_cloud, _set_proofread_cloud = _make_str(
        "proofread_cloud_provider", "proofreadProviderChanged"
    )
    _get_custom_prompt_raw, _set_custom_prompt_raw = _make_str(
        "proofread_custom_prompt", "proofreadCustomPromptChanged"
    )

    def _get_proofread_model(self) -> str:
        return self._settings.proofread_model

    def _set_proofread_model(self, value: str) -> None:
        cleaned = value.strip()  # "" = the provider's default model
        if cleaned == self._settings.proofread_model:
            return
        self._settings.proofread_model = cleaned
        self.save()
        self.proofreadModelChanged.emit(cleaned)

    def _get_proofread_openrouter_provider(self) -> str:
        return self._settings.proofread_openrouter_provider

    def _set_proofread_openrouter_provider(self, value: str) -> None:
        cleaned = clean_openrouter_provider(value)  # invalid input means "any provider"
        if cleaned == self._settings.proofread_openrouter_provider:
            return
        self._settings.proofread_openrouter_provider = cleaned
        self.save()
        self.proofreadOpenRouterProviderChanged.emit(cleaned)

    def _get_proofread_local_model(self) -> str:
        return self._settings.proofread_local_model

    def _set_proofread_local_model(self, value: str) -> None:
        cleaned = value.strip()  # "" = best installed local model
        if cleaned == self._settings.proofread_local_model:
            return
        self._settings.proofread_local_model = cleaned
        self.save()
        self.proofreadLocalModelChanged.emit(cleaned)

    # -- proofreading switch/target/level (S089): the canonical fields -------

    def _get_proofread_auto(self) -> bool:
        return self._settings.proofread_auto

    def _set_proofread_auto(self, value: bool) -> None:
        value = bool(value)
        if value == self._settings.proofread_auto:
            return
        self._settings.proofread_auto = value
        self.save()
        self.proofreadAutoChanged.emit(value)
        self.autoProofreadEnabledChanged.emit(value)
        self.autoProofreadModeChanged.emit(self._get_auto_proofread_mode())

    def _get_proofread_target(self) -> str:
        return self._settings.proofread_target

    def _set_proofread_target(self, value: str) -> None:
        if value not in PROOFREAD_TARGETS or value == self._settings.proofread_target:
            return
        old_mode = self._get_auto_proofread_mode()
        self._settings.proofread_target = value
        self.save()
        self.proofreadTargetChanged.emit(value)
        new_mode = self._get_auto_proofread_mode()
        if new_mode != old_mode:
            self.autoProofreadModeChanged.emit(new_mode)

    def _get_proofread_level(self) -> str:
        return self._settings.proofread_level

    def _set_proofread_level(self, value: str) -> None:
        mapped = LEGACY_LEVELS.get(value, value)
        if mapped not in LEVELS or mapped == self._settings.proofread_level:
            return
        self._settings.proofread_level = mapped
        self.save()
        self.proofreadLevelChanged.emit(mapped)
        self.proofreadAutoLevelChanged.emit(mapped)

    # -- compatibility shims for QML, which still speaks the old names -------

    def _get_auto_proofread_level(self) -> str:
        return self._settings.proofread_level

    def _set_auto_proofread_level(self, value: str) -> None:
        self._set_proofread_level(value)

    def _get_auto_proofread_mode(self) -> str:
        return "off" if not self._settings.proofread_auto else self._settings.proofread_target

    def _set_auto_proofread_mode(self, value: str) -> None:
        if value not in AUTO_PROOFREAD_MODES or value == self._get_auto_proofread_mode():
            return
        old_auto = self._settings.proofread_auto
        old_target = self._settings.proofread_target
        if value == "off":
            self._settings.proofread_auto = False
        else:
            self._settings.proofread_auto = True
            self._settings.proofread_target = value
        self.save()
        self.autoProofreadModeChanged.emit(value)
        if self._settings.proofread_auto != old_auto:
            self.proofreadAutoChanged.emit(self._settings.proofread_auto)
            self.autoProofreadEnabledChanged.emit(self._settings.proofread_auto)
        if self._settings.proofread_target != old_target:
            self.proofreadTargetChanged.emit(self._settings.proofread_target)

    def _get_auto_proofread_enabled(self) -> bool:
        """Compatibility property for older QML; the switch is authoritative."""
        return self._settings.proofread_auto

    def _set_auto_proofread_enabled(self, value: bool) -> None:
        """Toggles the switch only; the target is left untouched."""
        self._set_proofread_auto(bool(value))

    _get_recording_save_dir, _set_recording_save_dir = _make_str(
        "recording_save_dir", "recordingSaveDirChanged"
    )

    def _get_recording_save_mode(self) -> str:
        return self._settings.recording_save_mode

    def _set_recording_save_mode(self, value: str) -> None:
        if value not in RECORDING_SAVE_MODES or value == self._settings.recording_save_mode:
            return
        self._settings.recording_save_mode = value
        self.save()
        self.recordingSaveModeChanged.emit(value)

    def _get_recording_format(self) -> str:
        return self._settings.recording_format

    def _set_recording_format(self, value: str) -> None:
        if value not in RECORDING_FORMATS or value == self._settings.recording_format:
            return
        self._settings.recording_format = value
        self.save()
        self.recordingFormatChanged.emit(value)

    _get_history_enabled, _set_history_enabled = _make_bool(
        "history_enabled", "historyEnabledChanged"
    )

    def _get_history_retention(self) -> int:
        return self._settings.history_retention_days

    def _set_history_retention(self, value: int) -> None:
        clamped = max(1, int(value))
        if clamped == self._settings.history_retention_days:
            return
        self._settings.history_retention_days = clamped
        self.save()
        self.historyRetentionChanged.emit(clamped)

    _get_recent_segments_enabled, _set_recent_segments_enabled = _make_bool(
        "recent_segments_enabled", "recentSegmentsEnabledChanged"
    )

    def _get_recent_segments_limit(self) -> int:
        return self._settings.recent_segments_limit

    def _set_recent_segments_limit(self, value: int) -> None:
        clamped = max(1, min(50, int(value)))
        if clamped == self._settings.recent_segments_limit:
            return
        self._settings.recent_segments_limit = clamped
        self.save()
        self.recentSegmentsLimitChanged.emit(clamped)

    _get_usage_tracking, _set_usage_tracking = _make_bool(
        "usage_tracking_enabled", "usageTrackingChanged"
    )

    def _get_display_currency(self) -> str:
        return self._settings.display_currency

    def _set_display_currency(self, value: str) -> None:
        if value not in DISPLAY_CURRENCIES or value == self._settings.display_currency:
            return
        self._settings.display_currency = value
        self.save()
        self.displayCurrencyChanged.emit(value)

    def _get_silence_autostop(self) -> float:
        return self._settings.silence_autostop_seconds

    def _set_silence_autostop(self, value: float) -> None:
        clamped = max(0.0, float(value))
        if clamped == self._settings.silence_autostop_seconds:
            return
        self._settings.silence_autostop_seconds = clamped
        self.save()
        self.silenceAutostopChanged.emit(clamped)

    def _get_transcription_mode(self) -> str:
        return self._settings.transcription_mode

    def _set_transcription_mode(self, value: str) -> None:
        if value not in TRANSCRIPTION_MODES or value == self._settings.transcription_mode:
            return
        self._settings.transcription_mode = value
        self.save()
        self.transcriptionModeChanged.emit(value)

    def _get_stt_device(self) -> str:
        return self._settings.stt_device

    def _set_stt_device(self, value: str) -> None:
        if (
            value not in ("auto", "cpu", "metal", "vulkan", "cuda")
            or value == self._settings.stt_device
        ):
            return
        self._settings.stt_device = value
        self.save()
        self.sttDeviceChanged.emit(value)

    def _get_host_proofread_provider(self) -> str:
        return self._settings.host_proofread_provider

    def _set_host_proofread_provider(self, value: str) -> None:
        if value not in HOST_PROOFREAD_PROVIDERS or value == self._settings.host_proofread_provider:
            return
        self._settings.host_proofread_provider = value
        self.save()
        self.hostProofreadProviderChanged.emit(value)

    def _get_host_public_port(self) -> int:
        return self._settings.host_public_port

    def _set_host_public_port(self, value: int) -> None:
        if value not in HOST_PUBLIC_PORTS or value == self._settings.host_public_port:
            return
        self._settings.host_public_port = value
        self.save()
        self.hostPublicPortChanged.emit(value)

    def _get_host_lan_port(self) -> int:
        return self._settings.host_lan_port

    def _set_host_lan_port(self, value: int) -> None:
        if type(value) is not int or not 1 <= value <= 65535:
            return
        if value == self._settings.host_lan_port:
            return
        self._settings.host_lan_port = value
        self.save()
        self.hostLanPortChanged.emit(value)

    def _get_host_lan_address(self) -> str:
        return self._settings.host_lan_address

    def _set_host_lan_address(self, value: str) -> None:
        normalized = normalize_lan_address(value)
        if (value.strip() and not normalized) or normalized == self._settings.host_lan_address:
            return  # an address that is not private IPv4 is ignored; "" clears the override
        self._settings.host_lan_address = normalized
        self.save()
        self.hostLanAddressChanged.emit(normalized)

    def _get_host_port(self) -> int:
        return self._settings.host_port

    def _set_host_port(self, value: int) -> None:
        if type(value) is not int or not 1 <= value <= 65535:
            return
        if value == self._settings.host_port:
            return
        self._settings.host_port = value
        self.save()
        self.hostPortChanged.emit(value)

    def _get_engine_idle_unload_minutes(self) -> int:
        return self._settings.engine_idle_unload_minutes

    def _set_engine_idle_unload_minutes(self, value: int) -> None:
        clamped = max(0, min(1440, int(value)))
        if clamped == self._settings.engine_idle_unload_minutes:
            return
        self._settings.engine_idle_unload_minutes = clamped
        self.save()
        self.engineIdleUnloadMinutesChanged.emit(clamped)

    language = Property(str, _get_language, _set_language, notify=languageChanged)
    theme = Property(str, _get_theme, _set_theme, notify=themeChanged)
    audioDevice = Property(str, _get_audio_device, _set_audio_device, notify=audioDeviceChanged)
    modelId = Property(str, _get_model_id, _set_model_id, notify=modelIdChanged)
    languageHint = Property(str, _get_language_hint, _set_language_hint, notify=languageHintChanged)
    autoCopy = Property(bool, _get_auto_copy, _set_auto_copy, notify=autoCopyChanged)
    autoPaste = Property(bool, _get_auto_paste, _set_auto_paste, notify=autoPasteChanged)
    soundCues = Property(bool, _get_sound_cues, _set_sound_cues, notify=soundCuesChanged)
    notificationsEnabled = Property(
        bool, _get_notifications, _set_notifications, notify=notificationsEnabledChanged
    )
    onboardingDone = Property(
        bool, _get_onboarding_done, _set_onboarding_done, notify=onboardingDoneChanged
    )
    welcomeSeen = Property(bool, _get_welcome_seen, _set_welcome_seen, notify=welcomeSeenChanged)
    vadEnabled = Property(bool, _get_vad_enabled, _set_vad_enabled, notify=vadEnabledChanged)
    filterSubtitlePhrases = Property(
        bool, _get_filter_subtitles, _set_filter_subtitles, notify=filterSubtitlePhrasesChanged
    )
    evdevEnabled = Property(
        bool, _get_evdev_enabled, _set_evdev_enabled, notify=evdevEnabledChanged
    )
    hotkeysEnabled = Property(
        bool, _get_hotkeys_enabled, _set_hotkeys_enabled, notify=hotkeysEnabledChanged
    )
    hotkeyToggle = Property(str, _get_hotkey_toggle, _set_hotkey_toggle, notify=hotkeyToggleChanged)
    hotkeyToggleAlt = Property(
        str, _get_hotkey_toggle_alt, _set_hotkey_toggle_alt, notify=hotkeyToggleAltChanged
    )
    hotkeyTranslate = Property(
        str, _get_hotkey_translate, _set_hotkey_translate, notify=hotkeyTranslateChanged
    )
    hotkeyCommand = Property(
        str, _get_hotkey_command, _set_hotkey_command, notify=hotkeyCommandChanged
    )
    translateTo = Property(str, _get_translate_to, _set_translate_to, notify=translateToChanged)
    hotkeyPtt = Property(str, _get_hotkey_ptt, _set_hotkey_ptt, notify=hotkeyPttChanged)
    hotkeyLanguage = Property(
        str, _get_hotkey_language, _set_hotkey_language, notify=hotkeyLanguageChanged
    )
    evdevModifier = Property(
        str, _get_evdev_modifier, _set_evdev_modifier, notify=evdevModifierChanged
    )
    macosDoubleTapEnabled = Property(
        bool,
        _get_macos_double_tap,
        _set_macos_double_tap,
        notify=macosDoubleTapEnabledChanged,
    )
    macosFallbackHotkey = Property(
        str,
        _get_macos_fallback_hotkey,
        _set_macos_fallback_hotkey,
        notify=macosFallbackHotkeyChanged,
    )
    macosAltHotkey = Property(
        str, _get_macos_alt_hotkey, _set_macos_alt_hotkey, notify=macosAltHotkeyChanged,
    )
    macosLanguageHotkey = Property(
        str, _get_macos_language_hotkey, _set_macos_language_hotkey,
        notify=macosLanguageHotkeyChanged,
    )
    windowsDoubleTapEnabled = Property(
        bool, _get_windows_double_tap, _set_windows_double_tap,
        notify=windowsDoubleTapEnabledChanged,
    )
    modelsWindowWidth = Property(
        int, _get_models_window_width, _set_models_window_width,
        notify=modelsWindowWidthChanged,
    )
    modelsWindowHeight = Property(
        int, _get_models_window_height, _set_models_window_height,
        notify=modelsWindowHeightChanged,
    )
    settingsWindowWidth = Property(
        int, _get_settings_window_width, _set_settings_window_width,
        notify=settingsWindowWidthChanged,
    )
    settingsWindowHeight = Property(
        int, _get_settings_window_height, _set_settings_window_height,
        notify=settingsWindowHeightChanged,
    )
    outputMode = Property(str, _get_output_mode, _set_output_mode, notify=outputModeChanged)
    engine = Property(str, _get_engine, _set_engine, notify=engineChanged)
    remoteHostUrl = Property(
        str, _get_remote_host_url, set_remote_host_url, notify=remoteHostUrlChanged
    )
    remoteHostFallbackLocal = Property(
        bool, _get_remote_host_fallback, _set_remote_host_fallback,
        notify=remoteHostFallbackLocalChanged,
    )
    remoteProofreadWhere = Property(
        str, _get_remote_proofread_where, _set_remote_proofread_where,
        notify=remoteProofreadWhereChanged,
    )
    usageTrackingEnabled = Property(
        bool, _get_usage_tracking, _set_usage_tracking, notify=usageTrackingChanged
    )
    displayCurrency = Property(
        str, _get_display_currency, _set_display_currency, notify=displayCurrencyChanged
    )
    proofreadCloudProvider = Property(
        str, _get_proofread_cloud, _set_proofread_cloud, notify=proofreadProviderChanged
    )
    proofreadModel = Property(
        str, _get_proofread_model, _set_proofread_model, notify=proofreadModelChanged
    )
    proofreadOpenRouterProvider = Property(
        str,
        _get_proofread_openrouter_provider,
        _set_proofread_openrouter_provider,
        notify=proofreadOpenRouterProviderChanged,
    )
    proofreadLocalModel = Property(
        str,
        _get_proofread_local_model,
        _set_proofread_local_model,
        notify=proofreadLocalModelChanged,
    )
    proofreadCustomPrompt = Property(
        str,
        _get_custom_prompt_raw,
        _set_custom_prompt_raw,
        notify=proofreadCustomPromptChanged,
    )
    proofreadAuto = Property(
        bool, _get_proofread_auto, _set_proofread_auto, notify=proofreadAutoChanged
    )
    proofreadTarget = Property(
        str, _get_proofread_target, _set_proofread_target, notify=proofreadTargetChanged
    )
    proofreadLevel = Property(
        str, _get_proofread_level, _set_proofread_level, notify=proofreadLevelChanged
    )
    autoProofreadLevel = Property(
        str, _get_auto_proofread_level, _set_auto_proofread_level, notify=proofreadAutoLevelChanged
    )
    autoProofreadMode = Property(
        str,
        _get_auto_proofread_mode,
        _set_auto_proofread_mode,
        notify=autoProofreadModeChanged,
    )
    autoProofreadEnabled = Property(
        bool,
        _get_auto_proofread_enabled,
        _set_auto_proofread_enabled,
        notify=autoProofreadEnabledChanged,
    )
    recordingSaveMode = Property(
        str,
        _get_recording_save_mode,
        _set_recording_save_mode,
        notify=recordingSaveModeChanged,
    )
    recordingFormat = Property(
        str, _get_recording_format, _set_recording_format, notify=recordingFormatChanged
    )
    recordingSaveDir = Property(
        str,
        _get_recording_save_dir,
        _set_recording_save_dir,
        notify=recordingSaveDirChanged,
    )
    historyEnabled = Property(
        bool, _get_history_enabled, _set_history_enabled, notify=historyEnabledChanged
    )
    historyRetentionDays = Property(
        int, _get_history_retention, _set_history_retention, notify=historyRetentionChanged
    )
    recentSegmentsEnabled = Property(
        bool,
        _get_recent_segments_enabled,
        _set_recent_segments_enabled,
        notify=recentSegmentsEnabledChanged,
    )
    recentSegmentsLimit = Property(
        int,
        _get_recent_segments_limit,
        _set_recent_segments_limit,
        notify=recentSegmentsLimitChanged,
    )

    def _get_active_language(self) -> str:
        return self._settings.active_language

    def _set_active_language(self, value: str) -> None:
        if value not in ACTIVE_LANGUAGES or value == self._settings.active_language:
            return
        self._settings.active_language = value
        self.save()
        self.activeLanguageChanged.emit(value)

    activeLanguage = Property(
        str, _get_active_language, _set_active_language, notify=activeLanguageChanged
    )
    languageFavorites = Property(
        "QVariantList", language_favorites_value, notify=languageFavoritesChanged  # type: ignore[arg-type]
    )
    hostEnabled = Property(bool, _get_host_enabled, _set_host_enabled, notify=hostEnabledChanged)
    hostPort = Property(int, _get_host_port, _set_host_port, notify=hostPortChanged)
    set_host_lan_enabled = _set_host_lan_enabled
    set_host_lan_port = _set_host_lan_port
    set_host_lan_address = _set_host_lan_address
    hostLanEnabled = Property(
        bool, _get_host_lan_enabled, _set_host_lan_enabled, notify=hostLanEnabledChanged
    )
    hostLanPort = Property(int, _get_host_lan_port, _set_host_lan_port, notify=hostLanPortChanged)
    hostLanAddress = Property(
        str, _get_host_lan_address, _set_host_lan_address, notify=hostLanAddressChanged
    )
    remoteHostPin = Property(str, lambda self: self._settings.remote_host_pin,
                             notify=remoteHostPinChanged)
    hostPublicPort = Property(
        int, _get_host_public_port, _set_host_public_port, notify=hostPublicPortChanged
    )
    hostAllowClientPrompt = Property(
        bool, _get_host_allow_client_prompt, _set_host_allow_client_prompt,
        notify=hostAllowClientPromptChanged,
    )
    hostProgressive = Property(
        bool, _get_host_progressive, _set_host_progressive, notify=hostProgressiveChanged,
    )
    hostAllowProofread = Property(
        bool,
        _get_host_allow_proofread,
        _set_host_allow_proofread,
        notify=hostAllowProofreadChanged,
    )
    hostModels = Property(
        "QVariantMap", host_models_value, notify=hostModelsChanged  # type: ignore[arg-type]
    )
    useLocalHostService = Property(
        bool,
        _get_use_local_host_service,
        _set_use_local_host_service,
        notify=useLocalHostServiceChanged,
    )
    hostProofreadProvider = Property(
        str,
        _get_host_proofread_provider,
        _set_host_proofread_provider,
        notify=hostProofreadProviderChanged,
    )
    sttDevice = Property(str, _get_stt_device, _set_stt_device, notify=sttDeviceChanged)
    engineIdleUnloadMinutes = Property(
        int,
        _get_engine_idle_unload_minutes,
        _set_engine_idle_unload_minutes,
        notify=engineIdleUnloadMinutesChanged,
    )
    silenceAutostopSeconds = Property(
        float, _get_silence_autostop, _set_silence_autostop, notify=silenceAutostopChanged
    )
    progressiveTranscription = Property(
        bool, _get_progressive_transcription, _set_progressive_transcription,
        notify=progressiveTranscriptionChanged,
    )
    transcriptionMode = Property(
        str,
        _get_transcription_mode,
        _set_transcription_mode,
        notify=transcriptionModeChanged,
    )
