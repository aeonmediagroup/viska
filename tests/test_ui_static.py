"""Static UI guardrails for regressions that QML loading will not catch."""

import re
from pathlib import Path

import pytest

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
    # The native chooser only picks the file; the import dialog then asks
    # whether it becomes editor text or a meeting transcript.
    assert "root.dictation.chooseAudioFile(" in transcribe_fn
    assert "importChoiceDialog.openFor(selected)" in transcribe_fn
    assert "fileDialog.openAudio" not in transcribe_fn
    assert "function openAudio" not in text


def test_auto_paste_is_not_in_editor_toolbar() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    action_grid = text.split("id: editTools", 1)[1].split("id: meetingSlot", 1)[0]
    assert "id: levelBox" in action_grid
    assert "editor.undo()" in action_grid
    assert "editor.cut()" in action_grid
    assert "Auto-paste after background dictation" not in action_grid
    assert "Copy all" not in action_grid
    assert "Clear" not in action_grid


def test_auto_paste_lives_in_the_permission_list_not_main_menu() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    main_menu = text.split("id: mainMenu", 1)[1].split("ViskaDialog {", 1)[0]
    system_dialog = text.split("id: systemDialog", 1)[1].split("id: evdevConsent", 1)[0]
    permission_list = text.split("component PermissionList: ColumnLayout", 1)[1].split(
        "component ViskaFileDialog", 1
    )[0]
    typing = text.split("function typingStatus()", 1)[1].split("function hotkeyGuide()", 1)[0]
    assert "autoPaste" not in main_menu
    # The menu reaches the dialog directly, not only via Settings.
    assert "root.openSystemDialog(root)" in main_menu
    assert "PermissionList {" in system_dialog
    assert "settingsService.autoPaste = checked" in permission_list
    assert "outputRouter.requestMacOSAccessibility()" in permission_list
    assert "outputRouter.openMacOSAccessibilitySettings()" in permission_list
    assert "requestMacOSInputMonitoring()" in permission_list
    assert "openMacOSInputMonitoringSettings()" in permission_list
    assert '"macos-paste"' in typing
    # Granting Accessibility in the introduction turns automatic paste on once.
    assert "settingsService.autoPaste = true" in permission_list
    assert "if (!onboardingMode || !root.isMacOS)" in permission_list


def test_auto_copy_remains_in_settings_not_main_menu() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    main_menu = text.split("id: mainMenu", 1)[1].split("ViskaDialog {", 1)[0]
    settings_dialog = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]
    assert "Auto-copy" not in main_menu
    assert "Auto-copy" in settings_dialog


def test_auto_proofreading_is_configured_in_settings_not_qml_delivery() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    dictation_connections = text.split("target: root.dictation", 1)[1].split(
        "Connections {", 1
    )[0]
    settings_dialog = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]
    assert "onFinalText" not in dictation_connections
    # One switch, one shared mode and a local/cloud target (settings schema 12).
    assert "id: proofreadAutoSwitch" in settings_dialog
    assert "settingsService.proofreadAuto = checked" in settings_dialog
    assert "settingsService.proofreadLevel = currentValue" in settings_dialog
    assert "settingsService.proofreadTarget = currentValue" in settings_dialog
    assert "The provider's data and cost terms apply" in settings_dialog
    assert 'settingsService.proofreadLocalModel : "gemma4:e4b"' in settings_dialog
    assert "gemma3" not in text
    assert "proofreadController.cloudProviders" in settings_dialog
    assert "autoProofreadMode" not in text


def test_proofread_prompt_editor_shows_effective_prompt_and_global_override() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings_dialog = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]

    assert "id: bundledPromptFlick" not in settings_dialog
    assert "function syncProofreadPromptEditor()" in settings_dialog
    assert "? settingsService.proofreadCustomPrompt : bundledProofreadPrompt()" in settings_dialog
    assert "text === settingsDialog.bundledProofreadPrompt()" in settings_dialog
    assert (
        "onCurrentValueChanged() { settingsDialog.syncProofreadPromptEditor() }"
        in settings_dialog
    )
    assert "id: autoProofreadLevelBox" in settings_dialog
    assert "promptPreview(autoProofreadLevelBox.currentValue)" in settings_dialog
    assert "cursorVisible: activeFocus" in settings_dialog
    assert "replaces the bundled prompts for all levels" in settings_dialog
    assert "settingsService.proofreadCustomPrompt = \"\"" in settings_dialog


