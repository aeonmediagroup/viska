# Changelog

All notable changes to Viska are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.9.8] - 2026-12-14

### Added

- Importing an audio or video file asks which language it is in.
- After a proofread dictation, Show original swaps it in the editor for the text as you dictated it, and back. History keeps that original too, to compare or insert.

### Changed

- The About dialog calls Viska a beta until 1.0.

### Fixed

- A transcription that never finishes now stops after a time limit and keeps the recording,
  instead of waiting forever.
- The Test button for a cloud API key shows that it is testing and then the result.
- Voice detection no longer uses onnxruntime's KleidiAI kernels, whose SME path could crash Viska on Apple M4 Macs.

## [0.9.7] - 2026-12-14

### Added

- Choose a fixed OpenRouter provider, for example River (Finland and Iceland) or Nebius (the
  Netherlands), for steadier response times; zero data retention still applies.

### Changed

- Kimi K3 is the default OpenRouter model.
- OpenRouter requests switch reasoning off, so proofreading answers in about a second and
  is not cut off.

## [0.9.6] - 2026-12-13

### Added

- A "Support the developer" item in the tray menu and a line in About lead to
  getviska.app/about/#support. Viska never shows donation pop-ups.

### Changed

- Kimi K3 on Ollama Cloud is the new recommended proofreading model, and installations that
  used the previous default (DeepSeek V4.1 Flash) switch to it automatically. Intuitive
  proofreading has a new prompt that rebuilds stilted spoken sentences more reliably.
- OpenRouter is only used through providers with zero data retention.
- Settings link to a new guide at getviska.app/proofreading/ on cloud accounts, API keys,
  costs and the recommended models.
- Intuitive proofreading rebuilds stilted spoken sentences into plain written ones,
  drops padding words such as "ju", "då" and "basically", and no longer joins clauses
  with dashes. Hesitation dots that slip through are turned into real punctuation.

### Fixed

- Tab from "Heard as" in a new replacement now moves on to "Write as" instead of
  adding a duplicate row.
- Settings scroll about three lines per mouse-wheel notch instead of a few pixels.
- Proofreading with Ollama Cloud now retries once and gives up after 30 seconds of silence
  instead of 120, and a timeout no longer tells you to check your API key.

## [0.9.5] - 2026-12-13

### Added

- **Viska in German, Spanish, French and Brazilian Portuguese.** The whole interface is
  translated, alongside English and Swedish, and follows the system language (de-AT → German,
  fr-CA → French, pt-PT → Brazilian Portuguese). Choose it in Settings or on the first page of
  the introduction, where choosing a language also picks it as the first dictation language.
  Portuguese joins the dictation languages offered in the introduction. A shared glossary
  (`docs/i18n/GLOSSARY.md`) keeps the terms consistent; the Command key follows Apple's own
  name in each language.

### Fixed

- **Spoken commands follow the language you dictate in.** Spoken punctuation ("new line",
  "ny rad") and the send word ("send", "skicka") used the proofreading prompt language, so
  German dictation got English commands and a final "send" could press Enter. They now follow
  the dictation language frozen when the recording starts; only Swedish and English have
  commands, and any other language leaves the text untouched and never sends.
- **The introduction suggests a model for every language you choose.** Swedish first keeps
  KB-Whisper; another language first, or automatic detection, gets a multilingual model, and
  Cohere Transcribe 2 only when it covers every chosen language.
- **Updated translations always take effect.** A packaged app uses the translations it ships
  with and never an older compiled copy from the user cache; when running from source the
  cache is tied to the translation files' content.
- **Model descriptions switch language immediately** when you change the interface language.

## [0.9.4] - 2026-12-12

### Changed

- Click the globe, language name or arrows to cycle through your available dictation
  languages in the same order as the keyboard shortcut.
- While recording, the tray icon becomes a rounded raspberry square with a pulsing
  white dot. The language stays visible and the dot never disappears.
- Speech model selection follows the same visual style as Settings. Green is reserved
  for status indicators.

### Fixed

- Linux packages refresh the launcher icon after an upgrade. Panels that show the
  window icon can also indicate when the microphone is live.

## [0.9.3] - 2026-12-12

### Changed

- **Anslag.** The new orange microphone button shows the input level as you speak.
  Switch between dictation and meetings in the toolbar. History, settings and the
  menu stay within reach in both the light and dark themes. The app icon now matches
  Viska Voice, Viska Brev and Viska Server.

### Added

- **Transcribe video files.** The import dialog, the drop target and meetings accept `mp4`,
  `m4v`, `mov`, `mkv`, `avi`, `wmv`, `mpg`, `mpeg`, `mts`, `m2ts` and `3gp` (and `webm`, as
  before). Only the sound is decoded (`-vn -sn -dn`), and a file without a sound track is
  reported as "This file has no sound to transcribe." instead of an FFmpeg message. The
  decoding time limit is 30 minutes, for long films. Meetings through a Viska Server upload
  the sound, not the film: films, and any file above 256 MB, are first reduced locally to mono
  16 kHz FLAC in a temporary file that is removed afterwards, also when the meeting fails or is
  cancelled.
- **Seven more dictation languages: Portuguese, Dutch, Polish, Greek, Arabic, Korean and
  Vietnamese.** They are the Cohere Transcribe 2 languages that 0.9.2 offered models for but
  did not let you choose. They can be added to the language rotation and chosen for meetings,
  and work with Cohere Transcribe 2 or any multilingual Whisper model, locally or on a Remote
  GPU host that serves them. Viska now has 16 dictation languages and automatic detection.

### Fixed

- **Proofreading no longer leaves "…" thought breaks.** The Intuitive prompts kept three dots
  at the very end of a dictation ("Vi får väl se..."), and Grammar kept every pause mark that
  speech recognition wrote. Both modes now end with ordinary punctuation and never show a
  thought break, in Swedish and English. Grammar also drops a clearly abandoned start and keeps
  the speaker's new wording, while still keeping filler words and spoken style. Measured with
  DeepSeek V4.1 Flash, three runs per case: Intuitive went from 43 leftover pause marks in 174
  Swedish answers to none, with no lost facts; Grammar from 12 in 15 to none. Intentional dots
  in quotations and code stay.
- **Remote GPU text arrives exactly as the host sent it.** Over HTTP, the host's finished text
  went through the cleanup meant for raw speech recognition, which removed everything in
  parentheses or square brackets and joined all lines: "(rum 3)" disappeared and a proofread
  email lost its paragraphs. WebSocket was not affected.
- **A cut-off proofreading answer no longer replaces your text.** A streamed answer is accepted
  only when the provider ended it properly; an answer stopped by the length limit, a dropped
  connection or an error event now fails, and the dictated text is used instead (Ollama,
  OpenAI-compatible providers and Anthropic).
- **Replacements apply once.** A rule whose result contains its own word ("Viska" → "Viska AB")
  became "Viska AB AB", because replacements run both before and after proofreading. A rule
  could also stop delivery with an error on letters such as the Turkish İ.
- **A meeting transcript keeps its own file name.** Choosing the next file before saving the
  finished transcript gave the transcript the new file's name and Markdown heading.
- **A failed save is shown in the meeting window**, and a transcript is written atomically, so
  an existing file is never left half-written. An earlier "Saved:" line no longer stands next to
  the failure.
- **Meetings respect the subtitle-phrase filter setting**, and the filter only cleans the very
  start and end of the recording. It used to run at every internal one-minute boundary, even
  when switched off, and could remove real speech there.
- **Post-processing commands deliver in order.** With your own command after proofreading, a
  fast second dictation could be typed before a slower first one.
