"""Static UI guardrails for regressions that QML loading will not catch."""

import re
from pathlib import Path

MAIN_QML = Path("src/viska/ui/Main.qml")


def test_recording_save_picker_is_viska_themed() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert re.search(r"^\s*FolderDialog\s*\{", text, re.MULTILINE) is None
    assert "component ViskaFileDialog" in text
    assert "fileDialog.openSave" in text
    assert "fileDialog.openFolder" in text


def test_audio_import_uses_native_file_dialog() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert "import QtQuick.Dialogs" not in text
    assert "NativeDialogs.FileDialog" not in text
    assert "id: nativeAudioFileDialog" not in text
    transcribe_fn = text.split("function transcribeAudioFile()", 1)[1].split(
        "function scrollSettingsBy", 1
    )[0]
    assert "chooseAudioFileForTranscription" in transcribe_fn
    assert "fileDialog.openAudio" not in transcribe_fn
    assert "function openAudio" not in text


def test_auto_copy_is_not_in_main_action_grid() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    action_grid = text.split("id: levelBox", 1)[0].rsplit("GridLayout {", 1)[1]
    assert "columns: width < 720 ? 2 : 5" in action_grid
    assert "Auto-copy" not in action_grid
    assert "Copy all" not in action_grid
    assert "Clear" not in action_grid


def test_auto_copy_lives_in_settings_not_main_menu() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    main_menu = text.split("id: mainMenu", 1)[1].split("ViskaDialog {", 1)[0]
    settings_dialog = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]
    assert "Auto-copy" not in main_menu
    assert "Auto-copy" in settings_dialog


def test_record_button_is_center_anchored_not_row_distributed() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    top_controls = text.split("id: topControls", 1)[1].split("visible: root.lastError", 1)[0]
    record_block = top_controls.split("id: recordButton", 1)[1].split("Rectangle {", 1)[0]
    assert "anchors.horizontalCenter: parent.horizontalCenter" in record_block
    assert "id: leftTopControls" in top_controls
    assert "id: rightTopControls" in top_controls


def test_settings_and_models_preserve_scroll_feedback() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings_start = text.split("id: settingsScroll", 1)[0]
    settings_block = text.split("id: settingsScroll", 1)[1].split("ColumnLayout {", 1)[0]
    models_block = text.split("id: modelsDialog", 1)[1].split("ViskaDialog {", 1)[0]
    assert "height: Math.min(root.height - 48, 540)" in settings_start
    assert "Flickable {" in settings_start.rsplit("ViskaDialog {", 1)[1]
    assert "ScrollBar.AlwaysOn" in settings_block
    assert "visibleModelRows" in models_block
    assert "refreshVisibleModelRows(true)" in models_block
    assert "model: modelsDialog.visibleModelRows" in models_block
    assert "modelScrollY" in models_block
    assert "restoringModelScroll" in models_block
    assert "onContentYChanged" in models_block


def test_model_download_progress_has_unknown_fallback() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    models_block = text.split("id: modelsDialog", 1)[1].split("id: modelDependencyDialog", 1)[0]
    assert "function progressStatus(row)" in models_block
    assert "if (!row.progressKnown)" in models_block
    assert 'qsTr("Downloading…")' in models_block
    assert "Downloading %1%" in models_block
    assert "!modelData.progressKnown" in models_block
