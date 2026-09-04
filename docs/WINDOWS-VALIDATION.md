# Windows release validation

The downloadable 0.5.57 preview was a portable folder, not an installer. Its
archive contains Whisper/ggml, PortAudio, the Microsoft C runtime, Qt resources
and proofreading prompts. Their presence alone does not prove that they load
on a particular Windows computer. The original user report did not include an
error message, so it is not yet attributed to a specific defect.

A separate defect was reproduced in the current runtime: setting `sys.stderr`
to `None` (as in a PyInstaller windowed Windows process) makes
`pywhispercpp.utils.redirect_stderr(to=None)` raise `AttributeError` on
`sys.stderr.flush()` before model loading. The Windows bootstrap supplies safe
null output streams when those streams are absent. This reproduction does not
identify the earlier user's unspecified 0.5.57 error.

## Desktop acceptance checklist

Run on Windows 11 x64 as a standard user, without Python or development tools.
Record the Viska version and the Windows build number with the test result.

1. Download the installer, check its published SHA-256, and install it for the
   current user. Check the Start menu shortcut and optional desktop shortcut.
2. Start Viska from the Start menu. Download one recommended GGML model and
   select it. No API key should be required for local dictation.
3. Allow microphone access for desktop apps in Windows privacy settings. Make
   a recording in Viska and confirm that its transcript appears once.
4. Enable automatic paste under System-wide dictation. Leave text in Viska's
   editor, focus a normal, non-elevated Notepad window, then record and stop
   with the configured global shortcut. Repeat with a second sentence.
5. Confirm both new sentences reach Notepad once, Viska's editor is unchanged,
   and manual Ctrl+V pastes the newest transcript. Check Recent segments too.
6. Disable microphone access, try recording, and check that a useful error is
   displayed without freezing. Re-enable access and retry.
7. Import a short MP3 or M4A file. This should use the bundled FFmpeg program.
8. Close Viska, reinstall/update, and confirm that models and settings remain.
   Uninstall normally; confirm user data is retained and app shortcuts vanish.
9. Repeat installation to a path containing spaces and Swedish characters.

The portable ZIP requires the complete extracted folder, including `_internal`.
Do not test a detached EXE or launch it while browsing the archive in Explorer.

## Classify a failure before suggesting a workaround

- **Security block:** record the exact SmartScreen or antivirus message. An
  unsigned installer can still trigger a warning. Do not disable protection
  globally or ask users to ignore an unidentified warning.
- **Installation failure:** record the installer error and chosen destination.
- **Startup failure:** record the startup message and use its log-file location.
- **In-app failure:** use Help's diagnostic summary and record which action
  failed. Do not include recordings, transcripts or API keys in a bug report.

Native CI checks installation and the packaged QML/native inference paths.
It does not certify physical microphone capture, SmartScreen reputation or
foreground injection in a user's real desktop session.

## macOS performance reference (2026-09-04)

Measured on the development M4 with the existing KB Whisper Medium GGML Q5
model and the known 11-second whisper.cpp JFK sample. No personal audio was
used. The current engine reported `apple-metal`:

| Measurement | Result |
| --- | ---: |
| Model load into a fresh engine | 0.610 s |
| First inference | 1.061 s |
| Second inference, same loaded engine | 0.850 s |
| Process peak resident memory | 452 MiB |

This is a short-clip reference, not a broad accuracy or GPU benchmark. Model
load may benefit from the operating system's file cache. Both runs returned
nonempty text; no text was stored in this report. The existing engine was not
changed on the basis of this measurement.