- **The meeting language chooses the speech model.** A meeting used the model of the dictation
  language, so choosing German in the meeting window with Swedish as the dictation language
  transcribed the German sound with KB-Whisper. The meeting now picks the model for its own
  language (the language's assigned model, else the best installed model that supports it) and,
  for automatic language detection, a multilingual Whisper model whenever one is installed (a
  Cohere or one-language model cannot detect the language). A Cohere model whose runtime is
  missing is never chosen. Texts about importing now say "audio or video file".

### Changed

- **The macOS app carries its own FFmpeg.** `Viska.app` now includes a static, LGPL-only
  FFmpeg 9.0.2 (Apple Silicon) with just the decoders, demuxers and encoders Viska needs, so
  importing and exporting audio no longer requires Homebrew. Build it with
  `packaging/macos/build_ffmpeg.sh` before `build_app.py`; the licence notice and source
  references are bundled next to it. An FFmpeg on `PATH` or from Homebrew is still used when
  running from source.

## [0.9.2] - 2026-12-08

### Added

- **Cohere Transcribe 2 (2B and Nano).** Two new local speech models for English, French,
  German, Spanish, Italian, Portuguese, Dutch, Polish, Greek, Arabic, Chinese, Japanese,
  Korean and Vietnamese, offered on macOS (Apple Silicon), Linux and Windows (64-bit Intel/AMD).
  They run through a pinned CrispASR runtime that is downloaded on demand (after the model's
  own download) and started as a separate local process, never inside Viska. Meetings use the
  word timestamps to split speech exactly where the speaker changes. Cohere has no vocabulary
  support and no Swedish, and is never used for automatic language detection; Swedish keeps
  KB-Whisper. English-language onboarding now recommends a Cohere model by RAM and CPU.
  `models.json` entries gain an optional `platforms` list, and `data/runtimes.json` pins the
  runtime archives.

- **Import asks what to make of an audio file.** Importing (or dropping a file on the window)
  opens a choice: insert the words in the editor, as before, or create a meeting transcript
  with its language and "Tell speakers apart". The last choice is remembered, and an unsaved
  meeting transcript is never replaced without asking. `DictationService.chooseAudioFile()`
  picks the file without starting anything.

- **Stop a long transcription from the record button.** While a transcription runs, the record
  button turns into a stop button after 1.5 s (so a hurried double-click does not cancel), with
  a stop square in the spinner and the tooltip "Cancel transcription (Esc)"; Escape does the
  same.

- **The meeting window reads like a document.** The transcript is titled with the file name and
  shows each turn as a time and a coloured "Person 2" line above what was said, in colours that
  read on both themes. The window has a language choice, shows "Cancelling…" while a cancel
  completes, highlights Save while the transcript is unsaved, and saves as Markdown.

- **Cancel a transcription in progress.** `DictationService.cancelTranscription()` abandons a
  transcription that is running after a recording or a file import: the interface goes idle at
  once, nothing is typed, no error is shown, and the audio decoding, the next long-form piece
  and any local fallback after a failing host are skipped. A new job may start immediately, and
  a late result of the old one is discarded. `canCancelTranscription` tells the interface when
  the button should be shown.

- **Choose the language of a meeting.** `MeetingService.start()` takes a fourth argument, the
  language (an empty string keeps following the dictation language), used both locally and
  against a Viska Server. `languageOptions()` lists "Same as dictation" followed by the
  languages with an installed local model, or, with Remote GPU, the ones the host serves.

- **Meeting transcripts as documents.** A transcript can now be saved as Markdown (`.md`, also
  `viska meeting --format md`): a heading with the file name, then a bold time and speaker line
  per turn. `MeetingService.turns` lists the turns for the interface: `start`, `startSeconds`,
  `speaker`, `label` and `text` (speaker 0 and an empty label when speakers were not identified).

- **Know when a meeting transcript is unsaved.** `MeetingService.unsaved` is true from the
  moment a transcript is ready until it has been saved or copied, and is cleared when a new
  transcription starts, so the interface can ask before the result is replaced.

### Changed

- **Shorter, stricter intuitive proofreading prompt.** The Swedish and English intuitive
  prompts are rewritten at less than half their former length (about 3,400 characters
  instead of 7,700). Measured on 37 Swedish test dictations with DeepSeek V4.1 Flash, three
  runs each: false starts are removed as often as before, control sentences that must stay
  untouched now always do (21 of 21, was 16), dictated instructions for another AI assistant
  ("write an email to Stina saying I'll be late") are kept as instructions instead of being
  carried out (none carried out, was 10 of 21 with the 0.9.1 prompt), and paragraphs,
  numbers and addresses are formatted as before. A copy of the prompt also fits the
  4,000-character limit of older hosts.

- **Meeting cancel is honest about when it has stopped.** Cancelling a meeting transcription now
  shows "Cancelling…" until the worker has really stopped, and only then "cancelled". The new
  `busy` property is true from start until the worker has finished, so the dialog can keep
  "Start" disabled in between.

- **Meeting speakers are "Person 1", "Person 2".** Meeting transcripts label speakers "Person"
  instead of "Speaker" and number them in the order they first say something, so the first
  speaker you read is always Person 1, also when the diarizer first heard someone in a stretch
  without words. This applies to local and Viska Server results and to every export format.

- **Readable meeting transcripts and short subtitles.** The text format (and "Copy") now has one
  block per speaker turn, `00:12:34 · Person 2` followed by the words, instead of one line per
  fragment. The same speaker is no longer joined across a pause longer than 8 seconds. SRT and
  WebVTT files are built from the individual segments and cut into cues of at most 84 characters
  and 6 seconds, at sentence ends first, then commas, then spaces, with the speaker label at the
  start of every cue.

### Fixed

- **A dropped link hung the progressive Remote GPU connection for minutes.** The websocket to
  the host was opened with the 750-second result timeout, which also applied to the
  connection and the TLS handshake. It now connects with a 5-second timeout and switches to
  the long result timeout once the socket is open.

- **A failed progressive stream skipped the Remote GPU HTTP reserve.** When the websocket
  failed mid-recording, the 60-second backoff was set before the ordinary HTTP upload had
  been tried, so the recording went straight to the local model although the host was
  reachable. The backoff is now set only if the HTTP upload fails too.

- **The host opened a new connection for almost every proofread.** The host kept its
  proofreading provider only while the per-call deadline stayed the same, and that deadline
  depends on the text length, so nearly every proofread closed the provider and made a new
  TCP+TLS connection to Ollama. The provider is now kept until the provider, model or key
  changes; the deadline is still enforced on every call.

- **A host that had just closed an idle connection looked unreachable.** The host closed idle
  keep-alive connections after 5 seconds, and the next request on such a pooled connection
  failed at once with "server disconnected", which counted as "unreachable" and switched
  Remote GPU off for a minute. The host now keeps idle connections for 30 seconds, and the
  client retries a request once on a fresh connection when the pooled one fails before any
  answer. Timeouts and HTTP errors are not retried.

- **A long custom proofreading prompt no longer breaks Remote GPU dictation.** The host
  protocol limited a client prompt to 4,000 characters and answered anything longer with
  `bad_request`, so with a longer custom prompt every dictation to a host failed and fell back
  to the local model, which made dictation slower without saying why. The built-in host now
  accepts prompts of up to 16,000 characters and advertises the limit as `max_prompt_chars` in
  `/health`. Viska no longer sends a prompt that is longer than the host's limit (4,000 for a
  host that does not advertise one); the host then proofreads with its own prompt.

- **Model cards and scroll bars.** A model's description wraps instead of being cut off with
  "…", and a scroll bar is no longer drawn at full height when everything already fits. Cohere
  cards show the runtime they use (Apple Metal on Apple Silicon, otherwise the CPU).

## [0.9.1] - 2026-11-26

### Fixed

- **The local network with the host as a background service.** When the host runs as a
  background service, "Show pairing code" and "Copy pairing link" stayed greyed out, because
  the window only looked at a listener of its own, and switching the local network on did not
  restart the service, which reads the setting when it starts. The window now asks the
  service's own listener whether it presents this computer's certificate, restarts the service
  when the local network is switched on or off or its port changes, and never takes over the
  host port while the service restarts. "Switch on host mode" is shown when the local network
  is on but host mode is not.

## [0.9.0] - 2026-11-26

Released for macOS, Windows, Debian/Ubuntu and Arch. Also brings the 0.8.2 fixes to macOS
and Windows.

### Added

- **Reach your Viska host on the local network, without Tailscale.** In host mode a new
  option (off by default) also serves the host on your own network over HTTPS, on port 8766.
  The host creates its own certificate, and the pairing link and QR code carry a pin of it, so
  Remote GPU on another computer connects to exactly that host and to nothing else; the
  certificate is checked before the token is sent. Only computers on private addresses are
  served, and "Renew certificate" cancels every local-network pairing. A host that no longer
  matches its pin, or that does not answer on the network, gets its own message instead of a
  silent fallback. Tailscale and Caddy keep working as before. Needs `cryptography` (part of
  the `host` extra). macOS asks once for permission to use the local network.

## [0.8.2] - 2026-11-16

Released for Debian/Ubuntu and Arch; macOS and Windows stay at 0.8.1.

### Fixed

- **Transcribe while speaking now works on a computer that runs the Viska host service.** Its
  own dictation goes to the local host service (so that only one model copy is loaded), and on
  that route the transcription only started when you stopped. The audio now streams to the
  service while you speak: on 110 seconds of Swedish with KB-Whisper Medium on a Mac, the wait
  after stop went from 6.8 seconds to 0.2 seconds. If the stream fails, the dictation is
  transcribed as before.

## [0.8.1] - 2026-11-14

Meetings with speakers, rewriting selected text, dictating and translating, and text that
arrives sooner because Viska transcribes while you speak.

### Added

- **Meetings and interviews with speakers.** Menu → "Meeting or interview…" transcribes a
  recording and labels who speaks ("Speaker 1: …"), detecting the speakers automatically. The
  transcript can be copied or saved as text with timestamps, SRT or WebVTT. It runs locally
  (sherpa-onnx speaker diarization on the CPU; the speaker models are downloaded the first
  time) or, with a Viska Server as Remote GPU, on the server. Dictation keeps working
  meanwhile and goes first. Also on the command line:
  `viska meeting FILE [--no-speakers] [--format txt|srt|vtt] [-o OUT]`.

- **Rewrite selection.** Select text in another app, press the new shortcut (Settings → Hotkeys),
  say what to do, such as "make it shorter" or "more polite", and press it again. The model
  chosen under Proofreading rewrites the text and Viska pastes it over the selection. If the
  model is unavailable or fails, nothing is pasted. On macOS and Windows Viska copies the
  selection; on Linux it reads the primary selection and never sends Ctrl+C, which would stop a
  program in a terminal (Wayland needs wl-clipboard). Also in the tray menu and as
  `viska --command`.
- **App modes.** Proofreading can follow the app you dictate in: Chat keeps it short and
  without greetings, Email writes complete sentences and paragraphs, Notes keeps it brief,
  No proofreading leaves terminals and code editors alone, and Own prompt uses your own
  instruction. Viska looks at the active app when recording starts (bundle ID on macOS, program
  name on Windows; window class on X11, Hyprland, Sway and KDE Plasma Wayland). Add apps under
  Settings → Proofreading → App modes, including with one click for the app you last dictated
  in. With a Remote GPU that proofreads on the host, the app's style is sent to the host.
- **Say "send" to press Enter.** With the new switch under Settings → Words and punctuation on, ending a
  dictation with "send" (or "skicka" when dictating Swedish) removes the word, types the text
  into the other app and then presses Enter, for example to send a chat message. Off by default,
  and never when the text only reaches the clipboard or Viska's own editor.
