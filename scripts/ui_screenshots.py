"""Offscreen screenshots of Viska windows for the website (dev helper).

Usage (keyring disabled so no keychain prompt appears):
  PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring QT_SCALE_FACTOR=2 \
  VISKA_SAMPLE_TEXT="..." QT_QPA_PLATFORM=offscreen \
  .venv/bin/python scripts/ui_screenshots.py OUT_DIR light|dark en [settings SCROLL_Y|onboarding]
"""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

from PySide6.QtCore import QObject, QTimer, qInstallMessageHandler
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

warnings: list[str] = []


def handler(mode: Any, context: Any, message: str) -> None:
    if "qml" in message.lower() or "Main.qml" in message or "TypeError" in message \
            or "ReferenceError" in message or "Binding" in message:
        warnings.append(message)


qInstallMessageHandler(handler)
QQuickStyle.setStyle("Fusion")
app = QApplication(["viska"])

from viska.app import ViskaShell  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/viska-shots")
out.mkdir(parents=True, exist_ok=True)
theme = sys.argv[2] if len(sys.argv) > 2 else "light"
ui_lang = sys.argv[3] if len(sys.argv) > 3 else "en"
onboarding = len(sys.argv) > 4 and sys.argv[4] == "onboarding"

with TemporaryDirectory() as tmp:
    settings = SettingsService(Path(tmp) / "config.json", parent=app)
    s = cast(Any, settings)
    s._settings.models_dir = str(Path.home() / "Library/Application Support/viska/models")
    s.hotkeysEnabled = False
    s.onboardingDone = not onboarding
    s.welcomeSeen = not onboarding
    s.theme = theme
    s.language = ui_lang
    if ui_lang == "en":
        s._settings.language_models = {"en": "whisper-small-en-ggml-q5",
                                       "sv": "kb-whisper-small-ggml-q5"}
        s._settings.language_favorites = ["en", "sv"]
        s._settings.active_language = "en"
    shell = ViskaShell(app, settings=settings, with_tray=False, start_hotkeys=False,
                       data_dir=Path(tmp))
    root = shell.engine.rootObjects()[0]
    import os
    sample = os.environ.get("VISKA_SAMPLE_TEXT")
    if sample:
        editor = root.findChild(QObject, "editor")
        if editor is not None:
            editor.setProperty("text", sample)
    shots: list[tuple[str, Any]] = [("main", root)]
    if not onboarding:
        for name in ("settingsDialog", "modelsDialog"):
            win = root.findChild(QObject, name)
            if win is not None:
                from PySide6.QtCore import QMetaObject
                if not QMetaObject.invokeMethod(win, "open"):
                    win.setProperty("visible", True)
                win.setProperty("width", 820 if name == "settingsDialog" else 900)
                win.setProperty("height", 680 if name == "settingsDialog" else 700)
                shots.append((name, win))

    def grab_onboarding(step: int = 0) -> None:
        overlay = root.findChild(QObject, "onboardingOverlay")
        if overlay is None:
            print("no overlay objectName")
            app.quit()
            return
        overlay.setProperty("step", step)
        def shot() -> None:
            root.grabWindow().save(str(out / f"onboarding-{step + 1}-{theme}-{ui_lang}.png"))
            if step < 4:
                grab_onboarding(step + 1)
            else:
                app.quit()
        QTimer.singleShot(300, shot)

    def grab() -> None:
        if onboarding:
            grab_onboarding(0)
            return
        for name, win in shots:
            image = win.grabWindow()
            image.save(str(out / f"{name}-{theme}-{ui_lang}{'-onb' if onboarding else ''}.png"))
        if not onboarding:
            settings_win = root.findChild(QObject, "settingsDialog")
            flick = settings_win.findChild(QObject, "settingsFlick") if settings_win else None
            if flick is not None:
                flick.setProperty("contentY", int(sys.argv[5]) if len(sys.argv) > 5 else 1350)
                QTimer.singleShot(400, lambda: (
                    settings_win.grabWindow().save(
                        str(out / f"settingsDialog-proofread-{theme}-{ui_lang}.png")),
                    app.quit()))
                return
        app.quit()

    QTimer.singleShot(1500, grab)
    app.exec()

print("QML warnings:", len(warnings))
for w in warnings[:40]:
    print(" -", w[:300])
