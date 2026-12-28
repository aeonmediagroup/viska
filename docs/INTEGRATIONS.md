# Desktop integration

## CLI controls

Start the desktop application with `viska`. A running instance accepts `viska --start`, `viska --stop`, `viska --toggle`, `viska --translate` (start or stop a dictation that is written in the language chosen under Settings → Hotkeys → Translate to), `viska --command` (start or stop Rewrite selection: the spoken instruction rewrites the text selected in another app), `viska --original` (copy the latest dictation as it was before proofreading), `viska --learn` (learn names from the text you have selected and corrected), and `viska --cancel` (discard the current recording). `viska --status` prints one JSON object with `state`, `language`, `engine`, and `version`. If no instance is running, it prints `{"state": "not_running"}` and exits with status 3; it never starts the application. Commands use D-Bus when available and the local socket otherwise.

To transcribe an audio or video file headlessly from the terminal without opening the GUI, use `viska meeting`:

```sh
viska meeting recording.mp4 --format md -o notes.md
```

## Linux status file and Waybar

On Linux, when `XDG_RUNTIME_DIR` is set, Viska atomically updates `$XDG_RUNTIME_DIR/viska/status.json` for each state and language change and removes it on exit. It contains only `text`, `alt`, `class`, and `tooltip`; dictated text is never written there.

```json
"custom/viska": {
  "exec": "cat \"$XDG_RUNTIME_DIR/viska/status.json\" 2>/dev/null || printf '{\"text\":\"\",\"alt\":\"not_running\",\"class\":\"not_running\",\"tooltip\":\"Viska: not running\"}'",
  "return-type": "json",
  "interval": 1
}
```

## Hyprland hold-to-talk and toggle

```ini
bind = SUPER, D, exec, viska --start
bindr = SUPER, D, exec, viska --stop
bind = SUPER SHIFT, D, exec, viska --toggle
```

Use `--cancel` to discard a recording instead of transcribing it. These bindings require the Viska desktop app to be running.