- **Dictate and translate.** A new, optional action records as usual and then writes the
  text in another language (English by default; twelve languages to choose from under
  Settings → Hotkeys). Bind a shortcut there, use "Dictate and translate" in the tray menu,
  or run `viska --translate`. The translation is done by the model you already use for
  proofreading and replaces proofreading for that recording. With Remote GPU and
  proofreading on the host, the host translates; if it cannot (or does not accept the
  client's prompt), Viska translates on this computer instead. If no model is available
  the original text is delivered and Viska says so.
- **Searchable history.** The history window has a search field that filters dictations
  as you type (case-insensitive, including Swedish letters; `%` and `_` are matched
  literally). The search is cleared when the window closes.
- **Record shortcuts instead of typing them.** Settings → Hotkeys shows each shortcut
  readably ("Ctrl + Alt + D", "⌘⇧D") with a Record button: press the keys and Viska writes
  the combination in its own format. Esc cancels; a key without a modifier (except F1–F24)
  or a combination already used by another Viska shortcut is refused with an explanation.
  The text field is still available behind "Type it instead". While a shortcut is being
  recorded the global shortcuts do nothing, so pressing one that is already bound cannot
  start a dictation.
- Function keys (F1–F24; F1–F20 on macOS) and the arrow keys can be used in global
  shortcuts on Windows and macOS, and a lone function key works as a shortcut there too.
  The portal shortcut request names these keys the way XKB expects ("F5", "Up").

### Changed

- **Proofreading handles false starts.** When you start a sentence, break off ("…") and
  rephrase, the intuitive prompt keeps only the wording you settled on instead of gluing the
  abandoned start onto it, and it handles self-corrections ("two, no, three days") and
  fillers more reliably while keeping a deliberate trailing ellipsis. Measured on 41 Swedish
  and English cases with DeepSeek V4.1 Flash, three runs each: correct in all runs for 40
  cases instead of 29.
- **Transcribe while speaking is on by default**, also for existing settings (once) and when
  this machine serves other devices as a host. Viska transcribes each pause-cut piece while
  you talk, so only the last few seconds remain after you stop. Measured on Swedish FLEURS
  recordings of about two minutes with KB-Whisper Small on the CPU: about one second of
  waiting after stop instead of six, and fewer word errors (8.4 % instead of 10.8 %),
  because Whisper no longer loses its place in long passages. It can be turned off in
  the settings. The final piece now updates the live preview too.
- When the transcribe-while-speaking stream to a Remote GPU host fails, the notice about
  using the local model keeps the reason and hint ("Is Tailscale connected?").

- Viska now requires only PySide6-Essentials, saving roughly 160 MB on Linux installs.
  Cues use system players on Linux, afplay on macOS and winsound on Windows, with
  sounddevice as a fallback on every platform.

- **Pasting on Wayland without the input group.** The Debian/Ubuntu and Arch packages ship a
  udev rule that lets the signed-in user create a virtual keyboard (`/dev/uinput`) for ydotool,
  applied at install without a new login. It replaces the advice to join the `input` group,
  which also let programs read the keyboard. The setup guide shows the same rule for other
  installs, and ydotool's service is still started with one button.
- Proofreading models get more room for their answer, so a translation into a wordier language
  is not cut short.
- A Viska host only advertises that it accepts the client's proofreading prompt when
  "allow client prompt" is on, and the client notices when a host used its own prompt.

### Fixed

- Dialog buttons ("Close", "OK") follow Viska's language instead of the system's, also
  after switching language while Viska runs.
- Linux: wtype, ydotool and xdotool wait (up to one second) until Ctrl, Alt, Shift and
  Super are released before typing or pasting, so text typed right after hold-to-talk is
  no longer read as shortcuts by the target app. This only happens when you have allowed
  Viska to read the keyboard (the opt-in evdev consent, which now says so); otherwise
  delivery is unchanged.
- The history window's retention controls wrap under the switch in narrow windows instead
  of running past the edge.
- Fewer invented closing lines such as "Uppdrag granskning" after the last sentence:
  - With transcribe-while-speaking on, every piece and the final tail are trimmed to the
    speech they hold, and a piece with no speech is skipped instead of being sent to
    Whisper with the earlier text as prompt. That combination made the model fill the
    silence before the stop key with subtitle and outro lines.
  - The subtitle filter also removes such a line when Whisper glues it onto real text as
    the first or last sentence, and an empty `<|nospeech|>` segment at the edge no longer
    shields a line behind it. "Uppdrag granskning" and bare subtitle web addresses
    (www.sdimedia.se, www.svt.se) are on the list.
  - The log always names the voice detector used for edge trimming, so a missing Silero
    model shows up.

## [0.8.0] - 2026-11-12

A shorter way to the first dictation, and words written your way.

### Added

- **Replacements and names.** Settings → Words and punctuation: words Viska should always
  write your way, and a list of names and terms that the local speech model and the
  proofreader get so that they are spelled right more often.
- **Spoken punctuation** (optional, Swedish and English): "new line", "new paragraph",
  "question mark", "comma" and so on work without proofreading. "Period" counts at the end
  of what you say or before a new line.
- **Pause music and video while recording** (optional, Linux, MPRIS players).
- **Command line and status bar integration.** `viska --cancel` discards a recording and
  `viska --status` prints the state as JSON. On Linux a content-free status file under
  `$XDG_RUNTIME_DIR/viska/` can feed Waybar; see `docs/INTEGRATIONS.md`, which also shows
  hold-to-talk bindings for Hyprland. An experimental Omarchy adapter is in
  `packaging/omarchy`.
- An optional command that post-processes the finished text (Settings → Words and
  punctuation → Advanced).
- A shared permission list (microphone, shortcut, typing into other apps and, on Linux,
  double-tap) with one action per row. It re-checks itself, and it opens from the main
  menu as System-wide dictation.
- "Download a model" next to the missing-model error.

### Changed

- **The introduction has three steps:** language, permissions and a real test dictation.
  The recommended speech model starts downloading on the first page. Proofreading is a
  link on the last page. Granting Accessibility on macOS during the introduction turns on
  automatic paste.
- **Local proofreading is faster and uses Gemma 4.** Viska asks a local Ollama model not to
  reason first, which took 4 to 15 seconds per dictation with Gemma 4, and picks the best
  installed model (`gemma4:e4b` first) when none is set.
- The GPU speech model is recommended only when the CUDA runtime is verified; a visible
  `nvidia-smi` alone now leads to the model that runs on the CPU.
- Host mode tells clients its audio length limit, as Viska Server does.
- Help shows the shortcuts you have configured. Technical backend status is folded under
  "Technical details" with translated status words. Swedish uses "kortkommando" throughout.

### Fixed

- The record button can be reached with Tab, started with Space or Enter, and is announced
  as a button by screen readers.
- System-wide dictation and Help scroll in small windows instead of cutting off buttons.
- Linux had two double-tap switches with different names; both now share one consent
  screen.

### Not yet verified

- The Linux and Windows parts of the new introduction and permission list were built on
  macOS and have not been run on a real Kubuntu or Windows desktop.

## [0.7.8] - 2026-11-11

Robustness round after a full review of the suite.

### Fixed

- Longer recordings now get enough time for host proofreading, and timed-out streams
  release their workers. Earlier Remote GPU users keep their local proofreading choice.
- Progressive dictation respects host backoff, includes audio captured at stop, and
  finishes normally after a language change or a late WebSocket connection.
- Text that was still being proofread when Viska quits is copied to the clipboard instead
  of being discarded. Token errors now explain how to update the Remote GPU token.
- A stored key or token is no longer reported as missing when two keyring reads happen
  at the same time, which could open the Remote GPU dialog for no reason.
- Rotating a host token restarts an installed Linux background service.

### Changed

- Remote GPU requests allow time for transcription and up to two minutes of proofreading.

### Security

- Keyring failures no longer create replacement host tokens, and GUI key reads have
  bounded waits. Loopback hosts prove they know the token before it is sent.

## [0.7.7] - 2026-11-03

One proofreading switch with a Remote GPU.

### Changed

- Remote GPU: "Proofread automatically" now decides whether recordings are proofread, and
  the host does the work by default. Recordings are no longer proofread a second time on
  this computer, and a missing local API key no longer shows an error. The second
  recording hotkey also applies to the host. Settings → Proofreading → Where can choose
  this computer instead. Earlier users of the host's proofreading keep it.
- The Remote GPU dialog shows whether the host can proofread, and why not, in plain
  language, with a shortcut to the proofreading settings.
- The host token is stored per host address; an existing token moves to the current
  address.

### Fixed

- When the host could not proofread a recording, Viska now says so instead of inserting
  the raw text silently.
- An address with an unsupported scheme is reported instead of being dropped silently.
- The Engine box follows engine changes made elsewhere.

## [0.7.6] - 2026-10-26

Add the languages your Viska host serves in one click.

### Added

- Remote GPU: the Models window lists the languages the host serves that are not in your
  language rotation yet, each with an "Add to rotation" button.

### Fixed

- The "In language rotation" box follows the language picked in the list again; after a
  click it could show the previous language's state, so the change looked unsaved.
- With a Remote GPU, the Models window explains that the host chooses the model for each
  language instead of offering only this computer's models.

## [0.7.5] - 2026-10-26

Double-tap Ctrl works again on KDE Plasma.

### Fixed

- Linux: double-tap Ctrl (or the modifier you chose) starts dictation again when the
  desktop's shortcut portal works. Since 0.7.3 the portal took over global shortcuts and
  the opted-in evdev gestures were never started; they now run beside the portal or X11
  shortcuts.
- Debian/Ubuntu: the package installs the C compiler the evdev module needs, so the
  double-tap hotkey is available on a fresh Kubuntu 26.04. Upgrading retries evdev when an
  earlier install skipped it.

## [0.7.4] - 2026-10-26

Every language your GPU host serves, from any computer.

### Fixed

- Remote GPU: the language button, the tray and the language shortcut offer every
  language the Viska host or Viska Server serves, even when this computer has no model
  for it. Viska asks the host which languages it serves when you connect, when the
  address or token changes, and every two minutes, so a language added on the server
  appears without restarting.
- Cloud transcription offers all your favourite languages, not only those with a local
  model.

### Changed

- The Models window shows which host model dictates each language when you use a
  Remote GPU.

## [0.7.3] - 2026-10-22

Automatic paste and global shortcuts that work on KDE Plasma, and models you can see.

### Added

- Linux Wayland: "Allow automatic paste" lets the desktop's Remote Desktop permission
  press Ctrl+V for Viska — no ydotool and no administrator password. The desktop asks
  once and remembers the answer.
- System-wide dictation shows the exact ydotool setup commands for your distribution,
  with a copy button and a button that starts the ydotool service.
- Settings has a Models shortcut.

### Changed

- System-wide dictation on Linux leads with one plain answer — whether automatic paste
  works — and the one action that fixes it. The per-backend rows moved under Technical
  details and show their full fix hints; the test field says in plain words what
  happened.
- The Models window always shows which model dictates each language; the language and
  model controls fold out under Change.

### Fixed

- KDE Plasma Wayland: global shortcuts through the XDG GlobalShortcuts portal work
  ("could not connect portal signals"). Viska now talks to the portal with typed D-Bus
  messages and listens on the connection that owns the shortcut session; the first-time
  approval no longer blocks the window, and a declined approval falls back to the next
  hotkey method.
- ydotool 0.1.x (Ubuntu 24.04 and 25.10) is reported as too old instead of "ydotoold is
  not running".

## [0.7.2] - 2026-10-21

A GPU host that stays up for weeks, a tidier live transcript, and DeepSeek V4.1 Flash 1017.

### Added

- The optional "Transcribe while I speak" setting (off by default) transcribes during
  pauses while you talk, so text is ready a few seconds after you stop, including through
  a host. Shorter segments may have slightly less context across pauses.
- Custom intuitive proofreading prompts are sent to a host when it supports them.
- Host settings let you allow client prompts and allow transcribe-while-speaking requests.

### Changed

- The live transcript stays inside the text box while Viska works, in italics after the text
  that is already there, and scrolls with it. A long dictation no longer pushes the text box
  and the buttons out of the window. Long error and status messages are cut to three lines.
- Ollama Cloud proofreading uses DeepSeek V4.1 Flash 1017 (`deepseek-v4.1-flash:1017`), the
  2026-10-17 build, at the same price. Settings that named the untagged
  `deepseek-v4.1-flash` move to the new build; any other model you chose is kept.
- Intuitive proofreading understands dictated punctuation and formatting ("new line",
  "question mark"), writes numbers, dates, amounts and email addresses the way they are
  written ("twenty-five percent" becomes "25%"), keeps foreign words the speaker mixes in,
  fixes typical recognition errors such as Swedish compound words split in two, and keeps
  hedges such as "probably" and "maybe" that set the speaker's tone.

### Fixed

- The GPU host keeps answering when the login keyring is locked, and never asks for the
  keyring password. Its token now reaches the service through a private file, keyring reads
  have a short deadline, and a stuck read can no longer use up the threads that transcription
  needs. The service restarts automatically if it stops responding, and host settings changes
  apply without restarting it. An existing host service is updated and restarted the next
  time Viska opens.
- Linux: Viska no longer crashes on start when no language has an installed model, and logs
  why no language is available. A failed start exits without Qt warnings, and the start line
  is logged once.
- KDE Plasma (Wayland): the global shortcuts portal is connected with the signal signature
  Plasma expects, and the log names the reason when the portal still refuses.
- Windows: Viska no longer crashes on start. A Qt 6.11.2 bug in native tray menus caused a stack
  overflow when the tray menu had submenus; Viska now uses regular Qt menus on Windows. A
  `QT_QPA_PLATFORM` value you set yourself is respected.
- A fresh install with no speech model downloaded yet no longer fails while building the tray
  menu. The language switch and language submenu are simply hidden until at least two languages
  are available.

## [0.7.1] - 2026-10-03

Better intuitive proofreading and safer multi-line pasting on Linux.

- Intuitive proofreading writes for the reader: it ignores the pauses Whisper marks with
  periods, joins fragments into natural sentences, keeps short messages on one line and uses
  paragraphs only for longer messages.
- Multi-line text is pasted instead of typed on X11 (xdotool) and wlroots (wtype), so line
  breaks never press Enter.

### Changed

- The bundled "intuitive" proofreading prompt (Swedish and English) is rewritten. It no longer
  trusts the punctuation of the recognised text, merges pause-split fragments into whole
  sentences, keeps only the clearest variant when the speaker rephrases, and keeps the
  speaker's own words and tone. Short messages stay on one line with the greeting inline; only
  longer multi-paragraph messages get blank-line paragraph breaks and a greeting and closing on
  their own lines, so the result can contain newlines.
- xdotool and wtype now paste multi-line text through the clipboard (Ctrl+V) instead of typing it,
  because a typed newline is an Enter key press that sends chat messages. Single-line text is
  still typed.

## [0.7.0] - 2026-09-30

Host mode: share your GPU over Tailscale. Viska can now serve its Whisper models to your other
devices, such as the Viska Voice Android keyboard, and can itself use another Viska host as its
engine. Highlights:

- **Host mode** (Settings > "Host mode – share GPU"): one model per language, unloaded when idle,
  private publishing through Tailscale, and an optional proofreading service.
- **Remote GPU client**: pick "Remote GPU (Viska host)" as the engine to dictate with the GPU of
  another computer, with a local fallback if it is unreachable.
- **Headless and background**: `viska --host` runs the host without a window, and a systemd or
  launchd background service keeps it running.
- **Viska Voice pairing**: a QR code or pairing link sets up a phone or another computer.

### Added

- Host mode server (opt-in, off by default, optional `[host]` extra): a Starlette/uvicorn
  server on 127.0.0.1 that lets other devices on your tailnet, such as the Viska Voice
  Android keyboard, use this machine's Whisper engines. It shares the very same loaded
  engines as local dictation (local dictation always goes first), serves one model per
  language (`host_models` setting; empty means a suggestion based on your GPU, using only
  installed models), and offers `WS /v1/dictate`, `POST /v1/audio/transcriptions`,
  `GET /health` and the new `GET /v1/models`. Access needs a bearer token that lives in the
  keyring (`VISKA_HOST_TOKEN` overrides it for headless use). Optional proofreading uses the
  host's own provider and key (`host_allow_proofread`). New settings: `host_enabled`,
  `host_port`, `host_allow_proofread`, `host_models`. Protocol: docs/HOST_PROTOCOL.md;
  security model: docs/ARCHITECTURE.md D14. No audio or text is ever logged.
- `core/gpu.py` can read NVIDIA VRAM (`nvidia-smi`), used for the model suggestions.
- Running the host: the app starts and stops the server when `host_enabled` changes
  (a busy port or a missing token shows up as a status message, not a crash); `viska --host
  [--port N]` runs it headless without a window or display and exits cleanly on
  SIGINT/SIGTERM; `packaging/linux/viska-host.service` (systemd user unit) and
  `packaging/macos/se.idealvision.viska.host.plist` (launchd agent) keep it running in the
  background, and `host/service.py` installs and removes them.
- Remote GPU client: choose "Remote GPU (Viska host)" as the engine to send speech
  to your own Viska host over Tailscale. Set the host address and token (kept in the
  system keyring) and test the connection from the host settings dialog. It is not
  counted as cloud use. If the host cannot be reached, Viska falls back to the local
  model with a notice and retries the host after a minute (`remote_host_url`,
  `remote_host_fallback_local`, `remote_host_proofread` in the settings file).

- Host mode settings page (Settings > "Host mode – share GPU", Swedish "Värdläge – dela GPU"):
  switch the host on or off, a first-run model picker with one dropdown per language (medium and
  large CT2 and ggml models, the detected GPU and VRAM shown, the suggestion preselected, missing
  models downloaded through the ordinary model downloader; reopen it with "Change models…"),
  status (running or stopped, local address, loaded models with time since last use, request
  and error counts, translated error messages), idle-unload minutes and port, and "Allow
  proofreading for clients". The access token is masked and only shown, copied or renewed on
  request (renewing asks first, since paired devices must be paired again).
- Publish the host privately with one click: "Publish via Tailscale" runs `tailscale serve --bg
  --https=<public port> http://127.0.0.1:<host port>` and shows the resulting ts.net address; "Stop
  publishing" undoes it. The public HTTPS port is its own setting (`host_public_port`: 443, 8443
  or 10000, the only ports Tailscale accepts; default 8443); Viska never overwrites a public port
  that Tailscale already serves for something else without an explicit confirm. A missing Tailscale, the one-time `sudo tailscale set --operator=$USER`
  permission (with a copy button) and disabled HTTPS certificates are explained in place.
