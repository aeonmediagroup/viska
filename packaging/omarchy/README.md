# Experimental Omarchy adapter

This adapter is experimental and has **not been tested on a real Omarchy installation**. It depends on an existing Viska installation and does not download or install packages.

Install manually by placing the three executable scripts in this directory on your `PATH` (for example in `~/.local/bin/`), then run `omarchy-install-dictation-viska`. This checks that `viska` and the adapter are available and selects `viska` through Omarchy's `omarchy-dictation-use` mechanism. `omarchy-dictation start`, `stop`, and `toggle` then delegate to the Viska CLI. Run `omarchy-remove-dictation-viska` to deselect the backend without uninstalling Viska or deleting its configuration.

Ensure that the Viska desktop application is running before using the start/toggle actions. Stop is harmless when it is not running. Omarchy's key bindings and backend Lua files are not modified by these scripts.