def test_record_button_is_center_anchored_not_row_distributed() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    top_controls = text.split("id: topControls", 1)[1].split("visible: root.lastError", 1)[0]
    record_block = top_controls.split("id: recordButton", 1)[1].split("Rectangle {", 1)[0]
    assert "anchors.horizontalCenter: parent.horizontalCenter" in record_block
    assert "id: leftTopControls" in top_controls
    assert "id: rightTopControls" in top_controls


def test_macos_uses_native_arrow_instead_of_qml_pixmap_cursors() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")

    assert (
        "readonly property int pointingCursorShape: isMacOS\n"
        "                                            ? Qt.ArrowCursor : Qt.PointingHandCursor"
        in text
    )
    assert (
        "readonly property int dragCursorShape: isMacOS ? Qt.ArrowCursor : Qt.SizeAllCursor"
        in text
    )
    cursor_bindings = re.findall(r"^\s*cursorShape:\s*(.+)$", text, re.MULTILINE)
    assert cursor_bindings == [
        "root.dragCursorShape",
        "root.pointingCursorShape",  # ChoiceCard
        "root.pointingCursorShape",  # ShortcutField's "Clear" link
        "root.pointingCursorShape",  # ShortcutField's "Type it instead" link
        "root.pointingCursorShape",  # File picker
        "enabled ? root.pointingCursorShape : Qt.ArrowCursor",
    ]


def test_settings_and_models_preserve_scroll_feedback() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings_start = text.split("id: settingsScroll", 1)[0]
    settings_block = text.split("id: settingsScroll", 1)[1].split("ColumnLayout {", 1)[0]
    models_block = text.split("id: modelsDialog", 1)[1].split("ViskaDialog {", 1)[0]
    assert "ViskaAuxiliaryWindow" in settings_start.rsplit("component ", 1)[1]
    assert "defaultWindowWidth: 820" in settings_start
    assert "defaultWindowHeight: 680" in settings_start
    assert (
        "persistedWidth: settingsService ? settingsService.settingsWindowWidth : 820"
        in settings_start
    )
    assert "Flickable {" in settings_start
    assert "ScrollBar.AlwaysOn" in settings_block
    assert "ListModel { id: visibleModelRows }" in models_block
    assert "function syncVisibleModelRows(keepScroll)" in models_block
    assert "visibleModelRows.set(j, listRow(rows[j]))" in models_block
    assert "function updateProgressRow(modelId)" in models_block
    assert "visibleModelRows.set(j, listRow(updated))" in models_block
    assert "function onProgressChanged(modelId)" in models_block
    assert "modelsDialog.updateProgressRow(modelId)" in models_block
    assert "model: visibleModelRows" in models_block
    assert "modelScrollY" in models_block
    assert "restoringModelScroll" in models_block
    assert "onContentYChanged" in models_block
    assert "defaultWindowWidth: 900" in models_block
    assert "defaultWindowHeight: 700" in models_block
    assert (
        "persistedWidth: settingsService ? settingsService.modelsWindowWidth : 900"
        in models_block
    )
    assert (
        "persistedHeight: settingsService ? settingsService.modelsWindowHeight : 700"
        in models_block
    )
    assert "property bool activeModelsExpanded: false" in models_block
    assert "visible: modelsDialog.activeModelsExpanded" in models_block
    assert "id: modelList" in models_block
    assert "Layout.fillHeight: true" in models_block
    assert "Layout.minimumHeight: 220" in models_block
    hidden_count = models_block.split("function hiddenModelCount()", 1)[1].split(
        "onOpened:", 1
    )[0]
    assert "if (showAllModels)" not in hidden_count
    toggle_text = (
        "text: modelsDialog.showAllModels\n"
        '                          ? qsTr("Show recommended")'
    )
    assert toggle_text in models_block


def test_secondary_windows_are_resizable_and_persist_safe_dimensions() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    auxiliary = text.split("component ViskaAuxiliaryWindow: ApplicationWindow", 1)[1].split(
        "component ViskaScrollBar", 1
    )[0]
    assert "flags: Qt.Window" in auxiliary
    assert "minimumWidth: Math.min(560" in auxiliary
    assert "minimumHeight: Math.min(420" in auxiliary
    assert "Screen.desktopAvailableWidth" in text
    assert "Screen.desktopAvailableHeight" in text
    assert "windowGeometry.availableGeometryFor(auxiliaryWindow)" in auxiliary
    assert "function open()" in auxiliary
    assert "signal opened()" in auxiliary
    assert "persistedGeometryChanged" in auxiliary
    assert "Shortcut { sequences: [StandardKey.Close]" in auxiliary
    assert "Shortcut { sequence: \"Escape\"" in auxiliary
    assert "interval: 250" in auxiliary
    assert "flushGeometrySave()" in auxiliary
    assert "onScreenChanged: if (geometryReady) clampToAvailableGeometry()" in auxiliary
    assert "root.width" not in auxiliary