- Pairing: "Show pairing code" draws a QR code for `viska-voice://pair?url=...&token=...` (only on
  request, with a warning that it contains the secret), and "Copy pairing link" gives the same
  link for another computer. Pasting such a link into the host address field of the Remote GPU
  settings fills in the address and stores the token in the keyring. The QR code uses the small
  pure-Python `segno` library, added to the `[host]` extra (and to the deb, Flatpak, macOS and
  Windows packaging). The link format is documented in docs/HOST_PROTOCOL.md.
- A busy host port is now explained: if the old standalone Viska Remote server holds it, the host
  dialog names it and shows `sudo systemctl disable --now viska-remote` with a copy button;
  otherwise it says another program uses the port. `GET /health` of the host carries
  `"app":"viska"` (and the app version) so the two can be told apart (docs/HOST_PROTOCOL.md).
- "Run as a background service" switch (systemd user unit or launchd agent) with its status, and
  the `loginctl enable-linger $USER` hint on Linux. While the service answers on the port, the
  in-app switch reports "The host is running as a background service" and starts no second
  server. While it is healthy, this app's own Whisper dictation uses it over loopback instead of
  loading a second model copy, falling back to the local model if it fails (opt out with
  `use_local_host_service`, on by default).
- `host_proofread_provider` (`auto`, `ollama_cloud`, `local`; default `auto`) chooses the
  proofreading provider of the host: `auto` is Ollama Cloud (DeepSeek V4.1 Flash) when its key is
  in the keyring, otherwise the app's own proofreading settings. `/health` now reports
  `proofread: true` only when that provider is usable (a key for cloud providers, a reachable
  local Ollama for local, checked for at most 1 s and cached for 30 s).
- Remote GPU client: choosing the "Remote GPU (Viska host)" engine opens its settings when the
  address or token is missing; the settings offer "Let the host proofread" and the connection
  test reports the round-trip time, the host's model per language and its loaded models.

- After renewing the host token, "Restart the service" restarts the background service
  (`systemctl --user restart` or `launchctl kickstart -k`), which reads the token only at start.
  The proofreading note now names the provider that is actually in effect, for example
  "Automatic → local Ollama (no Ollama Cloud key stored)".

### Fixed

- The QML "binding loop for pal" warning at shutdown (self-reference in the fallback palette).
- A stray grey rectangle in the top-left corner of the host settings page (its scroll bar was
  never positioned); the page now has a proper scroll bar.

### Changed

- Loaded speech models are now unloaded after 20 idle minutes to free memory
  (`engine_idle_unload_minutes` in the settings file; 0 keeps them loaded).
  The next dictation reloads the model.
- The loaded-engine cache was extracted from the dictation service into a
  shared, Qt-free `EngineManager`, in preparation for host mode. Engines can
  now be held for several models at once, and long recordings share the
  engine between chunks.

## [0.6.0] - 2026-09-25

### Fixed

- The macOS recording overlay no longer hides and re-shows its transparent
  window in the instant a recording stops, which could flash black while
  transcription started on the GPU (reported on a Mac mini).
- The upload and download icons share one geometry on whole pixels and one
  colour rule, so they no longer differ in height, sharpness or shade.
- Each model group heading appears once in the Models window.
- Only real speech-to-text providers appear as transcription engines; a key
  for a proofreading-only provider no longer adds it to the engine list.
- The "Usage & costs" button shows its ampersand instead of an underline.
- A modifier tap directly after a shortcut such as Ctrl+C no longer counts as
  the first half of a double-tap on Linux.
- Split long local dictations (over two minutes) at natural pauses instead of
  every 60 seconds with a two-second overlap. The overlapping seams produced
  duplicated half-sentences and stray words; on a synthetic three-minute
  text-to-speech benchmark the Swedish and English transcripts went from 7
  and 10 extra words to an exact match. A final piece shorter than ten
  seconds is merged into the previous one instead of being transcribed alone.
- Trim silent edges before cloud transcription as well, which also shortens
  the paid upload.

### Added

- One five-step introduction replaces the wizard plus welcome dialog:
  interface and dictation languages, model (with "choose another" and "skip"),
  hotkeys for this system, optional proofreading, done. It can be shown
  again from the menu.
- The tray and main menus can switch automatic proofreading, choose Grammar
  or Intuitive, record with the other proofreading choice, and pick any
  dictation language directly when more than two are in rotation.
- The status line says when a recording will be proofread afterwards.
- A second recording hotkey gives the opposite of the automatic-proofreading
  switch: Shift + double-tap of the left modifier, or Ctrl+Alt+Shift+D
  (⌘⌥⇧D on macOS). The choice made when recording starts applies. Shift must
  be held through the whole gesture: pressing or releasing it mid-gesture
  cancels, so quick Ctrl+Shift keyboard-layout switches never start a
  recording (holding Shift while double-tapping Ctrl may still switch layout
  twice on systems that use Ctrl+Shift for that).
- Double-tap the right Ctrl (right ⌘ on macOS) to switch dictation language.
  Ctrl+Alt+Shift+L still works.
- Windows can use double-tap gestures through an opt-in keyboard hook. Viska
  ignores its own synthetic paste keystrokes and AltGr.
- Drop known subtitle lines ("Tack för att du tittade", "Textning: …",
  "Thanks for watching", "Subtitles by …") when a whole first or last
  segment consists of one.
  Lines in the middle of a dictation are never touched, and the filter can be
  turned off in Settings → Dictation.
- `scripts/junk_eval.py`: a synthetic edge-noise and long-dictation benchmark
  for macOS development.
- Proofreading has two modes: **Grammar** corrects spelling, punctuation and
  grammar with minimal edits, while **Intuitive** also removes filler words,
  false starts and cut-off sentences, fills in clearly missing words, and
  helps find the word you were reaching for — a misheard product, company or
  model name such as "cloud code" becoming "Claude Code" — without adding
  anything you did not say. The
  dictation is sent as marked text, so a spoken request such as "Explain
  quantum computing" is corrected rather than answered.
  Existing settings migrate: Light and Standard become Grammar, Rewrite
  becomes Intuitive.
- Ollama Cloud is the recommended cloud proofreading provider, with DeepSeek
  V4.1 Flash as the default model. Ollama does not log or train on prompts
  and responses; reasoning is switched off for speed, and token costs are
  estimated in the usage view.

### Changed

