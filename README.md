<p align="center">
  <img src="docs/images/viska-banner.png" width="820" alt="Viska. You speak. Viska types. Mac, Windows, Linux and Android.">
</p>

<p align="center"><strong>Private dictation for your computer and your phone.</strong><br>
Free and open source. Your voice stays on your own devices.</p>

<p align="center">
  <a href="https://getviska.app/#download"><strong>Download</strong></a> ·
  <a href="https://getviska.app/">Website</a> ·
  <a href="https://github.com/aeonmediagroup/viska-voice">Viska Voice for Android</a> ·
  <a href="https://getviska.app/about/#support">Support the project</a>
</p>

*Viska* is Swedish for "whisper". Press a key or tap the microphone, say what you want to write,
and Viska puts the text where your cursor is, in any app. Most dictation tools send your voice to
someone else's data centre. Viska turns speech into text on your own computer, on your own phone,
or on your own GPU at home.

<table>
  <tr>
    <td width="72%" valign="top">
      <img src="docs/images/viska-desktop.webp" alt="The Viska window with a finished dictation, ready to proofread">
    </td>
    <td width="28%" valign="top">
      <img src="docs/images/viska-voice-phone.webp" alt="Viska Voice on Android, set to transcribe on the phone with a Swedish and an English speech model">
    </td>
  </tr>
  <tr>
    <td valign="top"><strong>On your computer.</strong> Mac, Windows and Linux. Dictate into any app with a
    double-press of a key.</td>
    <td valign="top"><strong>On your phone.</strong> Viska Voice types in any Android app, offline or through
    your own computer.</td>
  </tr>
</table>

## Speak freely

People speak differently when they know someone is listening. They hesitate, soften their words,
leave things out. Most voice tools send every word you say to a server you do not control. Viska is
built on the opposite idea: your drafts, your half-formed thoughts and your honest opinions become
text on your own computer or phone, and no one else hears them. We see that as part of free speech:
not only the right to say something in public, but the freedom to think out loud in private first.

*Viska* means whisper, and you whisper to someone you trust. With Viska, that is your own device.

<p align="right"><em>To speak freely is free speech.</em></p>

## Made for everyone, built on Linux first

We build on Linux first because we believe in open source and free operating systems, and every
feature has to work there. But Viska is for anyone who would rather not hand their voice to a
large cloud service: on a Mac, on a Windows PC, on an Android phone, and soon on an iPhone. You
should not have to give up your privacy to talk to your computer.

## What it does

- **Dictate into any app.** Double-press a modifier key (or choose your own shortcut), speak and
  stop. The text is typed or pasted into the window you were in.
- **Runs on your own hardware.** Whisper, KB-Whisper (the best models for Swedish) and Cohere
  Transcribe 2 run locally on the CPU, Apple Silicon, NVIDIA or AMD. No account, no
  subscription, no telemetry.
- **Your phone, too.** Viska Voice is a voice input for Android. It transcribes on the phone
  itself, or sends the audio over an encrypted connection to the GPU in your own computer.
- **One GPU for all your devices.** Turn on host mode and let your laptop and your phone use the
  graphics card in your desktop, through your own private network
  ([host mode guide](docs/HOST_MODE.md)).
- **16 languages.** Switch with a double-press of the right modifier, or let Viska detect the
  language.
- **Proofreading that keeps your voice.** *Grammar* fixes spelling and punctuation. *Intuitive*
  removes filler words and false starts and turns spoken sentences into written ones. Run it
  locally with Ollama, or in the cloud with providers that keep no copy of your text
  ([guide](https://getviska.app/proofreading/)).
- **Written your way.** Replacements, names and terms, spoken punctuation and per-app styles.
- **Meetings and files.** Transcribe recordings and videos, with speakers labelled
  *Person 1*, *Person 2*.
- **Rewrite and translate.** Select text, say "make it shorter" or "in English", and Viska
  replaces the selection.

## Get Viska

| Where | What you get | Guide |
|---|---|---|
| macOS 13+ (Apple Silicon) | Signed and notarised app | [macOS setup](https://getviska.app/macos-setup/) |
| Windows 11 (x64) | Installer (preview) | [Windows setup](https://getviska.app/windows-setup/) |
| Debian, Ubuntu, Kubuntu | `.deb` package | [Linux setup](https://getviska.app/linux-setup/) |
| Arch Linux, Omarchy | `.pkg.tar.zst` package | [Linux setup](https://getviska.app/linux-setup/) |
| Android 9+ | Viska Voice app | [Viska Voice](https://getviska.app/voice/) |

Everything is on **[getviska.app](https://getviska.app/#download)**, with a SHA-256 checksum for
every download. The first start walks you through the microphone, the shortcut and a speech
model for your language.

Viska Voice is on its way to Google Play, and an iPhone app for the App Store is planned. Until
then, Android users can install the app straight from the website.

## The Viska family

| Project | What it is |
|---|---|
| **Viska** (this repository) | The app for macOS, Windows and Linux |
| [Viska Voice](https://github.com/aeonmediagroup/viska-voice) | Voice input for Android phones, on the phone or through your own computer |
| [Viska Server](https://github.com/aeonmediagroup/viska-server) | Speech-to-text and proofreading service for a Linux GPU machine |
| [Viska Brev](https://github.com/aeonmediagroup/viska-brev) | Thunderbird extension that proofreads email drafts |

## Build from source

Viska is Python 3.11+ with PySide6 (Qt Quick).

```sh
git clone https://github.com/aeonmediagroup/viska.git
cd viska
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[stt,dev]"
viska
```

Run the checks before you send a change:

```sh
ruff check . && mypy src && QT_QPA_PLATFORM=offscreen pytest
```

Packaging scripts for every platform live in [`packaging/`](packaging/). Linux details, including
NVIDIA acceleration, are in [`docs/LINUX.md`](docs/LINUX.md). Architecture notes are in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and the plan ahead in
[`docs/ROADMAP.md`](docs/ROADMAP.md).

## Contributing

Bug reports, ideas, translations and pull requests are welcome. Start with
[CONTRIBUTING.md](https://github.com/aeonmediagroup/.github/blob/main/CONTRIBUTING.md), and use
the issue templates so we get what we need to help. Please report security problems privately,
as described in [SECURITY.md](https://github.com/aeonmediagroup/.github/blob/main/SECURITY.md).

## Support the project

Viska is free, and it stays free. If it saves you time, you can support its development
through [getviska.app](https://getviska.app/about/#support), with a one-off or a monthly gift.

## License

GPL-3.0-only. See [LICENSE](LICENSE).

<sub>Viska is developed by Per Markus Andersson in Sweden and published by Aeon Media Group AB.</sub>