def test_models_keep_the_list_priority_and_collapse_optional_details() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    models_block = text.split("id: modelsDialog", 1)[1].split(
        "id: modelDependencyDialog", 1
    )[0]
    assert "property bool activeModelsExpanded: false" in models_block
    assert "property bool accelerationExpanded: false" in models_block
    assert "readonly property bool accelerationNeedsAction" in models_block
    assert "accelerationExpanded = accelerationNeedsAction" in models_block
    assert "id: accelerationDetails" in models_block
    assert "visible: modelsDialog.accelerationExpanded" in models_block
    assert 'Accessible.name: qsTr("Acceleration details")' in models_block
    assert "Layout.fillHeight: true" in models_block


def test_prompt_wheel_uses_its_inner_scroll_before_settings() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings_block = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]
    assert "function scrollPromptThenSettings(pixelDelta, angleDelta)" in settings_block
    assert "customPromptFlick.contentY = nextY" in settings_block
    assert "root.scrollSettingsBy(pixelDelta, angleDelta)" in settings_block
    prompt_handler = settings_block.split("id: customPromptArea", 1)[1].split(
        "RowLayout", 1
    )[0]
    assert "settingsDialog.scrollPromptThenSettings(" in prompt_handler


def test_menu_places_settings_before_help_and_about() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    main_menu = text.split("id: mainMenu", 1)[1].split("Window {", 1)[0]
    assert main_menu.index('text: qsTr("Settings")') < main_menu.index('text: qsTr("Help")')
    assert main_menu.index('text: qsTr("Help")') < main_menu.index('text: qsTr("About")')


def test_help_can_copy_allowlisted_diagnostics() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    help_dialog = text.split("id: helpDialog", 1)[1].split("id: aboutDialog", 1)[0]
    assert 'objectName: "copyDiagnosticsButton"' in help_dialog
    assert 'text: qsTr("Copy diagnostics")' in help_dialog
    assert "diagnosticsController.copyDiagnostics()" in help_dialog


def test_child_dialogs_stay_in_the_window_that_opened_them() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    dialog_component = text.split("component ViskaDialog: Dialog", 1)[1].split(
        "component ViskaAuxiliaryWindow", 1
    )[0]
    settings_block = text.split("id: settingsDialog", 1)[1].split(
        "id: modelsDialog", 1
    )[0]
    models_block = text.split("id: modelsDialog", 1)[1].split(
        "id: modelDependencyDialog", 1
    )[0]
    assert "property var ownerWindow: root" in dialog_component
    assert "parent: ownerWindow ? ownerWindow.contentItem : root.contentItem" in dialog_component
    assert "ownerWindow.width" in dialog_component
    assert "ownerWindow.height" in dialog_component
    for dialog in ("cloudDialog", "micDialog", "systemDialog", "usageDialog"):
        assert f"{dialog}.ownerWindow = settingsDialog" in settings_block
    assert "modelDependencyDialog.ownerWindow = modelsDialog" in models_block


def test_models_dialog_guides_optional_nvidia_setup() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    models_block = text.split("id: modelsDialog", 1)[1].split(
        "id: modelDependencyDialog", 1
    )[0]

    assert 'qsTr("NVIDIA acceleration")' in models_block
    assert "modelsDialog.mc.nvidiaReady" in models_block
    assert "modelsDialog.mc.nvidiaSetupCommand" in models_block
    assert "modelsDialog.mc.copyNvidiaSetupCommand()" in models_block
    assert "modelsDialog.mc.refreshAcceleration()" in models_block
    # CT2 relevance with NVIDIA readiness is decided in ModelsController.is_featured.
    assert "return row.featured" in models_block
    assert "acceleratorLabel" in models_block
    assert "gpuActive" in models_block
    assert 'text: acceleratorLabel' in models_block
    assert 'qsTr("Acceleration checked")' in models_block
    assert 'qsTr("Re-check acceleration")' in models_block
    assert "acceleratorState === \"active\"" in models_block


def test_model_download_progress_has_unknown_fallback() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    models_block = text.split("id: modelsDialog", 1)[1].split("id: modelDependencyDialog", 1)[0]
    assert "function progressStatus(progressKnown, progressPercent," in models_block
    assert "if (!progressKnown)" in models_block
    assert 'qsTr("Downloading…")' in models_block
    assert "Downloading %1%" in models_block
    assert "!progressKnown" in models_block


