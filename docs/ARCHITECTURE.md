# Viska architecture

## Decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | Python ≥3.11 + PySide6-Essentials (Qt 6.8+) with QML UI | Fastest path to a comprehensive app; Qt-native look on KDE Plasma; direct access to the Python STT ecosystem. Speech Note proves Qt is right for this domain; VocaLinux proves Python is fast to iterate. |
| D2 | Default local engine: whisper.cpp via pywhispercpp | Single pip dependency, Vulkan-capable, small models (GGML q5_0). faster-whisper (CTranslate2) is an optional `[ct2]` extra — avoids Speech Note's 1.2 GiB everything-bundled trap. |
| D3 | Platform-native hotkey backends | Linux uses portal-first plus opt-in evdev; macOS uses a passive Quartz event tap behind Input Monitoring. Bare-modifier double-tap stays isolated from application logic and always has a conventional shortcut fallback. |
| D4 | Injection: probed ladder, never one mechanism | No single method works everywhere on Wayland. Order: ydotool → IBus commit_text → wtype → xdotool → clipboard+notify. wtype is dead on KWin/Mutter — never rely on it for KDE. |
| D5 | Money as integer micro-USD | 1 USD = 1_000_000 µUSD. STT prices are fractions of a cent per minute; floats are banned. Currency conversion is display-only with visible rate date. |
| D6 | Secrets in system keyring only | `keyring` lib → KWallet on Plasma, Secret Service elsewhere, Keychain on macOS. Config JSON never holds keys. |
| D7 | Settings = JSON at XDG config dir | Diffable, documentable, testable; mirrors what VocaLinux does well. |
| D8 | Usage tracking = local SQLite, opt-in | Stdlib sqlite3; no network, no telemetry. |
| D9 | Model catalog = pinned JSON | Speech Note's models.json pattern, simplified: exact URL + sha256 + size + license per entry; user-extendable via a drop-in file. CRC32 (their choice) is replaced by sha256. |
| D10 | App ID `se.idealvision.viska` | D-Bus name, desktop file, Flatpak id. |
| D11 | i18n: Qt Linguist, en source, sv complete | Auto-select from locale (Plasma Swedish → Swedish UI), manual override. |
| D12 | License GPL-3.0 | Linux desktop norm; allows porting VocaLinux (GPL-3.0) snippets if ever needed. |
| D13 | Shared Qt-free `EngineManager` | One loaded engine per key, leased by consumers (GUI now, host-mode server later). Per-engine inference lock served by priority (local before remote), idle unload (`engine_idle_unload_minutes`), and per-priority interest so one consumer's settings change never evicts an engine another still wants. |
| D14 | Network host security model | Host mode serves the local engines to the user's other devices (docs/HOST_PROTOCOL.md). **Opt-in** (`host_enabled`, default off). The server binds **127.0.0.1 only**; TLS and reachability come from `tailscale serve` on the tailnet, so Viska never opens a port to the LAN. Every endpoint but `/health` needs a **bearer token** (`secrets.token_urlsafe(32)`, compared with `hmac.compare_digest`) kept in the **keyring** under account `viska-host`, never in the settings JSON; `?token=` is accepted for WebSockets only and masked in every log line. **`VISKA_HOST_TOKEN`** overrides the keyring for headless and service use, because a systemd user service may not reach the Secret Service; the override is read, never written. Requests lease the shared engines with `Priority.REMOTE`, so local dictation always goes first. **No content logging**: only durations, byte counts and status; proofreading uses the host's own provider settings and keyring key. **Local network (0.9.0, opt-in, off by default):** `host_lan_enabled` adds a *second* listener on `0.0.0.0:host_lan_port` (default 8766) beside the loopback one. It is **TLS 1.2/1.3 only** (plain HTTP is never served on it) with a self-signed ECDSA P-256 certificate that `host/tls.py` creates once in `<data dir>/host-tls/` (key mode 0600, never logged); clients trust it through a **pin** (SHA-256 of the certificate) carried in the pairing link, not through a CA. The listener refuses every peer outside 10/8, 172.16/12, 192.168/16, 169.254/16 and 127/8 with HTTP 403 (`host/lan.py`), and `/v1/local/proof` does not exist on it. A busy port or a bad certificate only sets `lan_status` (`port_busy`, `cert_error`, `error`): it never stops the loopback listener, so the Tailscale path is unaffected. "Renew certificate" makes a new key and invalidates every local-network pairing. |
| D15 | Remote GPU client is its own engine kind | `engine = "remote-host"` (`core/engines/remote.py`) talks to the user's own Viska host over a private network (Tailscale), not to a provider: no cloud badge (`isCloud` false, `isRemoteHost` true), no usage or cost recording, no cloud-consent flow. Address in settings (`remote_host_url`, normalised to https), token only in the keyring (account `viska-remote-host`). The client always sends the language; the host picks its model. If the host is unreachable or errors, dictation falls back to the local model for the language (`remote_host_fallback_local`, default on) with a non-fatal notice, and the host is not retried for 60 s, so dictated text is never lost. **Pinned hosts (0.9.0):** a pairing link with `pin` makes the host *pinned* (`remote_host_pin`, needs an https address). Every client of a host is built in `core/hostclient.py` (a test forbids `httpx.Client(` and `create_connection(` anywhere else): for a pinned host the TLS handshake is completed and the certificate's SHA-256 is compared with the pin in constant time **before any request byte or token is sent**, on every connection (HTTP and WebSocket); hostname, CA chain and dates are not checked and proxies are bypassed. A mismatch is its own error, `pin_mismatch` (also through httpx's wrapping), and is not hidden behind the 60 s backoff: the local model may serve the recording but the notice says the certificate changed. A pinned host that does not answer gives `lan_timeout`. The token of a pinned host lives in the keyring under `viska-remote-host:pin:<pin>`, so a new address (a new DHCP lease) keeps both pin and token; an unpinned host is unchanged (per address). |

## Module map

```
src/viska/
  app.py            QApplication bootstrap, single instance, tray, QML engine
  cli.py            argv → D-Bus verbs against the running instance
  dbusapi.py        se.idealvision.viska service (QtDBus)
  tray.py           QSystemTrayIcon + state menu (optional: app runs without a tray)
  core/
    state.py        AppState enum + AppController (dictation state machine)
    ipc.py          single-instance guard + local verb channel (QLocalServer)
    theme.py        scheme resolution (settings + style hints + kdeglobals), palette
    i18n.py         QTranslator lifecycle, locale resolution, .ts→.qm on-demand compile
    audio.py        sounddevice capture, resample to 16 kHz mono, level meter
    mictest.py      QML-facing mic-test controller (lazy [stt] import, status surfacing)
    vad.py          Silero ONNX VAD + amplitude fallback, frame buffer, silence auto-stop
    settings.py     dataclass schema ↔ JSON, change signals
    dictation.py    pipeline orchestration: recorder → VAD → engine lease → text signals
    sounds.py       start/stop/error cues via system players or sounddevice (optional, degrades silent)
    onboarding.py   first-run wizard: RAM+language → model recommendation → download
    sysinfo.py      system probes (RAM) for recommendations
    secrets.py      keyring wrapper (get/set/delete per provider; host token D14, remote-host token D15)
    remotehost.py  QML-facing remote GPU settings: URL, token, connection test (D15)
    engines/
      base.py       STTEngine ABC: load(), transcribe(audio, lang) → segments, unload()
      manager.py    Qt-free EngineManager: engine cache, leases, priority inference lock, idle unload
      whispercpp.py pywhispercpp engine (default)
      remote.py     RemoteHostEngine: client for a Viska host (D15), never served by the host itself
    hostclient.py  every httpx/websocket connection to a host, with pin verification (D15)
      fasterwhisper.py  optional [ct2] engine
      cohere.py     Cohere Transcribe 2 through a CrispASR child process (see "Cohere engine")
      cloud/
        compat.py   OpenAI-compatible base (OpenAI, Groq, OpenRouter via base_url)
        deepgram.py elevenlabs.py mistral.py xai.py gemini.py
    runtimes.py     pinned downloadable runtimes (data/runtimes.json): platform/CPU selection, install paths
    gpu.py          GPU detection: CUDA (nvidia-smi) / Vulkan probe, cached
    models/
      catalog.py    load + merge bundled & user catalogs, schema validation, blurbs
      downloader.py queue, progress, Range resume, sha256 verify, unpack, multi-file
      registry.py   installed models, storage paths (XDG data dir)
      controller.py QML-facing Models view: curated list, download/remove, GPU status
    hotkeys/
      base.py       HotkeyBackend base + capability flags (toggle/ptt/double-tap)
      manager.py    probe ladder, runs the best backend, statuses for the UI
      macos.py      Quartz listen-only event tap: double-Control + fallback combo
      portal.py     XDG GlobalShortcuts (D-Bus)
      evdev.py      raw-device backend: double-tap (purity-checked), bare-modifier PTT
      x11.py        pynput grab
    delivery.py      one raw transcript → optional local proofread → final text
    inject/
      base.py       ladder orchestration, probes, fallback + upward recovery
      backends.py   ydotool, IBus (VM bring-up), wtype, xdotool, clipboard rungs
      macos.py      isolated Accessibility preflight, target check and Command+V post
      router.py     output modes: type / clipboard / both / in-app
    proofread/
      base.py       ProofreadProvider ABC, levels (grammar, intuitive), prompt assembly
      ollama.py     OllamaProofreader (local) + OllamaCloudProofreader (zero-retention cloud)
      openrouter.py  openai.py  anthropic.py
      prompts/      level × language prompt templates (en, sv)
    usage/
      tracker.py    SQLite events: ts, provider, model, audio_ms, tokens_in/out, cost_uusd
      pricing.py    bundled pricing.json + user override, µUSD math
      currency.py   frankfurter.dev primary, open.er-api.com fallback, daily cache
  host/             host mode (D14; optional `[host]` extra: starlette + uvicorn)
    server.py       Starlette app factory (create_app) + HostServer (uvicorn thread, loopback)
    backend.py      requests → EngineManager (Priority.REMOTE), language → model mapping
    models.py       suggest_host_models: hardware-aware model suggestion per language
    proofread.py    async wrapper over the core proofread providers (no Qt controller)
                    (provider from `host_proofread_provider`: auto | ollama_cloud | local)
    controller.py   HostController: in-app server lifecycle, status, token and pairing slots
    setup.py        HostSetupController: model picker, Tailscale, background service (B5)
    tailscale.py    `tailscale serve` publish/unpublish and name lookup (Qt-free, injectable)
    pairing.py      `viska-voice://pair?...` link and QR code (segno)
    local_service.py  detect the host service of this machine (health probe, cached)
    audio.py        PCM16 frames and ffmpeg upload decoding
  ui/               QML
    Main.qml        window: dictation workspace, engine/model selector, status chips
    views/          DictationView, ModelsView, UsageView, SettingsView, OnboardingWizard
    theme/          dark/light palettes, system detection
  data/
    models.json     pinned model catalog
    pricing.json    cloud price snapshot (user-editable)
    sounds/         start / stop / error cues
    i18n/           viska_en.ts, viska_sv.ts (.qm compiled on demand, not committed)
```

## Dictation flow

```
hotkey/tray/button → AudioRecorder start → level meter + VAD
  → stop (release / double-tap / silence / button)
  → STTEngine.transcribe (partials → UI ghost text where engine supports it)
  → finalization: optional local auto-proofread → one effective final text
  → editor + OutputRouter + history + notification (each exactly once)
  → UsageTracker.record (if enabled)  → notification + sound
```

## Host mode

Three ways to run the host, all on the same `HostServer` (loopback, plus the opt-in local-network listener, D14):

- **In the app**: `ViskaShell` owns a `HostController` (context property `hostController`:
  `running`, `url`, `lastError`, `loadedModels`, `requests`, `errors`). It starts and stops the
  server when `host_enabled` changes and sits on the GUI's own `EngineManager`, so dictation and
  remote requests share the loaded models.
- **Headless**: `viska --host [--port N]` builds only a `QCoreApplication`, the settings, an
  `EngineManager` and the server (no window, no display, no cue player). It ignores
  `host_enabled` (never persisted), exits 1 if the port already answers `/health`, and shuts
  down cleanly on SIGINT/SIGTERM.
- **As a service**: `host/service.py` installs `packaging/linux/viska-host.service`
  (`systemd --user`; `loginctl enable-linger` keeps it running without a login) or
  `packaging/macos/se.idealvision.viska.host.plist` (launchd agent) around `viska --host`.
  Set `VISKA_HOST_TOKEN` (for example through `EnvironmentFile=`) when the service cannot
  reach the keyring.
  Linux systemd uses a private token-only `~/.config/viska/host.env` (written from the GUI);
  API keys remain exclusively in the keyring. Launchd does not consume that file. Host
  keyring reads are guarded by a single daemon worker and never unlock a collection; GPU
  and IO work use separate bounded executors. systemd receives a heartbeat from the
  responsive host loop and restarts a stalled server via its watchdog.

The settings page ("Host mode – share GPU", `hostDialog` in Main.qml, B5) is driven by
`hostController` and `hostSetup`. When the background service already answers `/health` with this
version on the port, the in-app host does not start a second server (`externalService`). While
that service is healthy and accepts the keyring token, the GUI's own Whisper dictation
(`engine == "local"`, `use_local_host_service`, default on) is routed to it over loopback instead
of loading a second model copy (`LocalHostDetector`, cached 30 s); a failing host falls back to
the local model without a notice.

Expose the port on the tailnet with `tailscale serve --bg 8765`; the protocol is in
docs/HOST_PROTOCOL.md.

## Platform matrix

Three gestures exist everywhere: **toggle** (start/stop, follows the
auto-proofread switch), **toggle-alt** (start/stop with the opposite
proofread choice — Shift held through the toggle double-tap, or a
Ctrl+Alt+Shift+D-style combo) and **language** (cycle dictation language —
double-tap the RIGHT modifier, or a Ctrl+Alt+Shift+L-style combo). The
choice made when a recording starts applies for that whole recording.

| Environment | Hotkeys | Injection |
|---|---|---|
| KDE Plasma 6 Wayland (reference) | Portal GlobalShortcuts (toggle + toggle-alt + language + PTT); evdev opt-in for double-tap/bare-modifier (left double-tap toggles, right double-tap switches language) | ydotool → IBus commit → clipboard (wtype unsupported by KWin) |
| KDE Plasma X11 | pynput (all three combos; toggle-alt matched exactly so it never gets swallowed by the plain toggle combo) | xdotool → clipboard |
| GNOME 48+ Wayland | Portal (known flaky → also offer CLI fallback) | ydotool → IBus → clipboard |
| GNOME < 48 Wayland | System custom shortcut → `viska --toggle` (D-Bus) | ydotool → IBus → clipboard |
| wlroots (Sway/Hyprland/Niri) | Compositor bind → CLI; portal where present | wtype → ydotool → clipboard |
| macOS | Quartz listen-only event tap: double-Command (Shift held → alt), double-right-Command (language), plus configurable toggle/alt/language combos | Clipboard by default; opt-in Accessibility paste into the captured external target |
| Windows | `RegisterHotKey` for all three combos (one id each — one failing to register never blocks the others); double-tap gestures via an opt-in `WH_KEYBOARD_LL` hook behind its own consent screen (same keylogging-equivalent capability as Linux evdev) — combos keep working if the hook can't install | Clipboard by default; opt-in `SendInput` Ctrl+V paste into the captured external target |

## Model catalog schema

```jsonc
{
  "version": 1,
  "models": [
    {
      "id": "kb-whisper-small-ggml-q5",
      "name": "KB-Whisper Small (svenska)",
      "engine": "whispercpp",
      "format": "ggml-q5_0",
      "languages": ["sv"],
      "tier": "small",
      "recommended": true,
      "url": "https://huggingface.co/KBLab/kb-whisper-small/resolve/<pinned-commit>/ggml-model-q5_0.bin",
      "sha256": "<pinned at S1-4>",
      "size_bytes": 183500000,
      "license": { "id": "Apache-2.0", "url": "https://huggingface.co/KBLab/kb-whisper-small" }
    }
  ]
}
```

User extensions: a `models.user.json` in the XDG config dir is merged over the bundled
catalog (Speech Note's most-loved power feature, kept deliberately).

An optional `"platforms": ["darwin-arm64", "linux-x86_64", "windows-x86_64"]` limits an entry
to those platform ids (`current_platform()`: `darwin|linux|windows` + `x86_64|arm64`). An
empty or missing list means every platform; `load_catalog()` leaves other entries out without
reporting a problem.

## Cohere engine

`engines/cohere.py` runs Cohere Transcribe 2 (2B and Nano GGUF, Apache-2.0) through
[CrispASR](https://github.com/CrispStrobe/CrispASR) (MIT).

- **Child process, not a library.** `crispasr --server` listens on 127.0.0.1 on a random
  free port with a random per-start API key. The runtime is native code with its own
  ggml/BLAS stack; keeping it out of the Viska process isolates crashes and memory, and an
  upgrade is a download rather than a rebuild. Viska talks to it with one `httpx.Client`
  (`trust_env=False`, so no proxy is ever used for loopback). Audio goes over as an in-memory
  16-bit WAV and is never written to disk; the key and the command line are never logged.
  The server's own output goes to `<runtime dir>/server.log`.
- **Orphan guard.** On macOS and Linux the server is started through a small `/bin/sh`
  wrapper in its own session that polls the Viska pid once a second and stops the server when
  Viska is gone (crash, `kill -9`). On Windows the process joins a Job Object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, which the OS closes with Viska. Normal `unload()`
  sends SIGTERM (Windows: `terminate()`), waits three seconds, then kills.
- **Pinned runtime, downloaded on demand.** `data/runtimes.json` pins CrispASR v0.8.57 per
  platform (URL, sha256, size, executable path inside the archive): Metal on macOS arm64, CPU
  builds on Linux and Windows x86-64 (`requires: ["avx2"]` main build first, then a legacy
  build for CPUs without AVX2; the CPU flags come from `/proc/cpuinfo` or
  `IsProcessorFeaturePresent`). Choosing a Cohere model queues the runtime first; archives
  extract into `<models dir>/runtimes/<pin id>/` with path-traversal protection. The runtime
  is not part of the app bundle and is removed when the last Cohere model is removed. CrispASR
  ships its own `LICENSE` and `THIRD_PARTY_NOTICES.txt` inside the archive.
- **Language gating.** Exactly 14 languages: `ar de el en es fr it ja ko nl pl pt vi zh`. There
  is no language detection (`auto`/`multi` are refused) and no Swedish or Russian, so Cohere
  is never chosen for them: `CatalogModel.supports_language` is False, dictation and meetings
  check it, and the engine itself raises `EngineUnavailable` for anything else. Transcripts are
  always verbatim. There is no vocabulary or prompt support (`initial_prompt` stays empty).
- **Word timestamps.** `Segment.words` carries per-word times. Meetings use them to split a
  segment where the speaker changes (`diarize.assign_speakers_by_words`); Whisper engines
  have no word data and keep the per-segment assignment.

Third-party components used by this engine:

| Component | License | Where it comes from |
|---|---|---|
| CrispASR runtime | MIT | https://github.com/CrispStrobe/CrispASR, downloaded on demand with its own `LICENSE` and `THIRD_PARTY_NOTICES.txt` |
| Cohere Transcribe 2 GGUF (2B, Nano) | Apache-2.0 | https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF and `-nano-GGUF`, downloaded on demand |

## D-Bus interface (sketch, modeled on org.mkiol.Speech)

```
service se.idealvision.viska  path /se/idealvision/viska
  methods: StartListening(mode: s)  StopListening()  Toggle()
           TranscribeFile(path: s) → task: s   Cancel(task: s)
  signals: StateChanged(state: s)        # idle|listening|transcribing|error
           PartialText(text: s)  FinalText(text: s)
           TaskProgress(task: s, fraction: d)
  props:   CurrentModel (rw)  AvailableModels (r)  State (r)
```

## Error & status philosophy

Every platform backend reports one of `ready | degraded | unavailable(reason, fix_hint)`.
The settings page renders this live, with a guided fix per backend (e.g. "ydotoold is not
running — enable it like this…"). The app never crashes because plumbing is missing; it
falls down the ladder and tells the user where it landed.
