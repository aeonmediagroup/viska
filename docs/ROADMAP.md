# Viska roadmap — M0–M5 toward 1.0

Each milestone ships a working increment and bumps the minor version. One commit per stage,
gate (`ruff check . && mypy src && pytest`) before every commit, CHANGELOG entry under
`[Unreleased]`. Linux-only stages are verified on the Kubuntu VM (docs/TESTING.md) before
their box is ticked.

Status: `[ ]` pending · `[x]` done

## M0 — Application skeleton (v0.1.0)

- [x] S0-1 App shell: `viska` entrypoint starts a Qt Quick (QML) main window + system tray
      icon with state menu; single-instance guard (second launch focuses the first).
- [x] S0-2 Settings service: schema'd dataclass persisted as JSON in the XDG config dir
      (`~/.config/viska/config.json`), change signals consumed by QML.
- [x] S0-3 Theming: dark / light / follow-system with a custom palette; picks up the KDE
      color scheme when running under Plasma.
- [x] S0-4 i18n plumbing: QTranslator + `.ts` workflow (English source, complete Swedish),
      auto-select from locale, manual override in settings.
- [x] S0-5 D-Bus service `se.idealvision.viska` (QtDBus) + CLI verbs
      `viska --toggle | --start | --stop | --settings` that talk to the running instance.
      This is also the GNOME-<48 hotkey fallback (bind a system shortcut to the CLI).
      (Bus round-trip rechecked in the M0 VM checklist — macOS has no session bus.)
- [x] S0-6 CI green on hosted runners (ruff, mypy, pytest with `QT_QPA_PLATFORM=offscreen`).
      (Shipped as CI — github.com/aeonmediagroup/viska — with the
      GitHub Actions workflow kept for a future mirror.)

## M1 — Local dictation in-app (v0.2.0)

- [x] S1-1 Audio capture via sounddevice/PortAudio: device picker, 16 kHz mono pipeline with
      resampling, live level-meter signal, "test your microphone" dialog.
- [x] S1-2 VAD: Silero ONNX (optional `[vad]` extra) with amplitude-threshold fallback;
      configurable silence auto-stop.
- [x] S1-3 `STTEngine` ABC + whisper.cpp engine (pywhispercpp): load/unload lifecycle,
      language hint, thread count, non-speech-token filtering.
- [x] S1-4 Model catalog v1 (`src/viska/data/models.json`): KBLab kb-whisper sv tiers
      (GGML q5_0: 30–1081 MB) + multilingual Whisper tiny→large-v3-turbo + distil-large-v3
      (en). Every entry pinned: exact URL, sha256, byte size, license. Schema in
      docs/ARCHITECTURE.md. (Note: distil-large-v3 GGML exists only unquantized, 1.5 GB.)
- [x] S1-5 Download manager: queue with progress + cancel, HTTP Range resume, checksum
      verify, unpack, register as selectable; storage in XDG data dir with override setting.
- [x] S1-6 Dictation workspace UI: record button with state ring, live partial text, editor
      with copy/cut/clear/undo, auto-copy-to-clipboard option, audio cues + notifications.
- [x] S1-7 Onboarding v1: pick UI language → recommend a model from RAM + language
      (kb-whisper-small as Swedish default) → download with progress → first dictation.

## M2 — System-wide dictation (v0.3.0)

- [ ] S2-1 `HotkeyBackend` ABC + XDG portal GlobalShortcuts backend (Activated/Deactivated →
      toggle and push-to-talk) + X11 backend (pynput). Defaults: toggle `Ctrl+Alt+D`,
      PTT `Ctrl+Alt+Space` (portal triggers require a real key).