def test_macos_recording_overlay_is_non_activating_and_state_bound() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    overlay = text.split("id: macStatusOverlay", 1)[1].split("ViskaDialog {", 1)[0]
    assert "root.isMacOS && (root.listening || root.transcribing)" in overlay
    assert "Qt.WindowStaysOnTopHint" in overlay
    assert "Qt.WindowDoesNotAcceptFocus" in overlay
    assert "double-tap Command to stop" in overlay
    assert "Screen.width > 64 ? Math.min(440, Screen.width - 32) : 440" in overlay
    # A stop must never hide and re-show the transparent window in one frame.
    assert "visible: shown" in overlay
    assert "overlayHideTimer.restart()" in overlay
    assert "interval: 400" in overlay


def test_editor_actions_are_accessible_and_copy_is_labelled() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    controls = text.split("id: editorActions", 1)[1].split("id: editorFlick", 1)[0]
    action_component = text.split("component HeaderActionButton: Item", 1)[1].split(
        "// Shared dialog look", 1
    )[0]

    assert "id: copyButton" in controls
    assert "id: clearButton" in controls
    assert "id: importAudioButton" in controls
    assert "id: saveRecordingButton" in controls
    assert controls.count("HeaderActionButton {") == 4
    assert 'kind === "copy" ? copyText.implicitWidth + 44 : 33' in action_component
    assert "implicitHeight: 33" in action_component
    assert "text: actionRoot.accessibleName" in action_component
    assert "focusPolicy: Qt.StrongFocus" in action_component
    assert "Accessible.name: actionRoot.accessibleName" in action_component
    assert "Accessible.description: actionRoot.accessibleDescription" in action_component
    assert 'accessibleName: qsTr("Copy")' in controls
    assert 'accessibleDescription: qsTr("Copy all text to the clipboard")' in controls
    assert 'accessibleName: qsTr("Clear")' in controls
    assert 'accessibleDescription: qsTr("Clear all text from the editor")' in controls
    assert 'accessibleName: qsTr("Import audio or video file")' in controls
    assert 'accessibleName: qsTr("Save latest recording")' in controls
    assert 'text: qsTr("Copy")' not in controls
    assert 'text: qsTr("Clear")' not in controls
    # The language button has its own row of icons and text. The four editor
    # actions must still use the shared HeaderActionButton content.
    language, actions = controls.split("id: importAudioButton", 1)
    assert 'objectName: "dictationLanguage"' in language
    assert "onClicked: root.toggleLanguage()" in language
    assert "contentItem: Row" not in actions
    assert 'text: "📋"' not in controls
    assert 'text: "🗑"' not in controls
    assert 'text: "🎵"' not in controls
    assert 'text: "💾"' not in controls
    assert "component ToolbarGlyph: Canvas" in text
    assert "property string kind" in text
    assert "readonly property real strokeWidth: 1.6" in text
    assert "implicitWidth: 23" in text
    assert "implicitHeight: 23" in text
    assert "width: 23" in text
    assert "height: 23" in text
    assert 'ctx.lineCap = "round"' in text
    assert 'ctx.lineJoin = "round"' in text
    assert 'kind === "copy"' in text
    assert 'kind === "clear"' in text
    assert 'kind === "import"' in text
    assert 'kind === "save"' in text
    copy_block = text.split('if (kind === "copy") {', 1)[1].split(
        '} else if (kind === "clear") {', 1
    )[0]
    transfer_block = text.split('} else if (kind === "import" || kind === "save") {', 1)[1].split(
        "\n            }\n        }\n", 1
    )[0]
    assert "ctx.lineWidth = 2.0" in copy_block
    assert "roundedRect(ctx, 9, 3, 10, 13, 2)" in copy_block
    assert "roundedRect(ctx, 5, 7, 10, 13, 2)" in copy_block
    # Upload and Download share one tray and one shaft; only the arrow head
    # differs. Integer centres keep the 2 px strokes crisp at 1x.
    assert "ctx.lineWidth = 2.0" in transfer_block
    assert "ctx.moveTo(11, 4)" in transfer_block
    assert "ctx.lineTo(11, 14)" in transfer_block
    assert "ctx.lineTo(16, 19)" in transfer_block
    assert not re.search(r"\d\.\d", transfer_block.replace("2.0", ""))
    assert "ctx.arc(" not in transfer_block
    assert "ctx.fill()" not in transfer_block
    assert "roundedRect(ctx, 6.5, 7.4, 9.9, 11.7, 1.5)" in text
    assert "ctx.moveTo(5.3, 5.8)" in text
    assert "component CopyAllIcon" not in text
    assert "component ClearEditorIcon" not in text
    assert "component ImportAudioIcon" not in text
    assert "component SaveRecordingIcon" not in text
    assert "contentItem: Item {" in action_component
    assert action_component.count("ToolbarGlyph {") == 1
    assert 'kind: "copy"' in controls
    assert 'kind: "clear"' in controls
    assert 'kind: "import"' in controls
    assert 'kind: "save"' in controls
    assert "readonly property point opticalOffset:" in text
    assert 'kind === "copy") return Qt.point(0.5, 0.0)' in text
    assert 'kind === "clear") return Qt.point(0.8, 0.9)' in text
    assert 'kind === "import") return Qt.point' not in text
    assert 'kind === "save") return Qt.point' not in text
    assert "anchors.horizontalCenterOffset: opticalOffset.x" in action_component
    assert "anchors.verticalCenterOffset: opticalOffset.y" in action_component
    glyph_definition = text.split("component ToolbarGlyph: Canvas", 1)[1].split(
        "component HeaderActionButton: Item", 1
    )[0]
    assert "anchors.horizontalCenter: parent.horizontalCenter" not in glyph_definition
    assert "anchors.verticalCenter: parent.verticalCenter" not in glyph_definition
    assert "anchors.horizontalCenterOffset: opticalOffset.x" not in glyph_definition
    assert "anchors.verticalCenterOffset: opticalOffset.y" not in glyph_definition
    assert "HoverHandler {" in action_component
    assert "enabled: actionRoot.actionEnabled" in action_component
    # Disabled icons fade but keep the muted hue of their enabled neighbours.
    assert "opacity: actionRoot.actionEnabled ? 1.0 : 0.45" in action_component
    assert "? pal.text : pal.textMuted" in action_component
    assert "Behavior on iconColor" in text
    assert "Qt.tint(pal.surface" in action_component
    assert "#edf2ef" not in controls
    assert "#fff3f4" not in controls
    assert "ToolTip {" in action_component
    assert "visible: actionHover.hovered" in action_component
    assert "delay: 450" in action_component
    assert "timeout: 4000" in action_component
    assert "color: pal.surfaceElevated" in action_component
    assert "color: pal.text" in action_component
    assert "root.isMacOS" not in action_component
    assert "root.isMacOS" not in controls
    assert "destructive: true" in controls
    assert "onTriggered: root.copyEditorText()" in controls
    assert "onTriggered: editor.clear()" in controls
    assert "onTriggered: root.transcribeAudioFile()" in controls
    assert "onTriggered: root.saveLatestRecording()" in controls