- The Models window shows what matters for your languages: specialists for
  the languages you dictate, one multilingual model, and CT2 builds only
  when an NVIDIA GPU is ready. Models show plain speed labels (Fast,
  Balanced, Most accurate), sizes in MB or GB and a per-language
  recommendation; descriptions follow a live interface-language switch.
- Success, warning and selection colours come from the theme palette and
  adapt to dark mode.
- On Linux with the evdev backend, only the left Ctrl double-tap starts
  recording; the right Ctrl double-tap now switches language.
- X11 key combinations must match their modifiers exactly, so Ctrl+Alt+D no
  longer fires while an extra modifier such as Super is held (needed to tell
  Ctrl+Alt+D from Ctrl+Alt+Shift+D).
- The proofreading prompt follows the dictation language instead of the
  interface language.
- faster-whisper no longer conditions each window on earlier text, so one
  misheard phrase cannot repeat into silence.

## [0.5.70] - 2026-09-23

### Added

- Bundle Silero VAD on macOS, Linux and Windows to identify speech at the edges
  of a recording, suppress no-speech output, and keep pauses within speech.
- Offer nine dictation languages and automatic identification independent of
  the Swedish/English UI. Favorited, installed languages can be cycled globally;
  language changes during dictation take effect for the next recording.
- Add searchable model filters and pinned CT2 Small/Medium choices for English
  and multilingual dictation. One multilingual model serves many languages.
- Include pinned faster-whisper and CTranslate2 in the manually triggered
  Windows build; test both GGML and CT2 using the installed package.

### Changed

- Give packaged Windows users an installation diagnostic rather than a `pip`
  command if the CT2 runtime is unexpectedly absent.

## [0.5.69] - 2026-09-05

### Changed

- Open Models and Settings in independently resizable windows, so long model
  catalogs and detailed settings remain usable while the compact dictation
  window stays available. Remember each window's size safely across launches.
- Keep compact model status and details visible in the separate Models window,
  pass wheel scrolling at the edge of the proofreading prompt to Settings, and
  place Settings before Help and About in the application menu.

## [0.5.68] - 2026-09-04

### Fixed

- Supply safe output streams when Windows launches the app without a console.
  Whisper's log-redirection helper otherwise calls `flush()` on a missing
  `sys.stderr` before it can load a model.
- Collect the top-level Windows Whisper extension and shared CPU libraries
  explicitly. Pin CMake to the build interpreter and verify native imports
  before freezing the app, so a nominally installed wheel is not sufficient.

### Added

- Provide a per-user Windows installer alongside the portable preview, with
  Start menu integration and an optional desktop shortcut. Keep user models
  and settings across updates and ordinary uninstallation.
- Add early startup diagnostics and a privacy-filtered support summary. Verify
  the packaged application by opening QML and transcribing a known audio file,
  rather than treating a successful version query as a functional test.
- Bundle a pinned FFmpeg runtime for Windows audio-file import and export.

### Changed

- Keep Windows builds explicitly opt-in. Pin the Windows build environment
  and validate installation, reinstallation and removal in CI.

### Validation limits

- The previously reported Windows failure has no error message or reproduction
  yet. Native CI validation does not substitute for a physical microphone and
  foreground-paste test on the reporting user's Windows desktop.

## [0.5.67] - 2026-09-01

### Added

- Add a portable Debian 12+ package-install smoke test alongside Ubuntu 24.04.
- Add an Arch Linux x86_64 `.pkg.tar.zst` packaging path, including a
  build-time CPU whisper.cpp runtime and desktop integration files. The package
  documents optional XDG portal, Hyprland/Omarchy, Wayland clipboard and input
  components without compiling or fetching Viska dependencies during `pacman`
  installation.

## [0.5.66] - 2026-08-31

### Fixed

- Guard live local Whisper dictation against silent leading/trailing audio,
  independently of automatic stopping. Keep speech-edge padding, internal pauses
  and the original in-memory recording; skip detected silence without delivery.
- Include the local ONNX/Silero detector in the macOS bundle. Preserve audio
  when the neural detector is unavailable instead of discarding quiet speech
  based on an amplitude threshold.
- Supply the 64-sample context required by Silero v5 between detector frames.

### Added

- Log non-content recording/inference timing and macOS screen topology changes
  to investigate intermittent display blackouts. This is diagnostic coverage,
  not a claim that a display-link interruption has been fixed.

## [0.5.65] - 2026-08-31

### Fixed

- Publish each background dictation through one clipboard owner before passing
  it to the injection ladder. Automatic copying, ydotool and the clipboard
  fallback no longer compete by repeatedly replacing the verified selection.
- Prefer KDE Klipper's existing session service on Wayland, with exact text
  readback, then fall back to wl-clipboard. Never treat a background Qt-local
  clipboard value as proof of system clipboard publication.
- Continue automatic paste after a successful clipboard retry. Report an
  explicit error when neither attempt succeeds, retaining Recent segments when
  enabled. Log delivery metadata without recording dictated text.
- Match the bundled Linux Vulkan wheel to the virtual environment's CPython
  ABI. Include 3.11/3.12/3.13 wheel variants in the release packaging workflow;
  an incompatible wheel must not break Debian package configuration.
- Declare required Qt and OpenMP system libraries for fresh Linux installs and build native
  wheels on a portable Bookworm baseline without build-machine CPU tuning.

- Keep the first microphone callback, close partially started streams on errors,
  and ignore callbacks belonging to an earlier recording.
- Freeze each dispatched transcription's provider, model path, device, language
  and preview mode. Reject duplicate jobs independently of UI state, protect
  in-flight engine leases, and suppress late results after shutdown.
- Freeze queued automatic proofreading settings, deliver the original text once
  with the specific error when provider setup fails, and stop finalization before
  QML and history/usage stores are closed. Also stop an active microphone test.
- Treat transient modifier chords and right-Command overlap as impure macOS
  double taps. Reset gesture state after event-tap interruptions and expose a
  failed re-enable through backend status.
- Export recordings atomically so failed WAV/OGG writes do not truncate an
  existing file. Bound FFmpeg waits, disable stdin, and limit local imports to
  file/pipe protocols.
- Parse Vulkan device blocks and types correctly; empty or software-only
  lavapipe/llvmpipe device lists no longer count as hardware GPU acceleration.
- Avoid overriding the inherited file-dialog acceptance signal and keep recent
  segment actions clear of the scrollbar, including with long model names.

### Changed

- Isolate test storage and keyrings from the installed user's data. Native model
  and FFmpeg integration tests are explicit opt-ins; ordinary tests do not load
  an installed user's models or request access to their API keys.

### Tests

- Cover two consecutive background dictations with empty and prefilled editors,
  auto-copy on/off, successful/failed injection, clipboard retries, Klipper
  errors and exact Unicode text. Preserve the full-editor Copy behavior.

## [0.5.64] - 2026-08-15

### Added

- Make Apple Silicon's existing whisper.cpp Metal path visible and selectable,
  and add a bundled Linux amd64 Vulkan whisper.cpp runtime for AMD Radeon and
  compatible integrated Ryzen graphics. Hardware is only marked active after
  Viska verifies the matching native backend.
- Add multilingual Whisper Large V3 Q5 GGML as an accuracy-oriented Metal and
  Vulkan option, alongside the existing faster Large V3 Turbo model.

### Changed

- Unify local acceleration controls as Auto, CPU, Apple Metal, Vulkan and
  NVIDIA CUDA. GGML models use Metal/Vulkan; CTranslate2 CT2 remains the
  NVIDIA CUDA path, so CT2 cards are no longer painted green on Mac or AMD.
- Extend transcription diagnostics with requested and active accelerator,
  device/driver, fallback, load time, inference time and real-time factor.

### Fixed

- Fall back from one failed native GPU initialization to CPU without crashing
  or reporting CPU inference as active GPU acceleration.

## [0.5.63] - 2026-08-14

### Fixed

- Prevent `wl-copy`'s long-lived background clipboard owner from inheriting
  captured output pipes that could keep the Qt UI thread waiting and make the
  application appear frozen after a Wayland dictation.
- Give `wl-copy` and `wl-paste` a dedicated half-second fail-safe timeout while
  preserving exact independent clipboard verification.

## [0.5.62] - 2026-08-14

### Changed

- Recommend `wl-clipboard` in Debian-family installations and report when a
  KDE/Wayland system is limited to the less reliable Qt-only clipboard path.
- Keep terminal fallback guidance explicit: paste manually with Ctrl+Shift+V
  when the focused terminal does not accept the normal Ctrl+V chord.

### Fixed

- Publish background transcripts through `wl-copy` on Wayland and verify the
  exact UTF-8 bytes through the independent `wl-paste` client before claiming
  that the system clipboard is ready or attempting automatic insertion.
- Preserve the externally verified Wayland selection if later input injection
  fails instead of replacing it with another unverified Qt-only clipboard write.

## [0.5.61] - 2026-08-14

### Changed

- Put every completed background dictation on the system clipboard before
  attempting delivery, independently of the optional automatic-copy setting.
- Make the Recent segments actions more explicit and ensure the main Copy
  action always copies the editor's complete current contents.

### Fixed

- Wait for KDE Plasma/Wayland to commit the new clipboard selection before
  sending synthetic Ctrl+V, preventing stale clipboard content from being
  pasted after background dictation.
- Skip `wtype` on KWin, where its unsupported virtual-keyboard path could
  falsely report success without inserting the transcript.

## [0.5.60] - 2026-08-12

### Added

- Add a session-only recent-segments clipboard, enabled by default with the
  five newest finalized transcripts, configurable from one to fifty entries.
- Add a dedicated Recent segments view with copy, insert and clear actions;
  entries are never written to disk and remain separate from opt-in History.

### Fixed

- Keep each recording's external or in-app delivery target attached through
  asynchronous proofreading, so background dictation is pasted exactly once
  without also changing Viska's editor.
- Prevent pre-existing editor text, late focus changes, empty results and file
  imports from reusing a stale external target; failed injection safely falls
  back to the system clipboard.

## [0.5.59] - 2026-08-10

### Changed

- Model downloads now distinguish local preparation and connection setup from
  byte transfer, show “Preparing download…” before percentage data is available,
  and keep the cancel action aligned with that status.
- Reuse HTTP connections across multi-file models and report preparation and
  response-start timings in the log for easier download diagnostics.

### Fixed

- Allow cancellation while an existing partial model is hashed for resume, and
  show its already downloaded byte count before the first new network chunk.

## [0.5.58] - 2026-08-10

### Added

- Added pinned CTranslate2 downloads for KB-Whisper Medium and Large in Swedish,
  plus multilingual Whisper Large V3 and Large V3 Turbo for faster-whisper on
  NVIDIA GPUs.

### Changed

- CT2-capable model cards now retain the existing green GPU badge while naming
  the format explicitly, and the NVIDIA re-check button confirms that its probe
  has completed.

## [0.5.57] - 2026-08-10

### Added

- Added the first Windows x64 preview: a native Ctrl+Alt+D global toggle,
  foreground-window-validated Ctrl+V delivery, hosted Windows CI, and an
  unsigned one-folder `Viska.exe` plus zip packaging path.