- [ ] S2-2 evdev backend (opt-in): double-tap modifier (with purity check — abort if another
      key was pressed between taps, fixing VocaLinux's false triggers) and hold-bare-modifier
      PTT. Consent screen, `input`-group setup guide with `sg input` relaunch trick, hotplug
      rescan via pyudev, `SYN_DROPPED` + suspend/resume handling.
- [ ] S2-3 Injection ladder with startup probes, runtime fallback and upward recovery:
      ydotool (daemon probe; clipboard-paste path for non-ASCII) → IBus `commit_text` engine
      (Unicode-correct path on KDE Wayland) → wtype (wlroots) → xdotool (X11) → clipboard +
      notification. Per-backend live status + setup guidance in settings.
- [x] S2-4 Output modes: type into focused window / clipboard only / both / in-app only.
      Terminal awareness note (Ctrl+Shift+V) in docs and notification.
- [x] S2-5 Onboarding v2: hotkey + injection setup checks with a live "try it here" field.
- [ ] S2-6 Full E2E pass on Kubuntu VM, Wayland and X11, per docs/TESTING.md.

## M3 — Cloud STT + cost tracking (v0.4.0)

- [x] S3-1 Cloud engine framework: OpenAI-compatible base class (serves Groq, OpenAI,
      OpenRouter with base-URL swap) + per-provider adapters (Deepgram, ElevenLabs, Mistral,
      xAI, Gemini), timeouts, retries, upload size limits.
- [x] S3-2 Secrets via `keyring` (KWallet / Secret Service / macOS Keychain) + provider
      settings UI with "test connection".
- [x] S3-3 Usage tracker (opt-in): SQLite; audio seconds + tokens per provider/model/day.
      Bundled `pricing.json` (snapshot 2026-06-12, user-editable, "estimates only"
      disclaimer).
- [x] S3-4 Currency: frankfurter.dev primary, open.er-api.com fallback, daily cache, rate
      date always shown; USD / SEK / EUR selector.
- [x] S3-5 Usage dashboard: per provider/model/period, estimated cost in chosen currency.
- [x] S3-6 Local/cloud engine selector in the main UI with an explicit "moln" badge while a
      cloud engine is active.

## M4 — Proofreading (v0.5.0)

- [x] S4-1 `ProofreadProvider` ABC: Ollama (local default, gemma3) + OpenRouter + OpenAI +
      Anthropic.
- [x] S4-2 Three levels with bundled en+sv prompts: **Light** (spelling + punctuation),
      **Standard** (grammar + fluency), **Rewrite** (clarify, fill in intent). Temperature 0,
      minimal-edit instruction, output language = input language.
- [x] S4-3 Diff preview with accept/reject before the editor text is replaced; optional
      auto-proofread-after-dictation per level.
- [x] S4-4 Proofread token usage flows into the usage tracker.
- [x] S4-5 Streaming responses into the preview for latency UX.

## M5 — Packaging & polish → 1.0

- [x] S5-1 faster-whisper as optional second engine (`[ct2]` extra) with pinned Swedish
      KB-Whisper tiny, small, medium and large models plus multilingual Whisper Large V3
      and Large V3 Turbo.
- [x] S5-2 Flatpak manifest (portal-first inside the sandbox; document ydotool socket
      caveat) + deb for Ubuntu/Kubuntu/Debian-family installs. RPM later only if native
      Fedora packaging is still useful after Flatpak. (Flatpak builds versioned and
      latest bundles in `dist/`, installs locally and passes CLI/import smoke checks;
      broader Fedora/GNOME desktop QA remains under S5-4.)
- [x] S5-3 History panel (opt-in, retention setting, purge button).
- [ ] S5-4 GNOME path QA: portal quirks, CLI shortcut fallback documented; Ubuntu GNOME
      Wayland + X11 test pass.
- [ ] S5-5 Accessibility + keyboard navigation pass; sound design polish.
- [ ] S5-6 README screenshots/demo, release checklist, tag v1.0.0. (Checklist authored
      in docs/RELEASE.md; screenshots + tag await the VM pass.)

- [x] S5-7 Curated Models view + GPU support: grouped catalog with plain-language
      blurbs (Swedish specialists first), download/remove with progress, GPU detection;
      NVIDIA via faster-whisper + `[cuda]` extra (auto device, CPU fallback on any CUDA
      failure), AMD/Intel via documented Vulkan source build of whisper.cpp.
      (CUDA runtime pass on real NVIDIA hardware pending — see docs/TESTING.md.)
- [x] S5-8 Language switching: language→model mapping (sv/en UI, generic underneath),
      footer chip + Ctrl+L toggle, tray icon shows SV/EN with state color (visible even
      with the window closed), tray menu switch, notification on blind toggles,
      auto-mapping of freshly downloaded models. (Tray legibility re-check on Plasma VM.)
- [ ] S5-9 Native Debian 12+ and Arch/Omarchy delivery. Clean-container package,
      import and CPU-engine smoke tests are automated; physical Hyprland shortcut,
      microphone and insertion QA remains before Arch support is marked stable.

## M6 — Proofreading everywhere, faster hotkeys (v0.6.0)

- [x] S6-1 Two proofreading modes (Grammar, Intuitive) with an automatic switch, one shared
      level, local/cloud target and injection-safe `<dictation>` framing; prompts follow the
      dictation language. Live-tested against DeepSeek V4.1 Flash.
- [x] S6-2 Ollama Cloud provider (DeepSeek V4.1 Flash default at the time, Kimi K3 since December 2026, `think: false`, ZDR) as the
      recommended cloud path; pricing in `pricing.json`.
- [x] S6-3 Hotkeys: alternate recording (Shift + left double-tap / combo), right-modifier
      double-tap for language, Windows RegisterHotKey per action and opt-in LL hook.
      (Physical Windows and Linux evdev passes pending — docs/TESTING.md.)
- [x] S6-4 Junk text: pause-aligned long-form chunks, edge subtitle filter, cloud edge trim.
      (`scripts/junk_eval.py` benchmark.)
- [x] S6-5 UI: unified toolbar glyphs, palette tokens, relevance-driven Models list,
      five-step introduction, tray/menu proofreading controls.
- [ ] S6-6 Field pass: macOS done by the owner on 2026-09-25 (0.6.0 in daily use); the
      Kubuntu VM and a physical Windows 11 machine are still pending.

## M7 — Host mode

- [x] B1 Shared multi-model EngineManager (leases, priority inference lock, idle unload,
      per-priority interest); the GUI dictation service uses it.
- [x] B2 Host server (WS /v1/dictate, OpenAI-compatible POST, /health, /v1/models);
      `src/viska/host/`, protocol in docs/HOST_PROTOCOL.md, security model D14.
- [x] B2b Per-language host models with GPU-based suggestions (`host/models.py`, VRAM probe
      in `core/gpu.py`).
- [x] B3 Run the host in-app, headless (`viska --host`) and as a user service (systemd unit,
      launchd agent, `host/service.py`).
- [x] B4 Remote GPU client mode ("remote-host" engine with local fallback; D15).
- [x] B5 Host and client UI (host settings page, first-run model picker, token/QR pairing,
      Tailscale publish, background service, loopback routing to the local service; a visual
      pass on real hardware with Tailscale and a phone is still pending)
- [ ] B6 Viska Voice pairing deep link and language follow
- [ ] B7 Retire the standalone viska-remote server

## Next (owner, 2026-12-14)

- [ ] Download a video or audio clip from a link (YouTube and similar) and transcribe it, with the
      same language question as file import. Respect the site's terms; local only.
- [ ] Official Viska mobile apps in the App Store and Google Play, so phones get Viska without
      sideloading an APK.

## Parked (post-1.0)

- XDG RemoteDesktop portal + libei injection backend (the sanctioned path; Plasma ≥ 6.1).
- sherpa-onnx engine for NVIDIA Nemotron-3.5-ASR-streaming-0.6b (38 language-locales incl. sv,
  native punctuation, auto-detect, streaming). Verified feasible 2026-06-17 — see
  docs/NEMOTRON_PLAN.md and docs/RESEARCH.md §4. Replaces the older Parakeet-tdt-0.6b-v3 idea
  (Nemotron-3.5 is its successor, 38 langs vs 25).
- Voice commands ("ny rad", "punkt", app control).
- macOS port: separate hotkey (Quartz event tap) + injection (CGEvent/paste) backends.
- Streaming-first engines (Vosk/Moonshine) if real-time partials become a priority.