def test_editor_copy_uses_the_complete_current_editor_value() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    copy_function = text.split("function copyEditorText() {", 1)[1].split(
        "function dialogWidth", 1
    )[0]

    assert "rc.copy(editor.text)" in copy_function
    assert "editor.selectedText" not in copy_function


def test_recent_segment_actions_are_explicit_buttons() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    recent_dialog = text.split('id: recentSegmentsDialog', 1)[1].split(
        "ViskaDialog {", 1
    )[0]

    assert 'text: qsTr("Copy segment")' in recent_dialog
    assert 'text: qsTr("Insert into Viska")' in recent_dialog
    assert recent_dialog.count("flat: false") >= 2


def test_hidden_file_dialog_does_not_scan_recording_folder_at_startup() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert 'folder: fileDlg.visible ? fileDlg.currentFolder : ""' in text
    assert "folder: fileDlg.currentFolder" not in text


def test_language_model_changes_invalidate_qml_bindings() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert "readonly property var availableLanguages:" in text
    assert "? languageController.availableLanguages : []" in text
    assert "function onLanguageModelsChanged() { preferredLanguageModel.sync() }" in text


def test_macos_hotkey_settings_keep_linux_evdev_controls_isolated() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings = text.split("id: settingsDialog", 1)[1].split("id: modelsDialog", 1)[0]
    assert "settingsService.macosDoubleTapEnabled" in settings
    assert "settingsService.macosFallbackHotkey" in settings
    assert "visible: root.isLinux" in settings
    # One double-tap switch in Settings and one row in the permission list,
    # described the same way and both behind the evdev consent screen.
    assert "VocaLinux" not in text
    assert text.count('qsTr("Double-tap to dictate")') == 2
    assert "Double-tap modifier hotkey (advanced)" not in text
    assert text.count("evdevConsent.open()") == 2