### Changed

- Windows now avoids Linux portal/evdev guidance and macOS privacy controls.
  Push-to-talk is not yet offered in this first Windows preview.

## [0.5.56] - 2026-08-09

### Changed

- Give the speech-model catalog most of the Models dialog by default, with a
  larger dialog and collapsible, compact active-model selectors.

### Fixed

- Avoid Qt's unstable custom-cursor conversion path on macOS, which could
  crash Viska while the pointer moved across interactive QML controls.
- Keep the full-catalog toggle available after expanding the Models list, so
  users can return to the recommended and installed model selection.

## [0.5.55] - 2026-08-09

### Changed

- Start loading the selected local speech model asynchronously when recording
  starts, reuse it for transcription, and log separate model-load, inference,
  and pipeline timings.

## [0.5.54] - 2026-08-09

### Fixed

- Wait for KDE Plasma/Wayland to commit the finished transcript to the
  clipboard before `ydotool` sends Ctrl+V. If the new clipboard contents cannot
  be verified in time, Viska now refuses automatic paste instead of risking
  insertion of stale clipboard text.

## [0.5.53] - 2026-08-07

### Added

- Added a guided optional NVIDIA accelerator for Debian-family Linux packages.
  The Models view reports the real CTranslate2/CUDA state and provides a fixed
  `sudo viska-gpu-setup install` command that installs faster-whisper, cuBLAS
  and cuDNN only inside Viska's private environment.

### Changed

- CUDA auto-selection now requires a successful CTranslate2 runtime probe
  instead of relying only on `nvidia-smi`. RTX 50-series Blackwell cards use
  FP16 when their runtime does not expose mixed INT8/FP16 computation.
- The Debian launcher discovers pip-installed NVIDIA libraries automatically;
  CPU transcription remains the safe fallback when acceleration is unavailable.
- Automatic proofreading now has explicit Off, Local (Ollama), and Cloud modes.
  It defaults to Off, legacy opt-ins migrate only to Local, and Cloud sends the
  finished transcript to the selected provider only after the user selects it.
- macOS system-wide setup now separates Input Monitoring for shortcuts from
  Accessibility for automatic paste, and requests Accessibility when automatic
  paste is enabled.

## [0.5.52] - 2026-08-03

### Fixed

- Restored bundled proofreading prompts in macOS app bundles and Python wheels.
  Settings now shows the active bundled prompt directly and keeps custom prompt
  overrides explicit for all proofreading levels.

## [0.5.51] - 2026-08-03

### Added

- Added an opt-in macOS Accessibility paste path that targets only the external
  app focused when dictation stops, refuses Viska and detectable secure fields,
  and falls back safely to the clipboard with a notification.

### Changed

- Finished transcripts now pass through one finalization pipeline. Optional
  local automatic proofreading completes before the editor, history, output,
  clipboard and notification receive the effective final text; failures deliver
  the original text once with a visible status.

## [0.5.50] - 2026-07-30

### Fixed

- Finder- and Launchpad-started macOS builds now find FFmpeg installed by
  Homebrew or MacPorts even when their package-manager directories are absent
  from the graphical app environment's `PATH`.

## [0.5.49] - 2026-07-29

### Changed

- macOS now enables a clean double-tap of left Command by default to toggle
  dictation. This maps to the left Windows/Meta key on PC keyboards connected
  to a Mac. Command+Shift+D remains available as a fallback.

## [0.5.48] - 2026-07-29

### Changed

- Reduced the Apple Silicon macOS preview bundle by omitting the optional
  ONNX/Silero voice-activity runtime. Silence detection continues through
  Viska's built-in amplitude fallback when that optional dependency is absent.

## [0.5.47] - 2026-07-29

### Added

- Added the first native macOS port slice: a Quartz global-hotkey backend for
  clean double-Option toggles and a conventional fallback shortcut, explicit
  Input Monitoring guidance, a cross-app recording/transcribing overlay, and
  clipboard-first Command+V output.
- Added an unsigned, development-only `Viska Dev.app` build path for local
  Finder/Dock, microphone-permission, QML-resource and Quartz verification.
- Added macOS development/privacy documentation and a prioritized
  cross-platform product improvement backlog.
- Added a build-verified Flatpak packaging path for `se.idealvision.viska`,
  including a KDE/PySide 6.10 manifest, PortAudio build, bundled Python
  dependencies and helper scripts for producing versioned and latest bundles in
  `dist/`.

## [0.5.35] - 2026-07-03

### Changed

- Long local Whisper transcriptions are now split into bounded overlapping
  chunks after two minutes, keeping multi-minute recordings from getting
  progressively slower as the input grows.
- Local transcription now logs audio length, elapsed time, realtime factor and
  chunk count to make future performance reports measurable.
- Documented the Linux compatibility strategy: `.deb` remains the Kubuntu/
  Ubuntu/Debian-family path, Flatpak is the next broad Linux target, and RPM
  comes later only if native Fedora packaging is still useful.

## [0.5.34] - 2026-06-30

### Fixed

- Fixed audio-file import not opening any chooser by replacing the brittle
  direct PySide D-Bus portal connection with a system dialog chain:
  KDE `kdialog`, then `zenity`, then Qt's native widget dialog fallback.
- Cancelling the KDE/GNOME file picker now stops cleanly instead of opening
  another fallback picker immediately afterwards.

## [0.5.33] - 2026-06-30

### Changed

- Audio-file transcription now opens through the XDG desktop FileChooser portal
  on Linux, with Qt's native widget dialog only as a fallback, so KDE Plasma
  owns the import picker instead of Qt Quick rendering it inside Viska.
- Removed the unused audio-import branch from Viska's built-in recording
  save/folder picker.

## [0.5.32] - 2026-06-29

### Changed

- Audio-file transcription now uses the system/native file chooser through
  QtQuick.Dialogs, so KDE/Plasma users get the platform file selector instead
  of Viska's built-in picker when importing audio.
- Recording export and default-folder selection still use the Viska-themed
  picker to avoid the previous dark-mode issues in save dialogs.

## [0.5.31] - 2026-06-28

### Changed

- Improved speech model download progress: determinate downloads now show
  received/total MB and more responsive percent updates instead of staying at
  0%, while unknown progress falls back to an indeterminate "Downloading..."
  state.
- Preserved the model list scroll position while download state/progress
  refreshes, so starting a download lower in the list no longer jumps to the
  top.

## [0.5.30] - 2026-06-28

### Changed

- Fixed the Settings dialog layout by giving the scrollable Settings view a
  stable dialog height.
- Moved Auto-copy out of the main menu and into Settings > Dictation.
- Language-aware model selection now lets the active dictation language win
  over an older global model_id, so upgrading from older packages does not
  silently keep using an English model when Swedish is active.
- First-run language selection now also sets the active dictation language,
  and legacy configs without active_language inherit explicit Swedish/English
  UI language where possible.

## [0.5.29] - 2026-06-28

### Changed

- Centered the main record button under the status text while keeping secondary
  action icons in left and right side groups.
- Reworked Settings scrolling with an explicit scrollbar and forwarded mouse
  wheel events from text inputs to the surrounding Settings view.
- Removed idle cursor artifacts from the proofreading prompt boxes in Settings.
- Preserved the speech model list scroll position during download progress
  updates and made download progress determinate when bytes are available.
- Restored the more conservative bundled proofreading prompts and removed the
  local Ollama output cap so local models do not over-shorten or drop text.

## [0.5.28] - 2026-06-27

### Changed

- Replaced the main transcript area's ScrollView with an explicit Flickable so
  the vertical scrollbar is forced visible whenever long text overflows.
- Applied the same overflow-aware Flickable pattern to the proofreading preview.
- Removed the duplicated Copy all and Clear text buttons from the main action
  row because those actions already exist as primary icon controls.

## [0.5.27] - 2026-06-27

### Changed

- Reworked the main transcript field and proofreading preview so long text uses
  a reliable visible scrollbar instead of relying on TextArea's internal
  scrolling behavior.
- Hidden the idle insertion cursor in transcript/proofreading views to remove
  the stray top-left line when the fields are focused.
- Added a conservative output-token budget for cloud and Ollama proofreading
  so providers do not keep generating beyond the expected corrected text.

## [0.5.26] - 2026-06-27

### Changed

- Proofreading preview strings now refresh reliably on package upgrade by
  compiling translations during Debian post-install.
- Main editor and proofreading preview scrollbars now appear only when content
  actually overflows, with a clearer handle when scrolling is available.
- Renamed the proofreading dialog title to avoid repeated "preview/proofreading"
  wording.

## [0.5.25] - 2026-06-24

### Added

- Added local audio-file transcription for MP3, OGG/Opus, WAV, M4A/AAC,
  FLAC and WebM files through FFmpeg.
- Added a Viska-themed file picker for saving recordings, choosing the default
  recording folder and selecting audio files to transcribe.

### Changed

- Replaced the native Qt file dialogs so dark mode is consistent inside Viska.
- The main text action row now contains seven evenly distributed controls;
  Auto-copy moved into the menu.

## [0.5.24] - 2026-06-23

### Added

- Added OGG export for the latest recording, using FFmpeg for compact Opus
  audio files while keeping WAV export available.
- Added recording export settings for save behavior, default folder, and file
  format.
- The Debian package now recommends FFmpeg so OGG export works after a normal
  apt install.

### Changed

- The save-recording action can now either open a Save As dialog each time or
  write directly to the configured default folder.
- The main text action controls now span the editor width in a structured grid
  instead of stopping short of the text field.

## [0.5.23] - 2026-06-23

### Added

- Added a Save last recording action that exports the most recent valid
  dictation take as a 16 kHz mono WAV file.
- Added a clearer route from Proofreading settings to Cloud providers so
  OpenRouter API key setup is easier to find.

### Changed

- The save-recording action now sits beside the large clear/delete control
  instead of in the lower text action row.
- Public 0.5.23 packaging uses a clean release version without the development
  suffix.
- Mouse wheel scrolling over the proofreading prompt fields now scrolls the
  Settings dialog instead of trapping the user inside those fields.
- Removed the experimental NVIDIA Parakeet and Canary rows from the normal
  speech model catalog. Their benchmark code remains available for research,
  but they are no longer presented as practical daily transcription options.

## [0.5.22] - 2026-06-22

### Added

- Added real local external-runtime engines for NVIDIA Parakeet-TDT 0.6B v3
  and NVIDIA Canary 1B v2. They run through per-user venvs under Viska's data
  directory, keeping the main package light while making the models selectable
  once their runtimes are installed.

### Changed

- Moved the NVIDIA candidates into the normal Models list instead of a separate
  expanded information section, fixing the scroll problem and making setup
  status part of the regular model cards.

## [0.5.21] - 2026-06-18

### Added

- Added an experimental NVIDIA section in the Models dialog for Parakeet-TDT
  0.6B v3 and Canary 1B v2, with local Kubuntu setup guidance while the real
  Viska backend integration remains separate from the normal model catalog.

### Changed

- Made model cards more compact so recommended, installed and downloadable
  models are easier to scan.
