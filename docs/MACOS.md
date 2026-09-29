# macOS development status

Viska's macOS port is an early, source-run implementation. It is not a renamed Linux
build: macOS has its own global-hotkey backend, privacy guidance, keyboard conventions,
recording overlay, and clipboard-first output path. There is no signed, notarized `.app`
bundle yet.

## Implemented in the first port slice

- A clean double-tap of left `Command` is enabled by default to toggle recording. On a PC
  keyboard connected to a Mac, this is the left Windows/Meta key.
- A passive Quartz event tap listens for that gesture. Double-left-Command toggles recording;
  a second double-left-Command stops recording and starts
  transcription.
- Key chords do not count as clean Command taps. For example, normal `Command+C` then
  `Command+V` use must not toggle dictation.
- The configurable `Command+Shift+D` global shortcut remains available as a fallback.
- A compact, non-activating, always-on-top status overlay is shown while Viska is recording
  or transcribing, even when another app has focus.
- Finished text uses the macOS clipboard path and is ready for `Command+V` by default.
  An explicit **Auto-paste after background dictation** setting can use the
  Accessibility-backed paste backend. It records the external frontmost app when
  recording stops, checks that it is still frontmost, never pastes while Viska
  is active, and refuses detectable secure fields. Any failed check leaves the
  final text on the clipboard and shows a notification.
- The menu-bar tray, system theme, Keychain-backed secrets, local models, cloud providers,
  proofreading, history, and usage views reuse the cross-platform Qt application.

## Install and run from source

Python 3.11 or newer is required.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,stt,vad,macos,host]"
viska
```

For practical Finder/Dock testing, build the local unsigned bundle:

```sh
uv pip install --python .venv/bin/python "pyinstaller>=6.14"
.venv/bin/python packaging/macos/build_app.py
open "dist/macos/Viska Dev.app"
```

The ignored build output is `dist/macos/Viska Dev.app`. It uses the development-only
bundle identifier `se.idealvision.viska.dev`; see `packaging/macos/README.md`.

During source development, macOS may attribute privacy access to the launching Terminal,
Python executable, or IDE instead of to Viska. A packaged app will receive its own stable
privacy identity.

## Required macOS privacy access

### Input Monitoring

The Quartz backend is a passive listener: it observes the selected global gestures but
does not modify or suppress keyboard events. Apple exposes passive and active event-tap
modes separately; Viska uses the listen-only mode.

1. Open Viska's **System-wide dictation** dialog.
2. Choose **Request Input Monitoring**.
3. If macOS does not add or enable the current executable automatically, open
   **System Settings → Privacy & Security → Input Monitoring**.
4. Enable Viska. For a source run, enable the Terminal, Python executable, or IDE that
   macOS identifies.
5. Fully quit and restart that process, then choose **Re-check**.

Viska checks permission with `CGPreflightListenEventAccess` before creating the event tap.
If permission is absent or the optional Quartz bridge is not installed, the backend stays
unavailable and reports a concrete fix instead of silently accepting the shortcut.

### Microphone

macOS asks for microphone access when the recorder first opens an input device. A future
`.app` bundle must include a user-facing `NSMicrophoneUsageDescription`; this is a release
blocker, not something a source checkout can validate completely.

### Accessibility and synthetic input

Auto-paste is off by default. When enabled, Viska requests the separate
event-posting Accessibility permission (`CGPreflightPostEventAccess` /
`CGRequestPostEventAccess`); this is distinct from Input Monitoring, which is
still used only by the passive hotkey listener. Use **Request Accessibility**
and **Open Accessibility Settings** in System-wide setup, then **Re-check**.

## Fallbacks

`Command+Shift+D` remains available if the default double-left-Command gesture becomes
unreliable because another utility consumes it:

1. Disable double-left-Command and use the configurable `Command+Shift+D` shortcut.
2. Or disable Viska's global listener and create a macOS Shortcut/Quick Action that runs
   `viska --toggle`. This sends the verb to the already-running Viska instance through its
   local socket and does not require Viska to monitor the keyboard.
3. The main record button and menu-bar item remain available without global keyboard
   access.

## Verification

Cross-platform logic is covered by unit tests. The native pass must also be performed on
real macOS hardware:

- [ ] Deny Input Monitoring: Viska starts, reports the missing permission, and the record
      button still works.
- [ ] Grant Input Monitoring and restart: backend reports active.
- [ ] `Command+Shift+D` toggles recording; the overlay appears without stealing focus.
- [ ] `Command+C`, `Command+V`, Command+Shift chords, and held Command never trigger
      dictation.
- [ ] Double-left-Command starts and stops recording cleanly.
- [ ] Finished Swedish text is present on the clipboard and pastes with `Command+V`.
- [ ] With Auto-paste enabled, a normal external field receives one paste; changing
      focus, focusing Viska, denying Accessibility, or selecting a secure field leaves
      the text on the clipboard without injecting it.
- [ ] Revoking Input Monitoring degrades safely after restart.
- [ ] Microphone denial becomes a recoverable recorder error with a useful hint.

## Packaging work still required

- Build a universal or architecture-specific `.app` with a stable bundle identifier.
- Add and localize `NSMicrophoneUsageDescription`.
- Decide sandbox and hardened-runtime policy, then define only the entitlements that the
  chosen distribution channel requires.
- Sign with Developer ID, notarize, staple, and validate on a clean macOS account.
- Verify update strategy, model storage, Keychain identity, menu-bar behavior, Dock
  behavior, launch at login, and uninstall/privacy-reset instructions.

Apple references:

- <https://developer.apple.com/documentation/coregraphics/cgevent/tapcreate%28tap%3Aplace%3Aoptions%3Aeventsofinterest%3Acallback%3Auserinfo%3A%29>
- <https://developer.apple.com/documentation/coregraphics/cgpreflightlisteneventaccess%28%29>
- <https://developer.apple.com/documentation/BundleResources/Information-Property-List/NSMicrophoneUsageDescription>