def test_active_models_summary_is_always_visible() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    models_block = text.split("id: modelsDialog", 1)[1].split("ViskaDialog {", 1)[0]
    card = models_block.split('objectName: "activeModelsCard"', 1)[1].split(
        "visible: modelsDialog.activeModelsExpanded", 1
    )[0]
    # The per-language summary is outside the fold-out controls.
    assert "languageController.assignments" in card
    assert 'qsTr("Change")' in card


def test_settings_offers_a_models_shortcut() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings_block = text.split("id: settingsDialog", 1)[1].split("ViskaDialog {", 1)[0]
    button = settings_block.split('objectName: "settingsModelsButton"', 1)[1][:400]
    assert "modelsDialog.open()" in button


def test_linux_text_injection_leads_with_one_plain_status() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    system_block = text.split("id: systemDialog", 1)[1].split("id: evdevConsent", 1)[0]
    card = system_block.split('objectName: "ydotoolGuideCard"', 1)[1]
    assert "visible: root.isLinux" in card[:200]
    assert "inj.copyText(" in card
    assert "inj.enableYdotoolService()" in card
    typing = text.split("function typingStatus()", 1)[1].split("function hotkeyGuide()", 1)[0]
    assert 'qsTr("Allow Viska to paste for you.")' in typing
    assert 'qsTr("Needs ydotool.")' in typing
    permission_list = text.split("component PermissionList: ColumnLayout", 1)[1].split(
        "component ViskaFileDialog", 1
    )[0]
    assert "inj.requestPortalPaste()" in permission_list
    assert "root.showYdotoolGuide(" in permission_list
    # Fix hints for injection rows are shown, not elided away.
    rows = system_block.split('qsTr("Technical details")', 1)[1]
    assert "modelData.fixHint" in rows
    assert "elide: Text.ElideRight" not in rows


def test_technical_status_words_are_translated_in_qml() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    system_block = text.split("id: systemDialog", 1)[1].split("id: evdevConsent", 1)[0]
    details = system_block.split('qsTr("Technical details")', 1)[1]
    assert "systemDialog.stateText(modelData.state)" in details
    assert "systemDialog.detailText(modelData.detail)" in details
    for word in ("ready", "limited", "needs setup", "unavailable", "not checked yet"):
        assert f'qsTr("{word}")' in system_block


def test_permission_list_rechecks_and_is_shared() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    permission_list = text.split("component PermissionList: ColumnLayout", 1)[1].split(
        "component ViskaFileDialog", 1
    )[0]
    assert "interval: 3000" in permission_list
    assert "running: permList.visible" in permission_list
    assert "function onActiveChanged()" in permission_list
    assert "hk.recheck()" in permission_list
    assert text.count("PermissionList {") == 2
    onboarding = text.split("id: onboardingOverlay", 1)[1].split("id: proofreadDialog", 1)[0]
    assert "onboardingMode: true" in onboarding
    assert "readonly property int stepCount: 3" in onboarding
    assert 'qsTr("Continue anyway")' in onboarding
    assert 'qsTr("Finish without trying")' in onboarding
    assert "ob.startDownload()" in onboarding
    assert 'sequences: ["Return", "Enter"]' in onboarding
    assert "root.openProofreadingSettings()" in onboarding
    # The proofreading step is gone from the introduction.
    assert "onboardingProofreadSwitch" not in text


def test_record_button_is_keyboard_and_screen_reader_accessible() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    record = text.split("id: recordButton", 1)[1].split("id: ring", 1)[0]
    assert "activeFocusOnTab: true" in record
    assert "Accessible.role: Accessible.Button" in record
    assert 'Accessible.name: root.listening ? qsTr("Stop")' in record
    assert 'root.transcriptionCancellable ? qsTr("Cancel transcription")' in record
    assert "Keys.onSpacePressed" in record
    assert "Keys.onReturnPressed" in record


def test_missing_model_error_offers_the_models_window() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    button = text.split('objectName: "downloadModelButton"', 1)[1][:400]
    assert 'qsTr("Download a model")' in button
    assert "root.openModels()" in button


def test_hotkey_guide_shows_configured_combos() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    guide = text.split("function hotkeyGuide()", 1)[1].split("function openModels()", 1)[0]
    assert '"Ctrl+Alt+D"' not in guide
    assert "formatCombo(s ? s.hotkeyToggle" in guide
    assert "s.windowsDoubleTapEnabled" in guide
    assert "s.evdevEnabled" in guide