- The stop recording sound now plays immediately when recording stops instead
  of waiting until transcription has finished.

## [0.5.20] - 2026-06-17

### Added

- Added `scripts/benchmark_asr.py`, a reproducible local ASR benchmark runner
  for Viska Whisper models plus experimental NVIDIA Parakeet and Canary
  candidates.

### Changed

- The Models dialog now opens in a compact recommended/installed view and
  expands to the full catalog on demand, keeping Swedish, English and
  multilingual defaults easier to find.
- Scrollbars are more visible in app dialogs and model lists, improving the
  discoverability of scrollable content.
- Debian packaging no longer installs the Nemotron runtime extra by default.

### Removed

- Removed the current Nemotron 3.5 ASR download from the bundled model catalog
  after local comparison showed weaker output than Whisper/Parakeet on the
  same NVIDIA sample clip. The engine code remains for experiments and
  benchmark comparisons.

## [0.5.19] - 2026-06-17

### Fixed

- Rebuilt the Nemotron release with a new Debian version so systems that
  received the earlier broken `0.5.18~dev0` package upgrade cleanly instead
  of keeping the stale `/opt/viska` code.
- Verified the corrected Nemotron engine loads `sherpa_onnx.OnlineRecognizer`
  and transcribes the bundled English test WAV from the downloaded model.
- Confirmed the packaged QML must include the explicit Multilingual model
  selector and transcription mode setting; older 0.5.18 packages did not.

## [0.5.18] - 2026-06-17

### Added

- **Nemotron-3.5-ASR streaming engine (S5-9):** NVIDIA's
  `nemotron-3.5-asr-streaming-0.6b` (600M FastConformer-RNNT, 38 language-locales
  incl. sv-SE, native punctuation, streaming) runs locally on CPU via
  sherpa-onnx. Optional `[nemotron]` extra; install with
  `pip install "viska[nemotron]"`. The model downloads from the Models page
  (452 MB tar.bz2, unpacks to ~682 MB).
- **3-way language rotation (S5-9):** the dictation language toggle now
  rotates sv → en → ml (multilingual) when all three have models assigned.
  The tray badge shows SV/EN/ML, the menu shows the next language, and the
  footer chip + big button disable when only one language is available. The
  "ml" language sends `language="auto"` to engines for auto-detection.
- **tar.bz2 model packages:** the download manager now unpacks tar.bz2
  archives (not just zip) into model directories — used by the Nemotron
  sherpa-onnx package.
- **Transcription mode setting:** users can choose between partial preview
  while Viska processes the finished recording and batch mode that inserts
  only the final transcript.

### Changed

- `models/controller.py auto_assign_language` now fills the `ml` slot when
  a multilingual model is installed.
- The Models dialog now has an explicit Multilingual active-model selector.
- The `.deb` dependency set includes the Nemotron runtime extra, so packaged
  installs can use Nemotron without a manual `pip install`.

### Fixed

- Nemotron recognizer creation was unreachable after the missing-file error
  branch, so installed Nemotron models could never load correctly.
- The Models dialog warns before downloading a Nemotron model when
  `sherpa_onnx` is missing in source installs instead of failing only when
  recording starts.
- Model download rows reserve stable space for status/progress controls and
  keep the list scrollbar visible while a download is queued or running.

## [Unreleased]

### Fixed

- **Crash on KDE Wayland/NVIDIA (field coredump):** the evdev hotkey backend's
  hotplug rescan re-opened every input device every two seconds and leaked the
  file descriptors. With the double-tap hotkey active the process ran out of
  descriptors within minutes — surfacing as `QWaylandMimeData: pipe2() failed`
  spam and then a native abort inside NVIDIA EGL `swapBuffers`. The rescan is
  now keyed by device path, opens only new devices, and closes unplugged ones;
  a unit-tested `_sync_devices` helper guards against regression, and an
  open-fd watchdog logs the descriptor count every minute on Linux.
- Portal hotkey backend: the D-Bus signal subscription now tries the bare slot
  signature first (PySide6 6.11 rejects the C++ `SLOT()`-prefixed form with
  "wrong argument values"), keeping the prefixed form as a fallback.
- Proofread level "Light" showed as "Ljust" (bright) in Swedish — the
  disambiguated translation entry was misfilled; it now reads "Lätt".
- Translation update tooling missed top-level modules (tray, app), which
  silently dropped their Swedish strings from the .ts file.

### Changed

- Debian upgrades now reuse the existing `/opt/viska/venv` when the packaged
  Python dependency set has not changed, installing only the updated Viska wheel.
  This avoids re-downloading the large PySide/Whisper dependencies on ordinary
  test-build upgrades.
- Scrollable app views now use a persistent Viska-styled scrollbar so Settings,
  Models, History, provider lists and proofreading previews are visibly scrollable.
- Models, History, Help, About and Settings now live under one menu button so
  the main window footer is less crowded.
- The Models dialog shows immediate queued/downloading/verifying status for
  downloads, including an indeterminate progress bar before byte progress arrives.
- Settings now expose local transcription acceleration control: Auto, CPU only,
  or NVIDIA CUDA, with clearer notes about CPU fallback and AMD/Intel Vulkan builds.
- Whisper Small EN is now marked as the recommended English local model.
- Dialogs are movable (drag the title bar), re-center on every open, never
  exceed the window height, and got roomier padding; the Settings and
  System-wide dictation dialogs scroll instead of clipping their content.
- Proofreading settings show the full bundled prompt in a wrapped, scrollable
  preview instead of hiding it in a placeholder line.
- Proofreading settings now have two clearly labelled model fields: "Local
  model (Ollama)" used by the Local button and "Cloud model" used by the Cloud
  button — one shared field meant a cloud model name broke local proofreading.
- Tray badge uses two colors only: Viska mint when not recording (including
  while transcribing) and pulsing red while the microphone is live — the amber
  "transcribing" state read as an unexplained warning.

### Added

- Curated Models view + GPU support (S5-7): a Models dialog groups the catalog by
  language (Swedish specialists first) with plain-language blurbs in English and
  Swedish, size, Recommended/GPU badges, download with progress/cancel, and remove.
  Three English-specialist models (whisper tiny.en/base.en/small.en, pinned) join the
  catalog. GPU detection picks NVIDIA (CUDA) automatically for faster-whisper via the
  new `[cuda]` extra — any CUDA failure falls back to CPU silently — and surfaces the
  Vulkan source-build instructions for AMD/Intel. Onboarding recommends the GPU-ready
  CT2 format on NVIDIA machines.
- Language switching (S5-8): a language→model map (generic underneath, sv/en in the
  UI) drives both model choice and transcription language. Toggle via the footer chip
  (bottom right), Ctrl+L, or the tray menu; the tray icon itself now shows SV/EN in
  the state color so the active dictation language is visible even with the window
  closed, and blind toggles confirm with a notification. Freshly downloaded models
  auto-fill empty language slots.

- Installable deb (S5-2): `packaging/deb/build_deb.py` builds an Architecture:all
  package with no dpkg tooling (pure Python, runs on the macOS dev box). It ships the
  wheel + desktop integration; postinst creates `/opt/viska/venv` and installs the
  `[stt,vad,linux]` extras from PyPI. App icon added (also used by the desktop file).

### Fixed (0.5.6 — Swedish-layout injection corruption + double-tap behavior)

- **Garbled characters when typing into other windows** ("I'm" became "Iäm",
  "?" became "_"): `ydotool type` emits raw keycodes that assume a US keyboard
  layout. ydotool delivery now always goes clipboard + synthetic Ctrl+V — the only
  layout-independent path. The transcription itself was always correct.
- **Single Ctrl press stopped a double-tap recording**: the bare-modifier hold
  detector listened on the same key, so holding Ctrl ≥0.25 s armed push-to-talk and
  its release stopped dictation. The evdev backend is double-tap only now: double-tap
  starts, double-tap stops, regardless of which window has focus.
- Default push-to-talk combo is now **Ctrl+Shift+Space** (existing installs keep
  their saved combo — change it under Settings → Hotkeys).

### Added (0.5.5 — hotkey settings + big everyday controls)

- **Hotkeys are finally configurable in the app**: Settings → Hotkeys has the global
  on/off switch, editable combos for toggle (default Ctrl+Alt+D) and push-to-talk
  (default Ctrl+Alt+Space — hold to speak, release to transcribe and deliver), and the
  VocaLinux-style double-tap option with key choice (Ctrl/Alt/Shift, Ctrl default)
  behind its consent screen. Changes re-probe the backend ladder immediately.
- **Big everyday controls at the top**: a large SV⇄EN language switcher (rotates
  between your primary models per language — set those under Models → Active models),
  plus large copy-all and clear buttons flanking the record button. The small
  bottom-row controls remain.

### Added (0.5.4 — brand color + proofreading workflow)

- **Viska mint**: a unique brand color (#14a06e light / #3ddc97 dark) across the app
  icon, tray badge, record button, chips and accents — instantly recognizable in the
  system tray. The desktop accent color no longer overrides it.
- **Local vs cloud proofreading per take**: two quick buttons — "Proofread locally"
  (Ollama, nothing leaves the machine) and "Cloud proofread" (the provider chosen in
  Settings: OpenRouter/OpenAI/Anthropic) — pick per dictation based on sensitivity.
  Auto-proofread-after-dictation always runs locally.
- **Prompt editor**: Settings → Proofreading shows the actual prompt sent to the model
  (the bundled Light/Standard/Rewrite prompts double as the predefined dropdown) and a
  free-text override with a reset button. Custom prompts flow to every provider.
- Dialog overhaul: all dialogs share an elevated rounded card on a dimmed backdrop
  (they used to blend into the window), the base font is one point larger, and
  paddings grew throughout — addressing the "too tight, too tiny" field feedback.

### Fixed (0.5.3 — third field round)

- **Transcribed text appeared twice when dictating in-app**: the output router typed
  the transcript into the focused window — which was Viska's own editor. The router now
  skips system delivery while Viska's window is active (the editor already shows the
  text); dictation into other windows is unaffected, and the clipboard half of
  "type and copy" still copies.
- **Download indicator finally instant**: the bar appeared only once progress signals
  arrived; it is now driven by the download state itself, shows immediately on click
  (indeterminate until the first bytes land) and displays the percentage.
- **Proofreading settings are discoverable**: provider (Ollama by default), model
  override and auto-proofread level now live in Settings → Proofreading — previously
  they were hidden inside the preview dialog (which is now preview-only).
- Models dialog reorganized: one card per model with badges and a single action/
  progress line, an "Active models" section for the language mapping, and recommended
  models sorted first within each group.

### Fixed (0.5.2 — exit segfault)

- **Coredump on every exit (KDE Wayland/PipeWire)**: QtMultimedia's PipeWire engine
  segfaulted in `pw_stream_disconnect` when the QApplication destructor ran during
  interpreter-exit cleanup. The sound-cue effects are now destroyed on aboutToQuit and
  `main()` tears the QApplication down explicitly while Python is fully alive. Startup
  failures are also fenced and logged instead of cascading into the same teardown path.
