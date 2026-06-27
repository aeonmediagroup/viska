"""Static UI guardrails for regressions that QML loading will not catch."""

import re
from pathlib import Path

MAIN_QML = Path("src/viska/ui/Main.qml")


def test_file_picker_is_viska_themed_not_native() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert "import QtQuick.Dialogs" not in text
    assert re.search(r"^\s*FileDialog\s*\{", text, re.MULTILINE) is None
    assert re.search(r"^\s*FolderDialog\s*\{", text, re.MULTILINE) is None
    assert "component ViskaFileDialog" in text


def test_auto_copy_is_not_in_main_action_grid() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    action_grid = text.split("id: levelBox", 1)[0].rsplit("GridLayout {", 1)[1]
    assert "columns: width < 720 ? 2 : 5" in action_grid
    assert "Auto-copy" not in action_grid
    assert "Copy all" not in action_grid
    assert "Clear" not in action_grid