def test_words_section_follows_proofreading_in_settings() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings = text.split("id: settingsDialog", 1)[1].split("id: modelsDialog", 1)[0]
    proofreading = settings.index('text: qsTr("Proofreading")')
    words = settings.index('text: qsTr("Words and punctuation")')
    setup = settings.index('text: qsTr("Setup & statistics")')
    assert proofreading < words < setup
    section = settings[words:setup]
    for needle in (
        "settingsDialog.commitReplacement(", "settingsDialog.removeReplacementRow(index)",
        "settingsDialog.addReplacementRow()", "settingsService.vocabularyText = text",
        "settingsService.spokenPunctuation = checked", "settingsService.pauseMediaSupported",
        "settingsService.pauseMedia = checked", "settingsService.postCommand = text",
        'settingsService.engine === "remote-host"', "settingsDialog.wordsAdvancedExpanded",
    ):
        assert needle in section, needle
    assert "settingsService.setReplacement(index, source, target)" in settings
    assert "settingsService.addReplacement(source, target)" in settings
    assert "settingsService.removeReplacement(index)" in settings


def test_translate_shortcut_is_optional_and_clearable() -> None:
    source = MAIN_QML.read_text(encoding="utf-8")
    block = source[source.index('objectName: "translateShortcut"'):]
    block = block[:block.index("RowLayout {")]
    assert "clearable: true" in block
    assert "settingsService.hotkeyTranslate = value" in block
    # The other shortcut fields refuse a combination the translate action uses.
    assert source.count('combo: s ? s.hotkeyTranslate : ""') == 2
    assert 'settingsService.translateTo = currentValue' in source


def test_app_modes_sit_under_proofreading_and_use_the_settings_slots() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    settings = text.split("id: settingsDialog", 1)[1].split("id: modelsDialog", 1)[0]
    proofreading = settings.index('text: qsTr("Proofreading")')
    modes = settings.index('text: qsTr("App modes")')
    words = settings.index('text: qsTr("Words and punctuation")')
    assert proofreading < modes < words
    section = settings[modes:words]
    for needle in (
        "settingsService.appModes", "settingsService.setAppModeApp(",
        "settingsService.setAppModeStyle(", "settingsService.setAppModePrompt(",
        "settingsService.removeAppMode(", "settingsService.addAppMode(root.dictation.lastAppId)",
        "settingsService.addAppMode(newAppField.text)", "root.dictation.appModesSupported",
        '{ code: "off", name: qsTr("No proofreading") }',
        '{ code: "custom", name: qsTr("Own prompt") }',
    ):
        assert needle in section, needle


def test_voice_submit_switch_is_bound() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    block = text[text.index('objectName: "voiceSubmitSwitch"'):]
    block = block[:block.index("Label {")]
    assert "settingsService.voiceSubmit = checked" in block


def test_rewrite_selection_shortcut_is_optional_and_checked_for_conflicts() -> None:
    source = MAIN_QML.read_text(encoding="utf-8")
    block = source[source.index('objectName: "commandShortcut"'):]
    block = block[:block.index("Label {")]
    assert "clearable: true" in block
    assert "settingsService.hotkeyCommand = value" in block
    assert source.count('combo: s ? s.hotkeyCommand : ""') == 2
    assert "root.dictation.recordingCommands" in source


def test_import_dialog_offers_editor_text_or_a_meeting_transcript() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    dialog = text.split('objectName: "importChoiceDialog"', 1)[1].split(
        'objectName: "meetingReplaceDialog"', 1
    )[0]
    assert 'qsTr("Insert text in the editor")' in dialog
    assert 'qsTr("Create a meeting transcript")' in dialog
    assert "root.dictation.transcribeAudioFile(chosenPath)" in dialog
    assert "root.startMeeting(chosenPath, importIdentifySpeakers.checked" in dialog
    assert "ms.languageOptions()" in dialog
    # Dropping a file leads to the same choice.
    drop = text.split('objectName: "audioDropArea"', 1)[1][:1200]
    assert "importChoiceDialog.openFor(drop.urls[0])" in drop
    # An unsaved transcript is never replaced without asking.
    start = text.split("function startMeeting(", 1)[1].split("\n    }\n", 1)[0]
    assert "ms.unsaved === true" in start
    assert "meetingReplaceDialog.open()" in start