- The Quick Controls style is now Fusion everywhere (ships with Qt, respects our
  palette); `org.kde.desktop` cannot load into the PyPI PySide6 build and is no longer
  attempted.

### Fixed (0.5.1 — first Kubuntu field test)

- **Portal hotkey crash on KDE Wayland**: the GlobalShortcuts backend used a
  QDBusConnection.connect overload that does not exist in PySide6 (now the
  receiver+SLOT form) and passed plain Python structures to BindShortcuts (now built
  via QDBusArgument, with failure degrading to an unavailable status + the
  `viska --toggle` hint). HotkeyManager additionally fences every backend probe/start —
  a crashing backend can never take the app down again.
- **Swedish translation missing on system installs**: `.qm` files compile on demand,
  but `/opt/viska` is root-owned so the compile failed silently. Compiled translations
  now land in the user cache dir when the package dir is read-only.
- **Invisible download progress/failures**: per-chunk progress signals rebuilt the
  whole Models list thousands of times (frozen indicator) — now throttled to whole
  percents with a visible % label; failed/canceled states render in the dialog with
  a Try again button; and the app finally logs (stderr + rotating file in
  `~/.local/state/viska/viska.log`), including download failures and hotkey ladder
  decisions.
- UI polish from field feedback: real application/window icon (bundled), larger
  margins, and a cleaner footer toolbar (flat buttons, no "…" pile).
- UI restructure (second feedback round): a Settings dialog gathers Appearance
  (theme + UI language), microphone test, system-wide setup, cloud providers and
  usage — the main window keeps only the everyday tools (Models, History, Settings).
  Version number shown bottom right; the editor sits in a rounded card; the window
  defaults to 780×580 and the edit-button row wraps. Under Plasma the app now uses
  KDE's native qqc2-desktop-style (Breeze controls) when installed — the deb
  recommends `qml6-module-org-kde-desktop`. The Settings dialog also shows the log
  file path for easy bug reports.

### Fixed

- The `models/` gitignore pattern (meant for runtime artifacts) silently excluded the
  entire `src/viska/core/models/` package from git — catalog, downloader and registry
  were never committed. The pattern is now root-anchored and the package is tracked;
  ruff (which respects gitignore) lints it for the first time.

- faster-whisper engine (S5-1): optional `[ct2]` extra with kb-whisper tiny + small CT2
  catalog entries; the catalog/downloader/registry now handle multi-file (directory)
  models with per-file pinning. Verified end-to-end against kb-whisper-tiny CT2.
- History panel (S5-3): opt-in local store with retention setting and purge.
- Packaging groundwork (S5-2, authored — VM build verification pending): Flatpak
  manifest (portal-first, ydotool socket caveat documented), desktop file, AppStream
  metainfo, deb packaging plan. Release checklist in docs/RELEASE.md (S5-6 groundwork).
- Keyboard shortcuts (S5-5 groundwork): Ctrl+D toggle dictation, Ctrl+P proofread,
  Ctrl+Shift+C copy all. Version bumped to 0.5.0.dev0 to reflect the M4 content level.
- Proofreading (M4, S4-1–S4-5): Ollama is the local default (gemma3, no key, no cloud);
  OpenRouter, OpenAI and Anthropic ride the same provider interface with keys from the
  keyring. Three levels — Light (spelling+punctuation), Standard (grammar+fluency),
  Rewrite (clarity+intent) — with bundled English and Swedish prompts, temperature 0 and
  a minimal-edit instruction. Responses stream live into the preview; the result shows
  as a word-level diff with accept/reject before anything touches the editor. Optional
  auto-proofread-after-dictation per level (rejecting keeps the raw dictation). Token
  usage and exact OpenRouter costs flow into the opt-in usage tracker.
- Usage tracking + dashboard (S3-3/S3-5): opt-in local SQLite tracker (audio seconds,
  tokens, exact provider-reported costs per provider/model/day) with a dashboard dialog:
  per-day rows, estimates marked with ≈, total in USD/SEK/EUR with the rate date shown,
  pricing-snapshot disclaimer, and a delete-all button. Pricing lives in
  `pricing.json` as integer µUSD (user-overridable via `pricing.user.json`).
- Currency (S3-4): frankfurter.dev (ECB) primary, open.er-api.com fallback, daily cache,
  stale-cache marking when offline; conversion is display-only.
- Engine selector + cloud dictation (S3-6): pick Local or any cloud provider with a
  stored key directly in the main window; an explicit "cloud"/"moln" badge shows while
  a cloud engine is selected. The dictation pipeline builds the cloud engine on demand
  (key from the keyring), reuses it between utterances, unloads on switch, and feeds
  the usage tracker when tracking is on.
- Secrets + provider UI (S3-2): API keys live only in the system keyring (KWallet /
  Secret Service / macOS Keychain via `keyring`); the Cloud providers dialog stores,
  replaces, removes and tests keys per provider (async "test connection" with result
  feedback), shows only a has-key flag (never the key) and warns when no keyring
  backend exists.
- Cloud engine framework (S3-1): one OpenAI-compatible code path serves Groq, OpenAI and
  OpenRouter via base-URL swap; dedicated adapters for Deepgram, ElevenLabs, Mistral,
  xAI (own /v1/stt endpoint) and Gemini (token-priced generateContent). Shared plumbing:
  PCM16 WAV encoding, retries with backoff on transport errors/5xx, 25 MB upload guard,
  auth-failure hints, per-request usage capture (audio ms, tokens, and OpenRouter's
  exact `usage.cost` converted to integer µUSD). Cloud engines run only on explicit
  user selection.
- Onboarding v2 (S2-5): the wizard gains a system-setup page summarising hotkey and
  injection status, and the system dialog shows the full injection ladder live plus a
  "try it here" field that sends a test phrase through the output router after a short
  focus delay.
- Injection ladder + output modes (S2-3/S2-4, code complete — VM verification pending):
  ydotool (ASCII typed directly, non-ASCII via clipboard + synthetic Ctrl+V) → IBus
  (engine arrives with the VM bring-up) → wtype (wlroots only) → xdotool (X11 only) →
  clipboard + notification. Startup probes, runtime fallback with status demotion and
  upward recovery after a cool-down. Output modes: type into the focused window /
  clipboard only / both / in-app only; failed typing falls back to the clipboard with a
  notification that also covers the terminal Ctrl+Shift+V caveat — dictated text is
  never lost silently.
- Hotkey backends (S2-1/S2-2, code complete — Kubuntu VM verification pending): portal
  GlobalShortcuts (toggle + push-to-talk via Activated/Deactivated), X11 pynput grab,
  and the opt-in evdev backend with purity-checked double-tap (a foreign key between
  taps aborts — no more Ctrl+C,Ctrl+V false triggers) and bare-modifier hold PTT.
  HotkeyManager probes the ladder, runs the best backend and surfaces per-backend
  status. Defaults: toggle Ctrl+Alt+D, PTT Ctrl+Alt+Space. The evdev opt-in sits behind
  an explicit consent screen that names the keylogging-equivalent capability plainly and
  shows the input-group setup commands; the system dialog lists live backend statuses
  with fix hints and a re-check button.
- Onboarding v1 (S1-7): first-run wizard — pick the UI language, get a model
  recommendation from detected RAM + language (kb-whisper-small is the Swedish default),
  download it with live progress/cancel/retry, then start the first dictation.
- Dictation workspace (S1-6): record button with a level-reactive state ring, live
  partial text while transcribing, editor with copy/cut/clear/undo, auto-copy-to-
  clipboard option, start/stop/error audio cues and a transcript-ready notification when
  the window is in the background. The dictation pipeline (recorder → VAD auto-stop →
  whisper.cpp on a worker thread) now backs the record button, tray, CLI and D-Bus verbs.
- Download manager (S1-5): serial queue with live progress and cancel, HTTP Range resume
  (interrupted/canceled downloads keep their `.part` and continue later; servers that
  ignore Range trigger a clean restart), mandatory sha256 verification against the
  catalog pin (mismatch deletes the file), zip unpack support, and registry registration
  in the XDG data dir (or the `models_dir` override).
- Model catalog v1 (S1-4): `src/viska/data/models.json` with 11 pinned entries — KBLab
  kb-whisper tiny→large (GGML q5_0, Apache-2.0, Swedish; small is the recommended
  default) plus multilingual Whisper tiny→large-v3-turbo and distil-large-v3 (en, MIT).
  Every entry pins a commit URL, sha256, byte size and license, all fetched from the
  Hugging Face API on 2026-06-12. `models.user.json` in the XDG config dir merges over
  the bundled catalog by id; invalid entries are reported, never fatal.
- STT engines (S1-3): `STTEngine` ABC (load/unload lifecycle, language hint, streaming
  segment callback) and the whisper.cpp engine via pywhispercpp with thread-count control
  and central non-speech-token filtering. Verified end-to-end against kb-whisper-tiny
  with a Swedish test phrase.
- VAD (S1-2): Silero ONNX (v5.1.2, pinned sha256) through the optional `[vad]` extra with
  an amplitude-threshold fallback that always works; configurable silence auto-stop that
  never fires before the user has started speaking.
- Audio capture (S1-1): sounddevice/PortAudio recorder with device picker, 16 kHz mono
  pipeline with resampling, live level meter and a "test your microphone" dialog. The
  audio stack is the optional `[stt]` extra; without it (or without a microphone) the
  dialog explains why instead of crashing. Audio is processed in memory only.

- Project bootstrap: roadmap (M0–M5 toward 1.0), architecture and research documentation,
  GPL-3.0 license, Python package scaffold with `viska` entrypoint, CI workflow.
- App shell (S0-1): Qt Quick main window, system tray icon with state menu (app degrades
  gracefully when no tray is available), and a single-instance guard — a second launch
  focuses the running instance via a per-user local socket.
- Settings service (S0-2): schema'd dataclass persisted as JSON in the XDG config dir
  (`~/.config/viska/config.json` on Linux), atomic writes, per-field validation with
  fallback to defaults, corrupt files backed up instead of crashing, Qt change signals
  exposed to QML as `settingsService`.
- Theming (S0-3): dark / light / follow-system with a custom palette, live switching from
  the settings and from desktop scheme changes; under KDE Plasma the scheme and accent
  color are picked up from kdeglobals. Theme selector in the main window.
- i18n (S0-4): QTranslator plumbing with English source strings and a complete Swedish
  translation (enforced by a test), auto-selection from the session locale, manual
  override in the main window, live retranslation of QML and tray. `.qm` files compile
  on demand from the committed `.ts` sources.
- CI (S0-6): the workflow installs the Qt system libraries PySide6 needs on the Ubuntu
  runners; the full gate is verified locally on Python 3.11 and 3.13. (The Actions run
  itself is pending a GitHub remote.)
- D-Bus + CLI (S0-5): session-bus service `se.idealvision.viska` exporting
  Toggle/StartListening/StopListening/ShowSettings, the State property and the
  StateChanged signal; CLI verbs `viska --toggle | --start | --stop | --settings` reach
  the running instance via D-Bus with a local-socket fallback (also the GNOME-<48 hotkey
  path). A missing session bus degrades gracefully and is reported, never fatal.