def test_record_button_cancels_a_transcription_only_once_armed() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    assert "readonly property bool transcriptionCancellable: root.transcribing" in text
    assert "root.transcriptionCancelArmed && root.dictation !== null" in text
    assert "interval: 1500" in text.split("id: transcriptionCancelArmTimer", 1)[1][:200]
    escape = text.split("function cancelTranscription()", 1)[1][:400]
    assert 'sequence: "Escape"' in escape
    assert "enabled: root.transcriptionCancellable" in escape
    record = text.split("id: recordButton", 1)[1].split("id: rightTopControls", 1)[0]
    assert "root.cancelTranscription()" in record
    assert "(!root.transcribing || root.transcriptionCancellable)" in record
    assert 'objectName: "transcriptionStopGlyph"' in record


def test_meeting_page_shows_turns_and_saves_markdown() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    window = text.split('objectName: "meetingDialog"', 1)[1].split("id: modelsDialog", 1)[0]
    assert "ms.turns" in window
    assert "textFormat: html ? TextEdit.RichText : TextEdit.PlainText" in window
    assert 'meetingDialog.ms.chooseAndSave("md")' in window
    assert 'qsTr("Cancelling…")' in window
    assert "root.meetingLanguage, root)" in window
    # Transcript text is escaped before it becomes rich text.
    assert '.replace(/</g, "&lt;")' in window


def test_cohere_vocabulary_gap_is_shown_where_it_matters() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    card = text.split('objectName: "modelNoVocabularyNote"', 1)[1][:600]
    assert "visible: !vocabulary" in card
    assert "vocabulary: row.vocabulary !== false" in text
    settings = text.split('objectName: "vocabularyUnsupportedNote"', 1)[1][:800]
    assert "modelsController.vocabularyUnsupported" in settings
    assert "visible: names.length > 0" in settings


def test_meeting_save_error_is_shown_in_the_finished_document() -> None:
    path = Path(__file__).resolve().parents[1] / "src/viska/ui/Main.qml"
    qml = path.read_text(encoding="utf-8")
    start = qml.index('objectName: "meetingSaveErrorLabel"')
    block = qml[start:start + 400]
    assert "meetingDialog.ms.saveError" in block
    assert 'meetingDialog.phase === "done"' in block


def _default_dictation_languages(ui_language: str, system_locale: str) -> list[str]:  # needs qapp
    """Run the introduction's real defaultDictationLanguages() from Main.qml."""
    import re

    from PySide6.QtQml import QJSEngine

    text = MAIN_QML.read_text(encoding="utf-8")
    match = re.search(
        r"function defaultDictationLanguages\(\) \{\n.*?\n        \}\n", text, re.DOTALL
    )
    assert match is not None
    engine = QJSEngine()
    engine.evaluate(
        f"var settingsService = {{ language: '{ui_language}' }};"
        f"var Qt = {{ locale: function() {{ return {{ name: '{system_locale}' }} }} }};"
        f"var fn = {match.group(0).replace('function defaultDictationLanguages', 'function')};"
    )
    result = engine.evaluate("fn().join(',')")
    assert not result.isError(), result.toString()
    return str(result.toString()).split(",")


@pytest.mark.parametrize(("ui_language", "system_locale", "expected"), [
    ("pt_BR", "en_US", ["pt"]),
    ("system", "pt_BR", ["pt"]),
    ("system", "pt_PT", ["pt"]),
    ("de", "en_US", ["de"]),
    ("es", "en_US", ["es"]),
    ("fr", "en_US", ["fr"]),
    ("system", "de_AT", ["de"]),
    ("sv", "en_US", ["sv", "en"]),
    ("en", "sv_SE", ["en"]),
    ("system", "ja_JP", ["en"]),
])
def test_onboarding_preselects_dictation_languages_from_the_interface(
    qapp, ui_language, system_locale, expected
) -> None:
    assert _default_dictation_languages(ui_language, system_locale) == expected


def test_onboarding_preselection_follows_the_interface_until_the_user_chooses() -> None:
    text = MAIN_QML.read_text(encoding="utf-8")
    onboarding = text.split("id: onboardingOverlay", 1)[1].split("id: proofreadDialog", 1)[0]
    follow = onboarding.split("target: settingsService", 1)[1].split("}\n        }", 1)[0]
    assert "!onboardingOverlay.dictationLanguagesChosen" in follow
    assert "function onLanguageChanged()" in follow
    assert "defaultDictationLanguages()" in follow
    toggle = onboarding.split("function toggleDictationLanguage", 1)[1].split(
        "function finish", 1)[0]
    assert "dictationLanguagesChosen = true" in toggle
    # A new visit to the introduction starts from the interface again.
    shown = onboarding.split("onVisibleChanged:", 1)[1].split("Component.onCompleted", 1)[0]
    assert "dictationLanguagesChosen = false" in shown
