import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import Qt.labs.folderlistmodel
import QtCore

ApplicationWindow {
    id: root
    width: 780
    height: 580
    minimumWidth: 560
    minimumHeight: 420
    visible: true
    title: qsTr("Viska")

    // Null-safe views of the context properties: they can be torn down
    // before the QML engine when the application exits.
    readonly property string dictationState: appController ? appController.state : "idle"
    readonly property bool listening: appController ? appController.listening : false
    readonly property bool transcribing: root.dictationState === "transcribing"
    readonly property bool isMacOS: Qt.platform.os === "osx"
    readonly property bool isWindows: Qt.platform.os === "windows"
    readonly property bool isLinux: Qt.platform.os === "linux"
    // Qt's custom QML cursors use a pixmap conversion path on macOS. Keep the
    // native arrow there; other platforms retain the useful hover feedback.
    readonly property int pointingCursorShape: isMacOS
                                            ? Qt.ArrowCursor : Qt.PointingHandCursor
    readonly property int dragCursorShape: isMacOS ? Qt.ArrowCursor : Qt.SizeAllCursor
    readonly property var dictation:
        (typeof dictationService !== "undefined" && dictationService) ? dictationService : null
    readonly property var pal: (typeof theme !== "undefined" && theme) ? theme.palette : ({
        "window": "#f4f7f5", "surface": "#ffffff", "surfaceElevated": "#ffffff",
        "border": "#d5dcd8", "text": "#1a1f1c", "textMuted": "#5c655f",
        "accent": "#14a06e", "onAccent": "#ffffff", "danger": "#b00020",
        "success": "#2e7d32", "onSuccess": "#ffffff", "warning": "#a15c00",
        "selectionText": "#06140f"
    })

    property string partial: ""
    property string lastError: ""
    property string notice: ""  // non-fatal, e.g. the remote host fell back to the local model

    // All header controls share a precise, 23 px line-icon canvas. Keeping
    // the geometry in one component gives every glyph the same visual weight.
    component ToolbarGlyph: Canvas {
        property string kind: ""
        property color iconColor: pal.text
        readonly property real strokeWidth: 1.6
        implicitWidth: 23
        implicitHeight: 23
        width: 23
        height: 23
        antialiasing: true
        readonly property point opticalOffset: {
            if (kind === "copy") return Qt.point(0.5, 0.0)
            if (kind === "clear") return Qt.point(0.8, 0.9)
            return Qt.point(0.0, 0.0)
        }

        onKindChanged: requestPaint()
        onIconColorChanged: requestPaint()
        Behavior on iconColor {
            ColorAnimation { duration: 110 }
        }

        function roundedRect(ctx, x, y, w, h, radius) {
            ctx.moveTo(x + radius, y)
            ctx.lineTo(x + w - radius, y)
            ctx.quadraticCurveTo(x + w, y, x + w, y + radius)
            ctx.lineTo(x + w, y + h - radius)
            ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h)
            ctx.lineTo(x + radius, y + h)
            ctx.quadraticCurveTo(x, y + h, x, y + h - radius)
            ctx.lineTo(x, y + radius)
            ctx.quadraticCurveTo(x, y, x + radius, y)
        }

        onPaint: {
            var ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.strokeStyle = iconColor
            ctx.fillStyle = iconColor
            ctx.lineWidth = strokeWidth
            ctx.lineCap = "round"
            ctx.lineJoin = "round"

            if (kind === "copy") {
                // Integer geometry keeps the two document outlines crisp at 1x.
                ctx.beginPath()
                ctx.lineWidth = 2.0
                roundedRect(ctx, 9, 3, 10, 13, 2)
                roundedRect(ctx, 5, 7, 10, 13, 2)
                ctx.stroke()
            } else if (kind === "clear") {
                // The lid is offset right to centre the wider trash silhouette.
                ctx.beginPath()
                roundedRect(ctx, 6.5, 7.4, 9.9, 11.7, 1.5)
                ctx.moveTo(5.3, 5.8)
                ctx.lineTo(18.0, 5.8)
                ctx.moveTo(9.2, 3.7)
                ctx.lineTo(14.1, 3.7)
                ctx.moveTo(9.8, 10.4)
                ctx.lineTo(9.8, 15.8)
                ctx.moveTo(13.1, 10.4)
                ctx.lineTo(13.1, 15.8)
                ctx.stroke()
            } else if (kind === "import" || kind === "save") {
                // Upload and Download share one tray and one arrow; only the
                // arrow direction differs. Integer centres keep the 2 px
                // strokes on the pixel grid, so both glyphs render equally
                // crisp and sit at the same height without optical offsets.
                ctx.beginPath()
                ctx.lineWidth = 2.0
                ctx.moveTo(11, 4)
                ctx.lineTo(11, 14)
                if (kind === "import") {
                    ctx.moveTo(7, 8)
                    ctx.lineTo(11, 4)
                    ctx.lineTo(15, 8)
                } else {
                    ctx.moveTo(7, 10)
                    ctx.lineTo(11, 14)
                    ctx.lineTo(15, 10)
                }
                ctx.moveTo(4, 14)
                ctx.lineTo(4, 17)
                ctx.quadraticCurveTo(4, 19, 6, 19)
                ctx.lineTo(16, 19)
                ctx.quadraticCurveTo(18, 19, 18, 17)
                ctx.lineTo(18, 14)
                ctx.stroke()
            }
        }
    }

    component HeaderActionButton: Item {
        id: actionRoot
        property string kind: ""
        property string accessibleName: ""
        property string accessibleDescription: ""
        property bool actionEnabled: true
        property bool destructive: false
        signal triggered()

        implicitWidth: 52
        implicitHeight: 52
        width: implicitWidth
        height: implicitHeight

        HoverHandler {
            id: actionHover
        }

        Button {
            id: actionButton
            anchors.fill: parent
            padding: 0
            enabled: actionRoot.actionEnabled
            focusPolicy: Qt.StrongFocus
            Accessible.name: actionRoot.accessibleName
            Accessible.description: actionRoot.accessibleDescription
            onClicked: actionRoot.triggered()
            opacity: actionRoot.actionEnabled ? 1.0 : 0.45

            Behavior on opacity {
                NumberAnimation { duration: 110 }
            }

            background: Rectangle {
                radius: height / 2
                color: {
                    if (actionRoot.destructive) {
                        if (actionButton.down)
                            return Qt.tint(pal.surface, Qt.rgba(0.70, 0.18, 0.22, 0.18))
                        if (actionHover.hovered)
                            return Qt.tint(pal.surface, Qt.rgba(0.70, 0.18, 0.22, 0.09))
                    } else {
                        if (actionButton.down)
                            return Qt.tint(pal.surface, Qt.rgba(0.50, 0.70, 0.62, 0.22))
                        if (actionHover.hovered)
                            return Qt.tint(pal.surface, Qt.rgba(0.50, 0.70, 0.62, 0.12))
                    }
                    return pal.surface
                }
                border.width: actionButton.activeFocus ? 2 : 1
                border.color: actionButton.activeFocus
                    ? (actionRoot.destructive ? pal.danger : pal.accent)
                    : actionHover.hovered
                        ? Qt.tint(pal.border, Qt.rgba(0.50, 0.72, 0.62, 0.24))
                        : pal.border

                Behavior on color {
                    ColorAnimation { duration: 110 }
                }
                Behavior on border.color {
                    ColorAnimation { duration: 110 }
                }
            }

            contentItem: Item {
                ToolbarGlyph {
                    anchors.centerIn: parent
                    anchors.horizontalCenterOffset: opticalOffset.x
                    anchors.verticalCenterOffset: opticalOffset.y
                    kind: actionRoot.kind
                    // Disabled buttons keep the muted colour and only fade,
                    // so neighbouring enabled/disabled icons share one hue.
                    iconColor: actionRoot.actionEnabled
                               && (actionHover.hovered
                                   || actionButton.down
                                   || actionButton.activeFocus)
                               ? pal.text : pal.textMuted
                }
            }
        }

        ToolTip {
            id: actionTip
            x: Math.round((actionRoot.width - implicitWidth) / 2)
            y: actionRoot.height + 7
            visible: actionHover.hovered
            text: actionRoot.accessibleDescription
            delay: 450
            timeout: 4000
            padding: 8

            contentItem: Label {
                text: actionTip.text
                color: pal.text
                font.pixelSize: 12
            }
            background: Rectangle {
                radius: 7
                color: pal.surfaceElevated
                border.width: 1
                border.color: pal.border
            }
        }
    }

    // Shared dialog look: elevated card on a dimmed backdrop — plain
    // dialogs blended into the window and read as clutter (field feedback).
    // Centered on every open, then movable by dragging the title bar, and
    // never taller than the window (long content scrolls inside instead).
    component ViskaDialog: Dialog {
        id: dlg
        modal: true
        property var ownerWindow: root
        parent: ownerWindow ? ownerWindow.contentItem : root.contentItem
        padding: 24
        topPadding: 16
        height: Math.min(implicitHeight, ownerWindow.height - 32)
        onAboutToShow: {
            x = Qt.binding(() => Math.round((ownerWindow.width - width) / 2))
            y = Qt.binding(() => Math.round(Math.max(16, (ownerWindow.height - height) / 2)))
        }
        Overlay.modal: Rectangle { color: "#99000000" }
        background: Rectangle {
            radius: 12
            color: root.pal.surfaceElevated || root.pal.surface
            border.color: root.pal.border
            border.width: 1
        }
        header: Item {
            visible: dlg.title.length > 0
            implicitHeight: dlg.title.length > 0 ? dlgTitle.implicitHeight + 30 : 0
            Label {
                id: dlgTitle
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.leftMargin: 24
                anchors.rightMargin: 24
                anchors.verticalCenter: parent.verticalCenter
                text: dlg.title
                elide: Text.ElideRight
                font.bold: true
                font.pixelSize: 16
                color: root.pal.text
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: root.dragCursorShape
                property real pressX: 0
                property real pressY: 0
                onPressed: mouse => { pressX = mouse.x; pressY = mouse.y }
                onPositionChanged: mouse => {
                    if (!pressed) return
                    // Keep at least the title bar reachable.
                    dlg.x = Math.max(48 - dlg.width, Math.min(dlg.ownerWindow.width - 48,
                        dlg.x + mouse.x - pressX))
                    dlg.y = Math.max(0, Math.min(dlg.ownerWindow.height - 48,
                        dlg.y + mouse.y - pressY))
                }
            }
        }
    }

    // Secondary workspaces are regular non-modal windows. They deliberately
    // do not inherit the main window's size: a model download or detailed
    // settings should remain usable while the dictation window stays compact.
    component ViskaAuxiliaryWindow: ApplicationWindow {
        id: auxiliaryWindow
        visible: false
        transientParent: root
        flags: Qt.Window
        color: root.pal.window
        palette.window: root.pal.window
        palette.windowText: root.pal.text
        palette.base: root.pal.surface
        palette.text: root.pal.text
        palette.button: root.pal.surface
        palette.buttonText: root.pal.text
        palette.highlight: root.pal.accent
        palette.highlightedText: root.pal.onAccent
        palette.placeholderText: root.pal.textMuted
        minimumWidth: Math.min(560, Math.max(320, availableScreenWidth() - 32))
        minimumHeight: Math.min(420, Math.max(320, availableScreenHeight() - 32))
        property int defaultWindowWidth: 820
        property int defaultWindowHeight: 680
        property int persistedWidth: defaultWindowWidth
        property int persistedHeight: defaultWindowHeight
        property bool geometryReady: false
        property int pendingWidth: 0
        property int pendingHeight: 0
        signal persistedGeometryChanged(int width, int height)
        signal opened()

        width: root.windowDimension(persistedWidth, defaultWindowWidth, minimumWidth,
                                    availableScreenWidth())
        height: root.windowDimension(persistedHeight, defaultWindowHeight, minimumHeight,
                                     availableScreenHeight())
        x: Math.round(availableScreenX() + (availableScreenWidth() - width) / 2)
        y: Math.round(availableScreenY() + (availableScreenHeight() - height) / 2)

        function availableScreenGeometry() {
            if (typeof windowGeometry !== "undefined" && windowGeometry)
                return windowGeometry.availableGeometryFor(auxiliaryWindow)
            return {
                x: Screen.virtualX,
                y: Screen.virtualY,
                width: Screen.desktopAvailableWidth || Screen.width,
                height: Screen.desktopAvailableHeight || Screen.height
            }
        }

        function availableScreenWidth() {
            var geometry = availableScreenGeometry()
            return Math.max(320, (geometry && geometry.width)
                            || Screen.desktopAvailableWidth || Screen.width || 1024)
        }

        function availableScreenHeight() {
            var geometry = availableScreenGeometry()
            return Math.max(320, (geometry && geometry.height)
                            || Screen.desktopAvailableHeight || Screen.height || 768)
        }

        function availableScreenX() {
            var geometry = availableScreenGeometry()
            return geometry && isFinite(geometry.x) ? geometry.x : Screen.virtualX
        }

        function availableScreenY() {
            var geometry = availableScreenGeometry()
            return geometry && isFinite(geometry.y) ? geometry.y : Screen.virtualY
        }

        function queueGeometrySave() {
            pendingWidth = Math.round(width)
            pendingHeight = Math.round(height)
            geometrySaveDebounce.restart()
        }

        function flushGeometrySave() {
            if (!geometrySaveDebounce.running)
                return
            geometrySaveDebounce.stop()
            persistedGeometryChanged(pendingWidth, pendingHeight)
        }

        function clampToAvailableGeometry() {
            width = root.windowDimension(width, defaultWindowWidth, minimumWidth,
                                         availableScreenWidth())
            height = root.windowDimension(height, defaultWindowHeight, minimumHeight,
                                          availableScreenHeight())
            var maxX = availableScreenX() + availableScreenWidth() - width
            var maxY = availableScreenY() + availableScreenHeight() - height
            x = Math.max(availableScreenX(), Math.min(maxX, x))
            y = Math.max(availableScreenY(), Math.min(maxY, y))
        }

        function open() {
            var wasVisible = visible
            visible = true
            raise()
            requestActivate()
            if (!wasVisible)
                opened()
        }

        onWidthChanged: if (geometryReady) queueGeometrySave()
        onHeightChanged: if (geometryReady) queueGeometrySave()
        onScreenChanged: if (geometryReady) clampToAvailableGeometry()
        onClosing: function(close) {
            flushGeometrySave()
            close.accepted = false
            auxiliaryWindow.visible = false
        }
        Component.onCompleted: geometryReady = true

        Timer {
            id: geometrySaveDebounce
            interval: 250
            repeat: false
            onTriggered: auxiliaryWindow.persistedGeometryChanged(
                             auxiliaryWindow.pendingWidth, auxiliaryWindow.pendingHeight)
        }

        Shortcut { sequences: [StandardKey.Close]; onActivated: auxiliaryWindow.close() }
        Shortcut { sequence: "Escape"; onActivated: auxiliaryWindow.close() }
    }

    component ViskaScrollBar: ScrollBar {
        id: bar
        policy: ScrollBar.AsNeeded
        active: hovered || pressed || size < 1.0
        interactive: true
        minimumSize: 0.08
        width: 14
        padding: 2
        background: Rectangle {
            radius: width / 2
            color: root.pal.border
            opacity: 0.68
        }
        contentItem: Rectangle {
            implicitWidth: 10
            radius: width / 2
            color: root.pal.accent
            opacity: bar.pressed || bar.hovered ? 1.0 : 0.9
        }
    }

    component ViskaFileDialog: ViskaDialog {
        id: fileDlg
        width: root.dialogWidth(740)
        height: Math.min(root.height - 32, 520)
        standardButtons: Dialog.NoButton

        property string mode: "save"
        property string currentFolder: root.defaultRecordingFolderUrl()
        property string selectedUrl: ""
        property string fileName: ""
        property int formatIndex: 0
        signal fileSelected(string selectedUrl)

        readonly property bool saveMode: mode === "save"
        readonly property bool folderMode: mode === "folder"
        readonly property var recordingFilters: ["*.ogg", "*.wav"]

        function openSave(url) {
            mode = "save"
            title = qsTr("Save last recording")
            selectedUrl = url
            currentFolder = root.folderUrlFromFileUrl(url)
            fileName = root.fileNameFromUrl(url)
            formatIndex = fileName.toLowerCase().endsWith(".wav") ? 1 : 0
            open()
        }

        function openFolder(folder) {
            mode = "folder"
            title = qsTr("Choose recording folder")
            currentFolder = folder && folder.length > 0 ? folder : root.defaultRecordingFolderUrl()
            selectedUrl = currentFolder
            fileName = ""
            open()
        }

        function acceptCurrent() {
            var result = ""
            if (folderMode) {
                result = selectedUrl && selectedUrl.length > 0 ? selectedUrl : currentFolder
            } else if (saveMode) {
                var name = fileName.trim()
                if (name.length === 0)
                    return
                result = root.joinFolderAndName(currentFolder, name)
            }
            if (!result || result.length === 0)
                return
            fileSelected(result)
            close()
        }

        function applySaveFormat(value) {
            var desired = value === "wav" ? ".wav" : ".ogg"
            var lower = fileName.toLowerCase()
            if (lower.endsWith(".wav") || lower.endsWith(".ogg"))
                fileName = fileName.substring(0, fileName.length - 4) + desired
            else if (fileName.length > 0)
                fileName = fileName + desired
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Button {
                    text: "↑"
                    ToolTip.visible: hovered
                    ToolTip.text: qsTr("Parent folder")
                    onClicked: fileDlg.currentFolder = root.parentFolderUrl(fileDlg.currentFolder)
                }

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 34
                    radius: 6
                    color: pal.surface
                    border.color: pal.border

                    Label {
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideMiddle
                        color: pal.text
                        text: root.displayFolder(fileDlg.currentFolder)
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 10

                ColumnLayout {
                    Layout.preferredWidth: 150
                    Layout.fillHeight: true
                    spacing: 6

                    Repeater {
                        model: root.placesModel()
                        delegate: Button {
                            Layout.fillWidth: true
                            flat: true
                            text: modelData.label
                            onClicked: fileDlg.currentFolder = modelData.url
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    radius: 8
                    color: pal.surface
                    border.color: pal.border

                    FolderListModel {
                        id: folderModel
                        folder: fileDlg.visible ? fileDlg.currentFolder : ""
                        showDirs: true
                        showFiles: fileDlg.saveMode
                        showDirsFirst: true
                        sortField: FolderListModel.Name
                        nameFilters: fileDlg.saveMode ? fileDlg.recordingFilters : []
                    }

                    ListView {
                        id: fileList
                        anchors.fill: parent
                        anchors.margins: 6
                        clip: true
                        model: folderModel
                        ScrollBar.vertical: ViskaScrollBar {}

                        delegate: Rectangle {
                            width: ListView.view.width
                            height: 42
                            radius: 6
                            color: fileDlg.selectedUrl === fileUrl ? pal.border : "transparent"

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 8
                                anchors.rightMargin: 8
                                spacing: 8

                                Label {
                                    text: fileIsDir ? "📁" : "♫"
                                    color: pal.textMuted
                                }
                                Label {
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                    color: pal.text
                                    text: fileName
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: root.pointingCursorShape
                                onClicked: {
                                    if (fileIsDir) {
                                        fileDlg.selectedUrl = fileUrl
                                        if (fileDlg.folderMode)
                                            return
                                        fileDlg.currentFolder = fileUrl
                                    } else {
                                        fileDlg.selectedUrl = fileUrl
                                        fileDlg.fileName = fileName
                                    }
                                }
                                onDoubleClicked: {
                                    if (fileIsDir)
                                        fileDlg.currentFolder = fileUrl
                                    else
                                        fileDlg.acceptCurrent()
                                }
                            }
                        }
                    }
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: 2
                columnSpacing: 10
                rowSpacing: 8

                Label {
                    color: pal.textMuted
                    text: fileDlg.folderMode ? qsTr("Folder") : qsTr("File name")
                }
                TextField {
                    Layout.fillWidth: true
                    enabled: !fileDlg.folderMode
                    text: fileDlg.folderMode
                          ? root.displayFolder(fileDlg.selectedUrl || fileDlg.currentFolder)
                          : fileDlg.fileName
                    onTextEdited: if (!fileDlg.folderMode) fileDlg.fileName = text
                }

                Label {
                    visible: fileDlg.saveMode
                    color: pal.textMuted
                    text: qsTr("Format")
                }
                ComboBox {
                    visible: fileDlg.saveMode
                    Layout.fillWidth: true
                    textRole: "label"
                    valueRole: "value"
                    model: [
                        { label: qsTr("OGG audio (*.ogg)"), value: "ogg" },
                        { label: qsTr("WAV audio (*.wav)"), value: "wav" }
                    ]
                    currentIndex: fileDlg.formatIndex
                    onActivated: {
                        fileDlg.formatIndex = currentIndex
                        fileDlg.applySaveFormat(currentValue)
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 11
                    color: pal.textMuted
                    text: fileDlg.folderMode
                          ? qsTr("Choose where Viska should save recordings by default.")
                          : qsTr("Choose a file name for the latest recording.")
                }
                Button {
                    text: qsTr("Cancel")
                    onClicked: fileDlg.close()
                }
                Button {
                    highlighted: true
                    text: fileDlg.saveMode ? qsTr("Save")
                         : qsTr("Choose")
                    enabled: fileDlg.folderMode
                             || (fileDlg.saveMode && fileDlg.fileName.trim().length > 0)
                    onClicked: fileDlg.acceptCurrent()
                }
            }
        }
    }

    function _availableLanguages() {
        return (typeof languageController !== "undefined" && languageController)
            ? languageController.availableLanguages : []
    }

    // Slots are queried through a method, so this property supplies the
    // signal-driven QML dependency that method calls cannot infer.
    readonly property var availableLanguages:
        (typeof languageController !== "undefined" && languageController)
        ? languageController.availableLanguages : []

    function _nextLanguage() {
        var available = root.availableLanguages
        var current = settingsService ? settingsService.activeLanguage : "sv"
        if (available.length === 0) return ""
        if (available.length === 1) return available[0]
        if (available.indexOf(current) === -1) return available[0]
        return available[(available.indexOf(current) + 1) % available.length]
    }

    function _languageBadge(code) {
        return code === "auto" ? "AU" : String(code).toUpperCase().slice(0, 2)
    }

    function toggleLanguage() {
        if (typeof languageController !== "undefined" && languageController)
            languageController.cycle()
    }

    // Keyboard access to the core loop (S5-5 groundwork).
    Shortcut {
        sequence: root.isMacOS ? "Meta+D" : "Ctrl+D"
        onActivated: if (root.dictation && !root.transcribing) root.dictation.toggle()
    }
    Shortcut {
        sequence: root.isMacOS ? "Ctrl+Alt+Shift+L" : "Ctrl+Alt+Shift+L"
        onActivated: root.toggleLanguage()
    }
    Shortcut {
        sequence: root.isMacOS ? "Meta+Shift+C" : "Ctrl+Shift+C"
        onActivated: root.copyEditorText()
    }
    Shortcut {
        sequence: root.isMacOS ? "Meta+P" : "Ctrl+P"
        onActivated: {
            var pc = (typeof proofreadController !== "undefined" && proofreadController)
                     ? proofreadController : null
            if (pc && !pc.busy && editor.length > 0) {
                proofreadDialog.mode = "manual"
                proofreadDialog.original = editor.text
                proofreadDialog.startRequest(editor.text, levelBox.currentValue)
            }
        }
    }

    color: pal.window
    palette.window: pal.window
    palette.windowText: pal.text
    palette.base: pal.surface
    palette.text: pal.text
    palette.button: pal.surface
    palette.buttonText: pal.text
    palette.highlight: pal.accent
    palette.highlightedText: pal.onAccent
    palette.placeholderText: pal.textMuted

    function appendToEditor(text) {
        if (text.length === 0) return
        var existing = editor.text
        if (existing.length > 0 && !existing.endsWith(" ") && !existing.endsWith("\n"))
            editor.insert(editor.length, " ")
        editor.insert(editor.length, text)
    }

    function copyEditorText() {
        // Copy the full current editor value directly.  Using the shared
        // clipboard controller avoids a focus/selection-dependent TextArea
        // copy when several dictated segments have been appended.
        if (!editor || editor.text.length === 0) return
        var rc = (typeof recentSegmentsController !== "undefined" && recentSegmentsController)
                 ? recentSegmentsController : null
        if (rc) {
            rc.copy(editor.text)
            return
        }
        editor.selectAll()
        editor.copy()
        editor.deselect()
    }

    function dialogWidth(maxWidth) {
        return Math.min(root.width - 32, maxWidth)
    }

    function availableScreenWidth() {
        return Math.max(320, Screen.desktopAvailableWidth || Screen.width || 1024)
    }

    function availableScreenHeight() {
        return Math.max(320, Screen.desktopAvailableHeight || Screen.height || 768)
    }

    function windowDimension(saved, fallback, minimum, available) {
        var maximum = Math.max(320, available - 32)
        var lower = Math.min(minimum, maximum)
        var value = Number(saved)
        if (!isFinite(value) || value < 1)
            value = fallback
        return Math.round(Math.max(lower, Math.min(maximum, value)))
    }

    // The first-run wizard now covers what the welcome dialog used to say,
    // so a finished wizard only records that the welcome was seen. The
    // dialog stays reachable from Help for returning users.
    function maybeShowWelcome() {
        if (!settingsService || !settingsService.onboardingDone || settingsService.welcomeSeen)
            return
        settingsService.welcomeSeen = true
    }

    // Hotkey gestures as shown in onboarding and Help, per platform.
    function hotkeyGuide() {
        if (root.isMacOS)
            return [
                { keys: qsTr("Double-press left ⌘"), action: qsTr("Start or stop recording") },
                { keys: qsTr("Hold ⇧ + double-press left ⌘"), action: qsTr("Record with the other proofreading choice") },
                { keys: qsTr("Double-press right ⌘"), action: qsTr("Switch dictation language") }
            ]
        if (Qt.platform.os === "windows")
            return [
                { keys: "Ctrl+Alt+D", action: qsTr("Start or stop recording") },
                { keys: "Ctrl+Alt+Shift+D", action: qsTr("Record with the other proofreading choice") },
                { keys: "Ctrl+Alt+Shift+L", action: qsTr("Switch dictation language") }
            ]
        return [
            { keys: "Ctrl+Alt+D", action: qsTr("Start or stop recording") },
            { keys: "Ctrl+Alt+Shift+D", action: qsTr("Record with the other proofreading choice") },
            { keys: "Ctrl+Alt+Shift+L", action: qsTr("Switch dictation language") }
        ]
    }

    function pad2(value) {
        return value < 10 ? "0" + value : "" + value
    }

    function recordingFormat() {
        var fmt = settingsService ? settingsService.recordingFormat : "ogg"
        return fmt === "wav" ? "wav" : "ogg"
    }

    function recordingExtension() {
        return recordingFormat()
    }

    function recordingFilename(format) {
        var fmt = format === "wav" ? "wav" : "ogg"
        var now = new Date()
        var stamp = now.getFullYear()
            + pad2(now.getMonth() + 1)
            + pad2(now.getDate())
            + "-"
            + pad2(now.getHours())
            + pad2(now.getMinutes())
            + pad2(now.getSeconds())
        return "viska-recording-" + stamp + "." + fmt
    }

    function asUrlString(value) {
        if (!value)
            return ""
        return value.toString ? value.toString() : "" + value
    }

    function ensureFileUrl(value) {
        var text = asUrlString(value)
        if (text.length === 0)
            return ""
        return text.indexOf("file://") === 0 ? text : "file://" + text
    }

    function defaultRecordingFolderUrl() {
        var folder = asUrlString(settingsService ? settingsService.recordingSaveDir : "")
        if (!folder || folder.length === 0)
            folder = asUrlString(StandardPaths.writableLocation(StandardPaths.DownloadLocation))
        if (!folder || folder.length === 0)
            folder = asUrlString(StandardPaths.writableLocation(StandardPaths.HomeLocation))
        return ensureFileUrl(folder)
    }

    function defaultRecordingUrl(format) {
        var folder = defaultRecordingFolderUrl()
        if (folder.endsWith("/"))
            return folder + recordingFilename(format)
        return folder + "/" + recordingFilename(format)
    }

    function recordingFormatFromUrl(url) {
        var value = url ? url.toString().toLowerCase() : ""
        if (value.endsWith(".wav"))
            return "wav"
        if (value.endsWith(".ogg"))
            return "ogg"
        return recordingFormat()
    }

    function displayFolder(folder) {
        var value = asUrlString(folder)
        if (value.length === 0)
            value = defaultRecordingFolderUrl()
        if (value.indexOf("file://") === 0)
            value = decodeURIComponent(value.substring(7))
        return value
    }

    function folderUrlFromFileUrl(url) {
        var value = ensureFileUrl(url)
        var idx = value.lastIndexOf("/")
        if (idx <= "file://".length)
            return "file:///"
        return value.substring(0, idx)
    }

    function fileNameFromUrl(url) {
        var value = asUrlString(url)
        var idx = value.lastIndexOf("/")
        return idx >= 0 ? decodeURIComponent(value.substring(idx + 1)) : value
    }

    function joinFolderAndName(folder, name) {
        var base = ensureFileUrl(folder)
        var cleanName = encodeURIComponent(name).replace(/%2F/g, "/")
        return base.endsWith("/") ? base + cleanName : base + "/" + cleanName
    }

    function parentFolderUrl(folder) {
        var value = ensureFileUrl(folder)
        if (value === "file:///" || value === "file://")
            return "file:///"
        while (value.length > "file:///".length && value.endsWith("/"))
            value = value.substring(0, value.length - 1)
        var idx = value.lastIndexOf("/")
        if (idx <= "file://".length)
            return "file:///"
        return value.substring(0, idx)
    }

    function placesModel() {
        function place(label, location) {
            var url = ensureFileUrl(StandardPaths.writableLocation(location))
            return url.length > 0 ? { label: label, url: url } : null
        }
        var result = []
        var items = [
            place(qsTr("Home"), StandardPaths.HomeLocation),
            place(qsTr("Desktop"), StandardPaths.DesktopLocation),
            place(qsTr("Downloads"), StandardPaths.DownloadLocation),
            place(qsTr("Documents"), StandardPaths.DocumentsLocation),
            place(qsTr("Music"), StandardPaths.MusicLocation),
            place(qsTr("Pictures"), StandardPaths.PicturesLocation),
            place(qsTr("Videos"), StandardPaths.MoviesLocation)
        ]
        for (var i = 0; i < items.length; i++) {
            if (items[i] !== null)
                result.push(items[i])
        }
        return result
    }

    function saveLatestRecording() {
        if (!root.dictation || !root.dictation.hasLastRecording)
            return
        var fmt = recordingFormat()
        if (settingsService && settingsService.recordingSaveMode === "folder") {
            if (root.dictation.saveLastRecording(defaultRecordingUrl(fmt), fmt))
                root.lastError = ""
            return
        }
        fileDialog.openSave(defaultRecordingUrl(fmt))
    }

    function transcribeAudioFile() {
        if (!root.dictation || root.listening || root.transcribing)
            return
        root.dictation.chooseAudioFileForTranscription(
            defaultRecordingFolderUrl(), qsTr("Transcribe audio file"))
    }

    function proofreadLevelOptions() {
        return [
            { label: qsTr("Grammar", "proofread mode"), value: "grammar" },
            { label: qsTr("Intuitive", "proofread mode"), value: "intuitive" }
        ]
    }

    function proofreadLevelDescription(level) {
        if (level === "intuitive")
            return qsTr("Understands context: removes filler words, false starts and cut-off sentences, and fills in words that are clearly missing.")
        return qsTr("Fixes spelling, punctuation and grammar with minimal changes. Your wording and spoken style stay.")
    }

    // Opens Settings scrolled to the proofreading section (from the host dialog).
    function openProofreadingSettings() {
        settingsDialog.open()
        Qt.callLater(function() {
            var y = proofreadingHeading.mapToItem(settingsScroll.contentItem, 0, 0).y
            var maxY = Math.max(0, settingsScroll.contentHeight - settingsScroll.height)
            settingsScroll.contentY = Math.max(0, Math.min(maxY, y - 12))
        })
    }

    function scrollSettingsBy(pixelDelta, angleDelta) {
        if (!settingsScroll)
            return
        var delta = pixelDelta && pixelDelta.y !== 0 ? pixelDelta.y
                  : (angleDelta ? angleDelta.y / 8 : 0)
        if (delta === 0)
            return
        var maxY = Math.max(0, settingsScroll.contentHeight - settingsScroll.height)
        settingsScroll.contentY = Math.max(0, Math.min(maxY, settingsScroll.contentY - delta))
    }

    Component.onCompleted: Qt.callLater(root.maybeShowWelcome)

    Connections {
        target: root.dictation
        function onPartialText(text) { root.partial = text }
        function onNoticeOccurred(message, detail) {
            root.notice = detail.length > 0 ? message + " — " + detail : message
        }
        function onErrorOccurred(message, hint) {
            root.lastError = hint.length > 0 ? message + " — " + hint : message
        }
    }

    Connections {
        target: (typeof finalizationPipeline !== "undefined" && finalizationPipeline)
                ? finalizationPipeline : null
        function onFinalText(text) {
            root.partial = ""
        }
        function onStatusChanged(message) { root.lastError = message }
    }

    // The router, rather than every finalization, decides whether text belongs
    // in Viska's editor.  A global/background recording must not append here
    // after it has been delivered to another application.
    Connections {
        target: (typeof outputRouter !== "undefined" && outputRouter)
                ? outputRouter : null
        function onEditorReady(text) { root.appendToEditor(text) }
        function onDeliveryFailed(message, hint) {
            root.lastError = hint.length > 0 ? message + " — " + hint : message
        }
    }

    Connections {
        target: appController
        function onStateChanged(state) {
            if (state === "listening") { root.lastError = ""; root.notice = ""; root.partial = "" }
        }
    }

    Connections {
        target: settingsService
        function onOnboardingDoneChanged(done) {
            if (done)
                Qt.callLater(root.maybeShowWelcome)
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 24
        spacing: 14

        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 8

            Label {
                font.pixelSize: 20
                color: root.listening ? pal.accent : pal.text
                text: {
                    switch (root.dictationState) {
                    case "listening":
                        // Say when this recording will be proofread, so the
                        // second hotkey's effect is visible while speaking.
                        return root.dictation && root.dictation.recordingProofreads
                               ? qsTr("Listening… (proofreading after)")
                               : qsTr("Listening…")
                    case "transcribing": return qsTr("Transcribing…")
                    case "error": return qsTr("Something went wrong")
                    default: return qsTr("Ready")
                    }
                }
            }

            // Explicit badge while a cloud engine is selected (roadmap S3-6).
            Rectangle {
                visible: root.dictation && root.dictation.isCloud
                radius: height / 2
                color: pal.accent
                implicitWidth: cloudBadge.implicitWidth + 14
                implicitHeight: cloudBadge.implicitHeight + 4
                Label {
                    id: cloudBadge
                    anchors.centerIn: parent
                    font.pixelSize: 11
                    font.bold: true
                    color: pal.onAccent
                    text: qsTr("cloud")
                }
            }
        }

        // Big everyday controls: keep record visually centered under status.
        Item {
            id: topControls
            Layout.fillWidth: true
            Layout.preferredHeight: 96
            readonly property int sideSpacing: width < 720 ? 12 : 26

            Row {
                id: leftTopControls
                anchors.right: recordButton.left
                anchors.rightMargin: topControls.sideSpacing
                anchors.verticalCenter: recordButton.verticalCenter
                spacing: topControls.sideSpacing

                // Big language switcher — rotates between the mapped languages
                Rectangle {
                    id: bigLanguageChip
                    width: 64
                    height: 48
                    radius: 24
                    color: pal.accent

                    Column {
                        anchors.centerIn: parent
                        spacing: 0
                        Label {
                            anchors.horizontalCenter: parent.horizontalCenter
                            font.bold: true
                            font.pixelSize: 17
                            color: pal.onAccent
                            text: settingsService
                                  ? root._languageBadge(settingsService.activeLanguage) : "SV"
                        }
                        Label {
                            anchors.horizontalCenter: parent.horizontalCenter
                            font.pixelSize: 9
                            color: pal.onAccent
                            opacity: 0.8
                            text: "⇄ " + root._nextLanguage().toUpperCase()
                            visible: root.availableLanguages.length > 1
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: root.pointingCursorShape
                        hoverEnabled: true
                        enabled: root.availableLanguages.length > 1
                        onClicked: root.toggleLanguage()
                        ToolTip.visible: containsMouse
                        ToolTip.text: root.availableLanguages.length > 1
                            ? qsTr("Dictation language — click to switch (Ctrl+Alt+Shift+L)")
                            : qsTr("Dictation language — install another model to switch")
                    }
                }

                // Compact header actions are all equal-size, icon-only circles.
                HeaderActionButton {
                    id: copyButton
                    kind: "copy"
                    actionEnabled: editor.length > 0
                    accessibleName: qsTr("Copy")
                    accessibleDescription: qsTr("Copy all text to the clipboard")
                    onTriggered: root.copyEditorText()
                }
            }

            // Record button with a state ring
            Item {
                id: recordButton
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.verticalCenter: parent.verticalCenter
                width: 92
                height: 92

                Rectangle {
                    id: ring
                    anchors.fill: parent
                    radius: width / 2
                    color: "transparent"
                    border.width: 4
                    border.color: root.listening ? pal.danger
                                : root.transcribing ? pal.accent : pal.border
                    opacity: root.listening ? 0.88 : 1.0
                    // The ring breathes with the input level while listening.
                    scale: root.listening && root.dictation
                           ? 1.0 + Math.min(0.13, 0.025 + root.dictation.level * 0.28) : 1.0
                    Behavior on scale { NumberAnimation { duration: 80 } }
                }

                Item {
                    id: recordingOrbit
                    anchors.fill: parent
                    visible: root.listening
                    opacity: 0.42

                    Rectangle {
                        width: 7
                        height: 7
                        radius: 3.5
                        color: pal.danger
                        x: Math.round((parent.width - width) / 2)
                        y: 3
                    }

                    RotationAnimation on rotation {
                        running: root.listening
                        loops: Animation.Infinite
                        from: 0
                        to: 360
                        duration: 2600
                    }
                }

                Rectangle {
                    anchors.centerIn: parent
                    width: 64
                    height: 64
                    radius: 32
                    color: root.listening ? pal.danger : pal.accent
                    opacity: recordMouse.enabled ? 1.0 : 0.5

                    Rectangle {
                        anchors.centerIn: parent
                        width: root.listening ? 22 : 26
                        height: root.listening ? 22 : 26
                        radius: root.listening ? 4 : 13
                        color: pal.onAccent
                        visible: !root.transcribing
                    }

                    BusyIndicator {
                        anchors.centerIn: parent
                        width: 36
                        height: 36
                        running: root.transcribing
                        visible: root.transcribing
                    }
                }

                MouseArea {
                    id: recordMouse
                    anchors.fill: parent
                    enabled: !root.transcribing && root.dictation !== null
                    cursorShape: enabled ? root.pointingCursorShape : Qt.ArrowCursor
                    onClicked: root.dictation.toggle()
                }
            }

            Row {
                id: rightTopControls
                anchors.left: recordButton.right
                anchors.leftMargin: topControls.sideSpacing
                anchors.verticalCenter: recordButton.verticalCenter
                spacing: topControls.sideSpacing

                HeaderActionButton {
                    id: clearButton
                    kind: "clear"
                    actionEnabled: editor.length > 0
                    destructive: true
                    accessibleName: qsTr("Clear")
                    accessibleDescription: qsTr("Clear all text from the editor")
                    onTriggered: editor.clear()
                }

                HeaderActionButton {
                    id: importAudioButton
                    kind: "import"
                    actionEnabled: root.dictation && !root.listening && !root.transcribing
                    accessibleName: qsTr("Import audio file")
                    accessibleDescription: qsTr("Choose an audio file to transcribe")
                    onTriggered: root.transcribeAudioFile()
                }

                HeaderActionButton {
                    id: saveRecordingButton
                    kind: "save"
                    actionEnabled: root.dictation && root.dictation.hasLastRecording
                    accessibleName: qsTr("Save latest recording")
                    accessibleDescription: qsTr("Save the latest recording")
                    onTriggered: root.saveLatestRecording()
                }
            }
        }

        Label {
            Layout.fillWidth: true
            visible: root.lastError.length > 0
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
            color: pal.danger
            text: root.lastError
        }

        Label {
            Layout.fillWidth: true
            visible: root.notice.length > 0
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
            color: pal.textMuted
            text: root.notice
        }

        // The editor box keeps its place in the layout whatever arrives: the live
        // preview scrolls inside it instead of growing below it and squeezing it.
        Rectangle {
            id: editorBox
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 140
            radius: 8
            clip: true
            color: pal.surface
            border.color: pal.border
            border.width: 1

            Flickable {
                id: editorFlick
                anchors.fill: parent
                anchors.margins: 14
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                flickableDirection: Flickable.VerticalFlick
                contentWidth: width
                contentHeight: Math.max(height, editorColumn.implicitHeight)
                ScrollBar.vertical: ViskaScrollBar {
                    policy: editorFlick.contentHeight > editorFlick.height + 1
                            ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                }

                function followPreview() {
                    if (contentHeight > height)
                        contentY = contentHeight - height
                }
                onContentHeightChanged: if (livePreview.visible) followPreview()

                Column {
                    id: editorColumn
                    width: Math.max(0, editorFlick.width - 20)
                    spacing: editor.text.length > 0 ? 6 : 0

                    TextEdit {
                        id: editor
                        objectName: "editor"
                        width: parent.width
                        // Fill the box while there is no preview, so a click anywhere
                        // places the cursor; shrink to the text while one streams in.
                        height: livePreview.visible
                                ? (text.length > 0 ? contentHeight : 0)
                                : Math.max(editorFlick.height, contentHeight)
                        wrapMode: TextEdit.Wrap
                        font.pixelSize: 15
                        color: pal.text
                        selectedTextColor: pal.selectionText
                        selectionColor: pal.accent
                        cursorVisible: false
                        selectByMouse: true
                        persistentSelection: true
                        textFormat: TextEdit.PlainText
                    }

                    Label {
                        id: livePreview
                        objectName: "livePreview"
                        width: parent.width
                        visible: root.partial.length > 0
                        wrapMode: Text.WordWrap
                        font.pixelSize: 15
                        font.italic: true
                        color: pal.textMuted
                        text: root.partial
                        onTextChanged: Qt.callLater(editorFlick.followPreview)
                    }
                }
            }

            Label {
                anchors.fill: parent
                anchors.margins: 14
                visible: editor.text.length === 0 && root.partial.length === 0
                text: qsTr("Dictated text appears here…")
                color: pal.textMuted
                font.pixelSize: 15
            }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: width < 720 ? 2 : 5
            columnSpacing: 8
            rowSpacing: 8
            uniformCellWidths: true

            Button {
                Layout.fillWidth: true
                text: qsTr("Cut all")
                enabled: editor.length > 0
                onClicked: { editor.selectAll(); editor.cut() }
            }
            Button {
                Layout.fillWidth: true
                text: qsTr("Undo")
                enabled: editor.canUndo
                onClicked: editor.undo()
            }
            ComboBox {
                id: levelBox
                Layout.fillWidth: true
                textRole: "label"
                valueRole: "value"
                model: root.proofreadLevelOptions()
                ToolTip.visible: hovered
                ToolTip.delay: 600
                ToolTip.text: root.proofreadLevelDescription(currentValue)
                function sync() {
                    currentIndex = Math.max(0, indexOfValue(
                        settingsService ? settingsService.proofreadLevel : "grammar"))
                }
                Component.onCompleted: sync()
                onModelChanged: sync()
                onActivated: if (settingsService) settingsService.proofreadLevel = currentValue
                Connections {
                    target: settingsService
                    function onProofreadLevelChanged() { levelBox.sync() }
                }
            }
            Button {
                Layout.fillWidth: true
                readonly property var pc:
                    (typeof proofreadController !== "undefined" && proofreadController)
                    ? proofreadController : null
                text: qsTr("Proofread locally")
                ToolTip.visible: hovered
                ToolTip.text: qsTr("Ollama on this computer — nothing leaves the machine")
                enabled: editor.length > 0 && pc && !pc.busy
                onClicked: {
                    proofreadDialog.mode = "manual"
                    proofreadDialog.original = editor.text
                    proofreadDialog.startRequest(editor.text, levelBox.currentValue, "ollama")
                }
            }
            Button {
                Layout.fillWidth: true
                readonly property var pc:
                    (typeof proofreadController !== "undefined" && proofreadController)
                    ? proofreadController : null
                text: qsTr("Cloud proofread")
                ToolTip.visible: hovered
                ToolTip.text: qsTr("Sends the text to the cloud provider chosen in Settings")
                enabled: editor.length > 0 && pc && !pc.busy
                onClicked: {
                    proofreadDialog.mode = "manual"
                    proofreadDialog.original = editor.text
                    proofreadDialog.startRequest(editor.text, levelBox.currentValue,
                        settingsService ? settingsService.proofreadCloudProvider
                                        : "ollama-cloud")
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Label {
                color: pal.textMuted
                text: qsTr("Engine")
            }

            ComboBox {
                id: engineBox
                objectName: "engineBox"
                Layout.fillWidth: true
                textRole: "label"
                valueRole: "value"
                model: {
                    var items = [{
                        label: qsTr("Local — private, on this computer"),
                        value: "local"
                    }]
                    items.push({ label: qsTr("Remote GPU (Viska host)"),
                                 value: "remote-host" })
                    var cp = (typeof cloudProviders !== "undefined" && cloudProviders)
                             ? cloudProviders.providers : []
                    for (var i = 0; i < cp.length; i++) {
                        if (cp[i].hasKey && cp[i].stt)
                            items.push({ label: cp[i].name + " (" + qsTr("cloud") + ")",
                                         value: cp[i].id })
                    }
                    return items
                }
                function sync() {
                    var idx = indexOfValue(settingsService ? settingsService.engine : "local")
                    currentIndex = idx >= 0 ? idx : 0
                }
                Component.onCompleted: sync()
                onModelChanged: sync()
                Connections {
                    target: settingsService
                    function onEngineChanged() { engineBox.sync() }
                }
                onActivated: {
                    if (settingsService) settingsService.engine = currentValue
                    // Nothing to send to yet: ask for the address and token right away.
                    if (currentValue === "remote-host" && remoteHostDialog.rc
                            && (remoteHostDialog.rc.url.length === 0
                                || !remoteHostDialog.rc.hasToken))
                        remoteHostDialog.open()
                }
            }

            Button {
                visible: settingsService && settingsService.engine === "remote-host"
                text: qsTr("Host settings…")
                onClicked: remoteHostDialog.open()
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                color: root.dictation && root.dictation.modelName.length > 0
                       ? pal.textMuted : pal.danger
                text: root.dictation && root.dictation.modelName.length > 0
                      ? qsTr("Model: %1").arg(root.dictation.modelName)
                      : qsTr("No speech model installed yet — run the setup guide.")
            }

            Label {
                font.pixelSize: 11
                color: pal.textMuted
                text: typeof appVersion !== "undefined" ? "v" + appVersion : ""
            }

            // Always-visible dictation-language chip, bottom right (S5-8).
            Rectangle {
                id: languageChip
                radius: height / 2
                color: pal.accent
                implicitWidth: chipLabel.implicitWidth + 20
                implicitHeight: chipLabel.implicitHeight + 8

                Label {
                    id: chipLabel
                    anchors.centerIn: parent
                    font.bold: true
                    color: pal.onAccent
                    text: settingsService
                          ? root._languageBadge(settingsService.activeLanguage) : "SV"
                }

                MouseArea {
                    anchors.fill: parent
                    cursorShape: root.pointingCursorShape
                    hoverEnabled: true
                    enabled: root.availableLanguages.length > 1
                    onClicked: root.toggleLanguage()
                    ToolTip.visible: containsMouse
                    ToolTip.text: root.availableLanguages.length > 1
                        ? qsTr("Dictation language — click to switch (%1)").arg(
                              settingsService
                              ? (root.isMacOS ? settingsService.macosLanguageHotkey
                                              : settingsService.hotkeyLanguage)
                              : "ctrl+alt+shift+l")
                        : qsTr("Dictation language — install another model to switch")
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: pal.border
        }

        // Keep the main surface calm; secondary tools live in one menu.
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            spacing: 10

            Button {
                id: mainMenuButton
                flat: true
                text: qsTr("Menu")
                onClicked: mainMenu.open()

                Menu {
                    id: mainMenu
                    y: -height

                    MenuItem {
                        // Mirrors the second recording hotkey.
                        enabled: root.dictation !== null && !root.listening && !root.transcribing
                        text: settingsService && settingsService.proofreadAuto
                              ? qsTr("Record without proofreading")
                              : qsTr("Record with proofreading")
                        onTriggered: if (root.dictation && root.dictation.toggleAlternate)
                            root.dictation.toggleAlternate()
                    }
                    MenuItem {
                        checkable: true
                        checked: settingsService ? settingsService.proofreadAuto : false
                        text: qsTr("Proofread automatically")
                        onTriggered: if (settingsService) settingsService.proofreadAuto = checked
                    }
                    MenuSeparator {}
                    MenuItem {
                        text: qsTr("Recent segments")
                        onTriggered: recentSegmentsDialog.open()
                    }
                    MenuItem {
                        text: qsTr("History")
                        onTriggered: {
                            if (typeof historyController !== "undefined" && historyController)
                                historyController.refresh()
                            historyDialog.open()
                        }
                    }
                    MenuSeparator {}
                    MenuItem {
                        text: qsTr("Models")
                        onTriggered: {
                            if (typeof modelsController !== "undefined" && modelsController)
                                modelsController.refresh()
                            modelsDialog.open()
                        }
                    }
                    MenuItem {
                        text: qsTr("Settings")
                        onTriggered: settingsDialog.open()
                    }
                    MenuSeparator {}
                    MenuItem {
                        text: qsTr("Help")
                        onTriggered: helpDialog.open()
                    }
                    MenuItem {
                        text: qsTr("Show the introduction again")
                        onTriggered: if (settingsService) settingsService.onboardingDone = false
                    }
                    MenuItem {
                        text: qsTr("About")
                        onTriggered: aboutDialog.open()
                    }
                }
            }
        }
    }

    Window {
        id: macStatusOverlay
        // Screen.width can read 0 while the window moves between displays.
        width: Screen.width > 64 ? Math.min(440, Screen.width - 32) : 440
        height: 58
        x: Screen.width > 64 ? Math.round((Screen.width - width) / 2) : 0
        y: 28
        color: "transparent"
        // Listening ends one signal before transcribing begins. Binding
        // visibility straight to both hid and re-showed this transparent
        // native window within one frame, just as Whisper started heavy
        // Metal work; macOS then briefly showed the window's black backing
        // (field report on a Mac mini). Show at once, hide only after a
        // short, cancellable delay, so a stop never orders the window out.
        readonly property bool wanted: root.isMacOS && (root.listening || root.transcribing)
        property bool shown: false
        visible: shown
        onWantedChanged: {
            if (wanted) {
                overlayHideTimer.stop()
                shown = true
            } else {
                overlayHideTimer.restart()
            }
        }
        flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
               | Qt.WindowDoesNotAcceptFocus

        Timer {
            id: overlayHideTimer
            interval: 400
            onTriggered: macStatusOverlay.shown = macStatusOverlay.wanted
        }

        Rectangle {
            anchors.fill: parent
            radius: 18
            color: "#e61e1f22"
            border.width: 1
            border.color: root.listening ? pal.danger : pal.accent

            Row {
                anchors.centerIn: parent
                spacing: 10

                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 13
                    height: 13
                    radius: width / 2
                    color: root.listening ? pal.danger : pal.accent

                    SequentialAnimation on opacity {
                        running: macStatusOverlay.visible && root.listening
                        loops: Animation.Infinite
                        NumberAnimation { to: 0.35; duration: 650 }
                        NumberAnimation { to: 1.0; duration: 650 }
                    }
                }

                Label {
                    anchors.verticalCenter: parent.verticalCenter
                    width: macStatusOverlay.width - 52
                    color: "#ffffff"
                    font.bold: true
                    text: root.listening
                          ? qsTr("Recording — double-tap Command to stop")
                          : qsTr("Transcribing…")
                }
            }
        }
    }

    ViskaDialog {
        id: welcomeDialog
        objectName: "welcomeDialog"
        width: root.dialogWidth(640)
        title: qsTr("Welcome to Viska")
        standardButtons: Dialog.Close
        onClosed: {
            if (settingsService && !settingsService.welcomeSeen)
                settingsService.welcomeSeen = true
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 14

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                font.pixelSize: 15
                text: qsTr("Viska is ready. Record with the round button or your configured hotkey, then stop recording when you want the text transcribed.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Local models keep dictation private on this computer. Cloud engines are optional and only used when you select one.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Open Help any time for setup notes, proofreading tips and shortcuts.")
            }

            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 8
                Button {
                    text: qsTr("Open Help")
                    onClicked: {
                        welcomeDialog.close()
                        helpDialog.open()
                    }
                }
                Button {
                    highlighted: true
                    text: qsTr("Get started")
                    onClicked: welcomeDialog.close()
                }
            }
        }
    }

    ViskaDialog {
        id: helpDialog
        objectName: "helpDialog"
        width: root.dialogWidth(780)
        height: Math.min(parent.height - 32, 620)
        title: qsTr("Help")
        standardButtons: Dialog.Close

        ScrollView {
            id: helpScroll
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
            ScrollBar.vertical: ViskaScrollBar {}

            ColumnLayout {
                width: helpScroll.availableWidth
                spacing: 14

                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    color: pal.accent
                    text: qsTr("How dictation works")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Choose an engine and model, press the round record button, speak, then stop recording. By default Viska keeps listening until you stop manually, so pauses do not start transcription unless you enable silence auto-stop.")
                }

                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Output and hotkeys")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: root.isMacOS
                          ? qsTr("On macOS, finished text is copied to the clipboard for Command+V. The double-press gestures and shortcuts require Input Monitoring; Viska explains the permission under System-wide dictation.")
                          : root.isWindows
                            ? qsTr("Windows uses global key combinations; double-press Ctrl can be enabled in Settings. Finished text can be pasted safely into the external window that was active when recording stopped.")
                            : qsTr("Use Settings to choose whether text is typed into the active window, copied to the clipboard, both, or kept in the app. On Wayland, system-wide shortcuts may require the portal setup shown under System-wide dictation.")
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 14
                    rowSpacing: 6
                    Repeater {
                        model: root.hotkeyGuide()
                        delegate: Label {
                            Layout.row: index
                            Layout.column: 0
                            font.bold: true
                            color: pal.text
                            text: modelData.keys
                        }
                    }
                    Repeater {
                        model: root.hotkeyGuide()
                        delegate: Label {
                            Layout.row: index
                            Layout.column: 1
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.textMuted
                            text: modelData.action
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Local and cloud models")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Local Whisper models run on this computer. Optional cloud providers such as Deepgram, OpenAI, OpenRouter, xAI, Gemini and Mistral can be configured from Cloud providers when you want their models inside the same desktop workflow.")
                }

                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Proofreading")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Two modes: Grammar fixes spelling, punctuation and grammar with minimal changes; Intuitive also removes filler words, false starts and cut-off sentences. Turn on automatic proofreading in Settings, or use the second recording hotkey to proofread a single recording. Local proofreading runs through Ollama on this computer; the recommended cloud option, DeepSeek V4.1 Flash on Ollama Cloud, does not log or train on your text.")
                }

                Label {
                    Layout.fillWidth: true
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Tips")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Keep silence auto-stop off for longer dictation. Test your microphone before long sessions. If direct typing is blocked in a terminal or secure field, use clipboard output instead.")
                }

                RowLayout {
                    Layout.fillWidth: true
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.textMuted
                        text: qsTr("Need support? Copy a privacy-safe diagnostics summary.")
                    }
                    Button {
                        objectName: "copyDiagnosticsButton"
                        text: qsTr("Copy diagnostics")
                        enabled: typeof diagnosticsController !== "undefined"
                                 && diagnosticsController
                        Accessible.name: text
                        onClicked: diagnosticsController.copyDiagnostics()
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: aboutDialog
        objectName: "aboutDialog"
        width: root.dialogWidth(620)
        title: qsTr("About Viska")
        standardButtons: Dialog.Close

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                font.pixelSize: 16
                font.bold: true
                text: typeof appVersion !== "undefined"
                      ? qsTr("Viska %1").arg(appVersion)
                      : qsTr("Viska")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Local-first speech-to-text for Linux and macOS, with local Whisper models and optional cloud engines.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.RichText
                color: pal.textMuted
                linkColor: pal.accent
                text: qsTr("Website: <a href=\"https://getviska.app/\">getviska.app</a>")
                onLinkActivated: function(link) { Qt.openUrlExternally(link) }
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.RichText
                color: pal.textMuted
                linkColor: pal.accent
                text: qsTr("Built by <a href=\"https://aeonmedia.group/\">Aeon Media Group</a>.")
                onLinkActivated: function(link) { Qt.openUrlExternally(link) }
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Privacy note: local dictation and local proofreading stay on this computer. Cloud features are optional and require your own provider configuration.")
            }
        }
    }

    ViskaAuxiliaryWindow {
        id: settingsDialog
        objectName: "settingsDialog"
        defaultWindowWidth: 820
        defaultWindowHeight: 680
        persistedWidth: settingsService ? settingsService.settingsWindowWidth : 820
        persistedHeight: settingsService ? settingsService.settingsWindowHeight : 680
        title: qsTr("Settings")
        onPersistedGeometryChanged: function(windowWidth, windowHeight) {
            if (!settingsService)
                return
            settingsService.settingsWindowWidth = windowWidth
            settingsService.settingsWindowHeight = windowHeight
        }

        function bundledProofreadPrompt() {
            return (typeof proofreadController !== "undefined" && proofreadController)
                   ? proofreadController.promptPreview(autoProofreadLevelBox.currentValue) : ""
        }

        function syncProofreadPromptEditor() {
            if (!settingsService)
                return
            var effective = settingsService.proofreadCustomPrompt.length > 0
                    ? settingsService.proofreadCustomPrompt : bundledProofreadPrompt()
            if (customPromptArea.text !== effective)
                customPromptArea.text = effective
        }

        function scrollPromptThenSettings(pixelDelta, angleDelta) {
            var delta = pixelDelta && pixelDelta.y !== 0 ? pixelDelta.y
                      : (angleDelta ? angleDelta.y / 8 : 0)
            if (delta === 0)
                return
            var maxY = Math.max(0, customPromptFlick.contentHeight - customPromptFlick.height)
            var nextY = Math.max(0, Math.min(maxY, customPromptFlick.contentY - delta))
            if (nextY !== customPromptFlick.contentY) {
                customPromptFlick.contentY = nextY
                return
            }
            root.scrollSettingsBy(pixelDelta, angleDelta)
        }

        onOpened: syncProofreadPromptEditor()

        Flickable {
            id: settingsScroll
            objectName: "settingsFlick"
            anchors.fill: parent
            anchors.margins: 24
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            contentWidth: width
            contentHeight: settingsColumn.implicitHeight
            ScrollBar.vertical: ViskaScrollBar {
                policy: settingsScroll.contentHeight > settingsScroll.height + 1
                        ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            }

            ColumnLayout {
                id: settingsColumn
                width: Math.max(0, settingsScroll.width - 20)
                spacing: 14

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Appearance")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Label { color: pal.textMuted; text: qsTr("Theme") }
                    ComboBox {
                        id: themeBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("Follow system"), value: "system" },
                            { label: qsTr("Light"), value: "light" },
                            { label: qsTr("Dark"), value: "dark" }
                        ]
                        function sync() {
                            currentIndex = indexOfValue(
                                settingsService ? settingsService.theme : "system")
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()  // retranslation rebuilds the model
                        onActivated: if (settingsService) settingsService.theme = currentValue
                    }

                    Label { color: pal.textMuted; text: qsTr("Language") }
                    ComboBox {
                        id: languageBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("System default"), value: "system" },
                            { label: "English", value: "en" },
                            { label: "Svenska", value: "sv" }
                        ]
                        function sync() {
                            currentIndex = indexOfValue(
                                settingsService ? settingsService.language : "system")
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()  // retranslation rebuilds the model
                        onActivated: if (settingsService) settingsService.language = currentValue
                    }
                }

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Dictation")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Switch {
                        Layout.fillWidth: true
                        text: qsTr("Beep on start and stop")
                        checked: settingsService ? settingsService.soundCues : true
                        onToggled: if (settingsService) settingsService.soundCues = checked
                    }

                    Item { Layout.fillWidth: true; visible: parent.columns > 1 }

                    Switch {
                        Layout.fillWidth: true
                        text: qsTr("Auto-copy")
                        checked: settingsService ? settingsService.autoCopy : true
                        onToggled: if (settingsService) settingsService.autoCopy = checked
                    }

                    Item { Layout.fillWidth: true; visible: parent.columns > 1 }

                    Switch {
                        Layout.fillWidth: true
                        text: qsTr("Remove stray subtitle lines")
                        checked: settingsService ? settingsService.filterSubtitlePhrases : true
                        onToggled: if (settingsService) settingsService.filterSubtitlePhrases = checked
                        ToolTip.visible: hovered
                        ToolTip.delay: 600
                        ToolTip.text: qsTr("Drops lines such as “Thanks for watching” when they appear alone at the very start or end. Turn off if you dictate such phrases on purpose.")
                    }

                    Item { Layout.fillWidth: true; visible: parent.columns > 1 }

                    Label { color: pal.textMuted; text: qsTr("Silence auto-stop") }
                    ComboBox {
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("Off — stop with button or hotkey"), value: 0 },
                            { label: qsTr("1 second"), value: 1 },
                            { label: qsTr("2 seconds"), value: 2 },
                            { label: qsTr("4 seconds"), value: 4 }
                        ]
                        function sync() {
                            var seconds = settingsService
                                ? settingsService.silenceAutostopSeconds : 0
                            var idx = indexOfValue(seconds)
                            currentIndex = idx >= 0 ? idx : 0
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService)
                            settingsService.silenceAutostopSeconds = currentValue
                    }

                    Label { color: pal.textMuted; text: qsTr("Transcription mode") }
                    ComboBox {
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("Preview while processing"), value: "streaming" },
                            { label: qsTr("Batch result only"), value: "batch" }
                        ]
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(
                                settingsService ? settingsService.transcriptionMode
                                                : "streaming"))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService)
                            settingsService.transcriptionMode = currentValue
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Preview shows partial text while Viska processes the finished recording. Batch waits and inserts only the final transcript.")
                }

                Switch {
                    Layout.fillWidth: true
                    text: qsTr("Transcribe while I speak")
                    checked: settingsService ? settingsService.progressiveTranscription : false
                    onToggled: if (settingsService)
                        settingsService.progressiveTranscription = checked
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Viska transcribes in your pauses while you talk, so long dictations are ready a few seconds after you stop. Works with local Whisper models and with a Viska host that allows it. Each part is transcribed with a little less context, and the computer works while you speak.")
                }

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Recording export")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Label { color: pal.textMuted; text: qsTr("Save button") }
                    ComboBox {
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("Ask where to save each time"), value: "ask" },
                            { label: qsTr("Save to the default folder"), value: "folder" }
                        ]
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(
                                settingsService ? settingsService.recordingSaveMode : "ask"))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService)
                            settingsService.recordingSaveMode = currentValue
                    }

                    Label { color: pal.textMuted; text: qsTr("Format") }
                    ComboBox {
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("OGG (compressed)"), value: "ogg" },
                            { label: qsTr("WAV (uncompressed)"), value: "wav" }
                        ]
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(root.recordingFormat()))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService)
                            settingsService.recordingFormat = currentValue
                    }

                    Label { color: pal.textMuted; text: qsTr("Default folder") }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideMiddle
                            color: pal.text
                            text: root.displayFolder(settingsService
                                ? settingsService.recordingSaveDir : "")
                        }
                        Button {
                            text: qsTr("Choose folder")
                            onClicked: {
                                fileDialog.openFolder(root.defaultRecordingFolderUrl())
                            }
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("OGG export uses FFmpeg for compact files. WAV export works without extra tools.")
                }

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Hotkeys")
                }

                Switch {
                    text: qsTr("Global hotkeys (work while other windows have focus)")
                    checked: settingsService ? settingsService.hotkeysEnabled : true
                    onToggled: if (settingsService) settingsService.hotkeysEnabled = checked
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.isMacOS
                    spacing: 8

                    Switch {
                        Layout.fillWidth: true
                        text: qsTr("Enable double-tap left Command to start or stop dictation")
                        checked: settingsService
                                 ? settingsService.macosDoubleTapEnabled : false
                        onToggled: if (settingsService)
                            settingsService.macosDoubleTapEnabled = checked
                    }

                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.textMuted
                        text: qsTr("Global shortcut")
                    }

                    TextField {
                        Layout.fillWidth: true
                        placeholderText: "cmd+shift+d"
                        text: settingsService
                              ? settingsService.macosFallbackHotkey : "cmd+shift+d"
                        onEditingFinished: if (settingsService)
                            settingsService.macosFallbackHotkey = text
                    }

                    Label { text: qsTr("Record with the other proofreading choice") }
                    TextField {
                        Layout.fillWidth: true
                        placeholderText: "cmd+alt+shift+d"
                        text: settingsService ? settingsService.macosAltHotkey : "cmd+alt+shift+d"
                        onEditingFinished: if (settingsService)
                            settingsService.macosAltHotkey = text
                    }

                    Label { text: qsTr("Switch dictation language") }
                    TextField {
                        Layout.fillWidth: true
                        text: settingsService ? settingsService.macosLanguageHotkey
                                              : "ctrl+alt+shift+l"
                        onEditingFinished: if (settingsService)
                            settingsService.macosLanguageHotkey = text
                    }

                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("Double-press left Command to record; hold Shift while doing it for the other proofreading choice; double-press right Command to switch language. The shortcuts above remain available as fallbacks. Input Monitoring is required for app-wide keyboard listening. For a no-listener alternative, bind a macOS Shortcut to “viska --toggle”.")
                    }
                }

                GridLayout {
                    Layout.fillWidth: true
                    visible: root.isLinux || root.isWindows
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Label { color: pal.textMuted; text: qsTr("Toggle dictation") }
                    TextField {
                        Layout.fillWidth: true
                        text: settingsService ? settingsService.hotkeyToggle : "ctrl+alt+d"
                        onEditingFinished:
                            if (settingsService) settingsService.hotkeyToggle = text
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }
                    Label { color: pal.textMuted; text: qsTr("Record with the other proofreading choice") }
                    TextField {
                        Layout.fillWidth: true
                        text: settingsService ? settingsService.hotkeyToggleAlt : "ctrl+alt+shift+d"
                        onEditingFinished:
                            if (settingsService) settingsService.hotkeyToggleAlt = text
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }

                    Label { visible: root.isLinux; color: pal.textMuted; text: qsTr("Push-to-talk") }
                    TextField {
                        visible: root.isLinux
                        Layout.fillWidth: true
                        text: settingsService ? settingsService.hotkeyPtt : "ctrl+shift+space"
                        onEditingFinished:
                            if (settingsService) settingsService.hotkeyPtt = text
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }
                    Label { color: pal.textMuted; text: qsTr("Switch dictation language") }
                    TextField {
                        Layout.fillWidth: true
                        text: settingsService ? settingsService.hotkeyLanguage
                                              : "ctrl+alt+shift+l"
                        onEditingFinished: if (settingsService)
                            settingsService.hotkeyLanguage = text
                    }
                }

                Label {
                    Layout.fillWidth: true
                    visible: root.isLinux
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Push-to-talk hold works through the portal or X11 backends. The evdev backend is double-tap only.")
                }

                Switch {
                    Layout.fillWidth: true
                    visible: root.isWindows
                    text: qsTr("Double-press Ctrl to dictate")
                    checked: settingsService ? settingsService.windowsDoubleTapEnabled === true : false
                    onToggled: {
                        if (checked && settingsService && !settingsService.windowsDoubleTapEnabled) {
                            checked = false
                            windowsHookConsent.open()
                        } else if (!checked && settingsService) {
                            settingsService.windowsDoubleTapEnabled = false
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.isLinux
                    spacing: 10
                    Switch {
                        id: settingsEvdevSwitch
                        text: qsTr("Double-tap to dictate (VocaLinux style)")
                        checked: settingsService ? settingsService.evdevEnabled : false
                        onToggled: {
                            if (checked && settingsService && !settingsService.evdevEnabled) {
                                checked = false
                                evdevConsent.open()
                            } else if (!checked && settingsService) {
                                settingsService.evdevEnabled = false
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Label { color: pal.textMuted; text: qsTr("Key") }
                        ComboBox {
                            Layout.fillWidth: true
                            textRole: "label"
                            valueRole: "value"
                            enabled: settingsService ? settingsService.evdevEnabled : false
                            model: [
                                { label: "Ctrl", value: "ctrl" },
                                { label: "Alt", value: "alt" },
                                { label: "Shift", value: "shift" }
                            ]
                            function sync() {
                                currentIndex = Math.max(0, indexOfValue(
                                    settingsService ? settingsService.evdevModifier : "ctrl"))
                            }
                            Component.onCompleted: sync()
                            onModelChanged: sync()
                            onActivated:
                                if (settingsService) settingsService.evdevModifier = currentValue
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    visible: root.isLinux
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Double-tap the key to start, double-tap again to stop. If you just added your user to the input group, log out and back in before testing. Backend status and fix hints live under System-wide dictation below.")
                }

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Acceleration")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Label { color: pal.textMuted; text: qsTr("Transcription device") }
                    ComboBox {
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: {
                            var profile = (typeof modelsController !== "undefined"
                                           && modelsController)
                                          ? modelsController.acceleratorProfile : "cpu"
                            if (root.isMacOS)
                                return [
                                    { label: qsTr("Auto — use Apple Metal when available"), value: "auto" },
                                    { label: qsTr("Apple Metal"), value: "metal" },
                                    { label: qsTr("CPU only"), value: "cpu" }
                                ]
                            if (profile === "vulkan")
                                return [
                                    { label: qsTr("Auto — use Vulkan when available"), value: "auto" },
                                    { label: qsTr("Vulkan"), value: "vulkan" },
                                    { label: qsTr("CPU only"), value: "cpu" }
                                ]
                            if (profile !== "nvidia-cuda")
                                return [
                                    { label: qsTr("Auto — use CPU"), value: "auto" },
                                    { label: qsTr("CPU only"), value: "cpu" }
                                ]
                            return [
                                { label: qsTr("Auto — use NVIDIA CUDA when available"), value: "auto" },
                                { label: qsTr("NVIDIA CUDA"), value: "cuda" },
                                { label: qsTr("CPU only"), value: "cpu" }
                            ]
                        }
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(
                                settingsService ? settingsService.sttDevice : "auto"))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService) settingsService.sttDevice = currentValue
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("CPU works on all supported machines and is the safe fallback. Apple Silicon uses Metal with GGML models. AMD Radeon and compatible Ryzen graphics use Viska's Vulkan GGML runtime when it is verified. NVIDIA CUDA is used by faster-whisper CT2 models.")
                }

                Label {
                    id: proofreadingHeading
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Proofreading")
                }

                Switch {
                    id: proofreadAutoSwitch
                    Layout.fillWidth: true
                    text: qsTr("Proofread automatically after each recording")
                    checked: settingsService ? settingsService.proofreadAuto : false
                    onToggled: if (settingsService) settingsService.proofreadAuto = checked
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Label { color: pal.textMuted; text: qsTr("Mode") }
                    ComboBox {
                        id: autoProofreadLevelBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: root.proofreadLevelOptions()
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(
                                settingsService ? settingsService.proofreadLevel : "grammar"))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService) settingsService.proofreadLevel = currentValue
                        Connections {
                            target: settingsService
                            function onProofreadLevelChanged() { autoProofreadLevelBox.sync() }
                        }
                    }

                    Item { visible: parent.columns > 1; implicitWidth: 1 }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: root.proofreadLevelDescription(autoProofreadLevelBox.currentValue)
                    }

                    Label { color: pal.textMuted; text: qsTr("Where") }
                    ComboBox {
                        id: proofreadTargetBox
                        objectName: "proofreadTargetBox"
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        // With a Remote GPU the host proofreads by default; the
                        // local choices then mean "on this computer instead".
                        readonly property bool remote: settingsService !== null
                            && settingsService.engine === "remote-host"
                        model: (remote
                                ? [{ label: qsTr("On the host (Remote GPU)"), value: "host" }]
                                : []).concat([
                            { label: qsTr("On this computer (Ollama)"), value: "local" },
                            { label: qsTr("In the cloud (provider below)"), value: "cloud" }
                        ])
                        function sync() {
                            if (!settingsService) return
                            var value = remote && settingsService.remoteProofreadWhere === "host"
                                    ? "host" : settingsService.proofreadTarget
                            currentIndex = Math.max(0, indexOfValue(value))
                        }
                        Component.onCompleted: sync()
                        onModelChanged: Qt.callLater(sync)
                        onActivated: {
                            if (!settingsService) return
                            if (currentValue === "host") {
                                settingsService.remoteProofreadWhere = "host"
                                return
                            }
                            if (remote) settingsService.remoteProofreadWhere = "local"
                            settingsService.proofreadTarget = currentValue
                        }
                        Connections {
                            target: settingsService
                            function onRemoteProofreadWhereChanged() { proofreadTargetBox.sync() }
                            function onProofreadTargetChanged() { proofreadTargetBox.sync() }
                        }
                    }

                    Label { color: pal.textMuted; text: qsTr("Local model (Ollama)") }
                    TextField {
                        Layout.fillWidth: true
                        placeholderText: qsTr("gemma3, gemma4:e2b or gemma4:e4b")
                        text: settingsService ? settingsService.proofreadLocalModel : ""
                        onEditingFinished:
                            if (settingsService) settingsService.proofreadLocalModel = text
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }

                    Label { color: pal.textMuted; text: qsTr("Cloud provider") }
                    ComboBox {
                        id: cloudProviderBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: {
                            var providers = (typeof proofreadController !== "undefined"
                                             && proofreadController)
                                            ? proofreadController.cloudProviders : []
                            var items = []
                            for (var i = 0; i < providers.length; i++) {
                                items.push({
                                    label: providers[i].recommended
                                           ? qsTr("%1 — recommended, no data retention")
                                                 .arg(providers[i].name)
                                           : providers[i].name,
                                    value: providers[i].id,
                                    defaultModel: providers[i].defaultModel,
                                    zeroRetention: providers[i].zeroRetention
                                })
                            }
                            return items
                        }
                        function sync() {
                            currentIndex = Math.max(0, indexOfValue(settingsService
                                ? settingsService.proofreadCloudProvider : "ollama-cloud"))
                        }
                        function defaultModel() {
                            return currentIndex >= 0 && model.length > currentIndex
                                   ? model[currentIndex].defaultModel : ""
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: {
                            if (!settingsService)
                                return
                            settingsService.proofreadCloudProvider = currentValue
                            // Model names are provider-specific; start from the new default.
                            settingsService.proofreadModel = ""
                            cloudModelField.text = ""
                        }
                    }

                    Label { color: pal.textMuted; text: qsTr("Cloud model") }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        TextField {
                            id: cloudModelField
                            Layout.fillWidth: true
                            placeholderText: qsTr("%1 (default)").arg(cloudProviderBox.defaultModel())
                            text: settingsService ? settingsService.proofreadModel : ""
                            onEditingFinished:
                                if (settingsService) settingsService.proofreadModel = text
                            WheelHandler {
                                target: null
                                onWheel: event => {
                                    root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                    event.accepted = true
                                }
                            }
                        }
                        Button {
                            id: fetchModelsButton
                            visible: cloudProviderBox.currentValue === "ollama-cloud"
                            text: qsTr("Choose…")
                            property var names: []
                            onClicked: {
                                if (typeof proofreadController !== "undefined" && proofreadController)
                                    proofreadController.fetchCloudModels(cloudProviderBox.currentValue)
                            }
                            Menu {
                                id: cloudModelMenu
                                Repeater {
                                    model: fetchModelsButton.names
                                    MenuItem {
                                        text: modelData
                                        onTriggered: {
                                            cloudModelField.text = modelData
                                            if (settingsService) settingsService.proofreadModel = modelData
                                        }
                                    }
                                }
                            }
                            Connections {
                                target: (typeof proofreadController !== "undefined")
                                        ? proofreadController : null
                                function onCloudModelsReady(providerId, names) {
                                    fetchModelsButton.names = names
                                    cloudModelMenu.popup(fetchModelsButton, 0, fetchModelsButton.height)
                                }
                                function onCloudModelsFailed(providerId, message) {
                                    proofreadStatusNote.fetchError = message
                                }
                            }
                        }
                    }
                }

                Label {
                    id: proofreadStatusNote
                    property string fetchError: ""
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    readonly property bool cloudWithoutZdr: proofreadTargetBox.currentValue === "cloud"
                        && cloudProviderBox.currentIndex >= 0
                        && cloudProviderBox.model.length > cloudProviderBox.currentIndex
                        && !cloudProviderBox.model[cloudProviderBox.currentIndex].zeroRetention
                    color: fetchError.length > 0 || cloudWithoutZdr ? pal.warning : pal.textMuted
                    text: {
                        if (fetchError.length > 0)
                            return qsTr("Could not fetch the model list: %1").arg(fetchError)
                        var where
                        if (proofreadTargetBox.currentValue === "host") {
                            // The host protocol only knows intuitive proofreading.
                            var hostMode = " " + qsTr("The host always proofreads in Intuitive mode; the mode above applies on this computer.")
                            if (!proofreadAutoSwitch.checked)
                                return qsTr("Off: recordings are delivered as transcribed. The second recording hotkey asks your Viska host to proofread.") + hostMode
                            return qsTr("Each recording is proofread on your Viska host before it is inserted. The second recording hotkey skips proofreading.") + hostMode
                        } else if (proofreadTargetBox.currentValue === "local") {
                            var localModel = settingsService
                                    && settingsService.proofreadLocalModel.length > 0
                                    ? settingsService.proofreadLocalModel : "gemma3"
                            where = qsTr("locally with Ollama (%1)").arg(localModel)
                        } else {
                            var cloudModel = cloudModelField.text.length > 0
                                    ? cloudModelField.text : cloudProviderBox.defaultModel()
                            where = qsTr("by %1 (%2)").arg(cloudProviderBox.currentText).arg(cloudModel)
                        }
                        var zdr = proofreadTargetBox.currentValue === "cloud" && !cloudWithoutZdr
                                  ? " " + qsTr("Ollama does not log or train on your text.") : ""
                        var terms = cloudWithoutZdr
                                  ? " " + qsTr("The provider's data and cost terms apply.") : ""
                        if (!proofreadAutoSwitch.checked)
                            return qsTr("Off: recordings are delivered as transcribed. The second recording hotkey proofreads %1.").arg(where) + zdr + terms
                        return qsTr("Each recording is proofread %1 before it is inserted. The second recording hotkey skips proofreading.").arg(where) + zdr + terms
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("API keys for Ollama Cloud and other providers are stored in your system keychain under Cloud providers.")
                    }
                    Button {
                        text: qsTr("Configure API keys")
                        onClicked: {
                            cloudDialog.ownerWindow = settingsDialog
                            cloudDialog.open()
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Prompt sent to the model. Editing this creates a custom prompt that replaces the bundled prompts for all levels:")
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 150
                    radius: 6
                    color: pal.surface
                    border.color: pal.border

                    Flickable {
                        id: customPromptFlick
                        anchors.fill: parent
                        anchors.margins: 10
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        flickableDirection: Flickable.VerticalFlick
                        contentWidth: width
                        contentHeight: Math.max(height, customPromptArea.contentHeight)
                        ScrollBar.vertical: ViskaScrollBar {
                            policy: customPromptFlick.contentHeight > customPromptFlick.height + 1
                                    ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                        }
                        TextArea {
                            id: customPromptArea
                            width: Math.max(0, customPromptFlick.width - 20)
                            height: Math.max(customPromptFlick.height, contentHeight)
                            wrapMode: TextArea.Wrap
                            font.pixelSize: 12
                            cursorVisible: activeFocus
                            selectByMouse: true
                            persistentSelection: true
                            background: null
                            onEditingFinished: {
                                if (settingsService)
                                    settingsService.proofreadCustomPrompt =
                                            text === settingsDialog.bundledProofreadPrompt()
                                            ? "" : text
                            }
                            WheelHandler {
                                target: null
                                onWheel: event => {
                                    settingsDialog.scrollPromptThenSettings(
                                                event.pixelDelta, event.angleDelta)
                                    event.accepted = true
                                }
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Label {
                        Layout.fillWidth: true
                        font.pixelSize: 11
                        color: settingsService && settingsService.proofreadCustomPrompt.length > 0
                               ? pal.accent : pal.textMuted
                        text: settingsService && settingsService.proofreadCustomPrompt.length > 0
                              ? qsTr("Custom prompt active")
                              : qsTr("Using the bundled prompt for the chosen level")
                    }
                    Button {
                        visible: settingsService && settingsService.proofreadCustomPrompt.length > 0
                        text: qsTr("Reset to bundled prompt")
                        onClicked: {
                            if (settingsService) settingsService.proofreadCustomPrompt = ""
                            settingsDialog.syncProofreadPromptEditor()
                        }
                    }
                }

                Label {
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Setup & statistics")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 8

                    Button {
                        Layout.fillWidth: true
                        text: qsTr("Test microphone")
                        onClicked: {
                            if (typeof micTester !== "undefined" && micTester) micTester.refresh()
                            micDialog.ownerWindow = settingsDialog
                            micDialog.open()
                        }
                    }
                    Button {
                        Layout.fillWidth: true
                        text: qsTr("System-wide dictation")
                        onClicked: {
                            systemDialog.ownerWindow = settingsDialog
                            systemDialog.open()
                        }
                    }
                    Button {
                        Layout.fillWidth: true
                        text: qsTr("Cloud providers")
                        onClicked: {
                            cloudDialog.ownerWindow = settingsDialog
                            cloudDialog.open()
                        }
                    }
                    Button {
                        Layout.fillWidth: true
                        objectName: "hostModeButton"
                        text: qsTr("Host mode – share GPU")
                        onClicked: {
                            hostDialog.ownerWindow = settingsDialog
                            hostDialog.open()
                        }
                    }
                    Button {
                        Layout.fillWidth: true
                        // Buttons treat "&" as a mnemonic marker; double it to show it.
                        text: qsTr("Usage & costs").replace("&", "&&")
                        onClicked: {
                            if (typeof usageController !== "undefined" && usageController)
                                usageController.refresh()
                            usageDialog.ownerWindow = settingsDialog
                            usageDialog.open()
                        }
                    }
                    Button {
                        Layout.fillWidth: true
                        objectName: "settingsModelsButton"
                        text: qsTr("Models")
                        onClicked: {
                            if (typeof modelsController !== "undefined" && modelsController)
                                modelsController.refresh()
                            modelsDialog.open()
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WrapAnywhere
                    font.pixelSize: 11
                    color: pal.textMuted
                    text: typeof appLogPath !== "undefined"
                          ? qsTr("Log file: %1").arg(appLogPath) : ""
                }
            }
        }

        Connections {
            target: autoProofreadLevelBox
            function onCurrentValueChanged() { settingsDialog.syncProofreadPromptEditor() }
        }

        Connections {
            target: settingsService
            function onProofreadCustomPromptChanged() {
                settingsDialog.syncProofreadPromptEditor()
            }
        }
    }

    ViskaFileDialog {
        id: fileDialog
        objectName: "recordingFileDialog"
        onFileSelected: function(selectedUrl) {
            if (mode === "save") {
                var fmt = root.recordingFormatFromUrl(selectedUrl)
                if (root.dictation && root.dictation.saveLastRecording(selectedUrl, fmt))
                    root.lastError = ""
            } else if (mode === "folder") {
                if (settingsService)
                    settingsService.recordingSaveDir = selectedUrl
            }
        }
    }

    ViskaAuxiliaryWindow {
        id: modelsDialog
        objectName: "modelsDialog"
        defaultWindowWidth: 900
        defaultWindowHeight: 700
        persistedWidth: settingsService ? settingsService.modelsWindowWidth : 900
        persistedHeight: settingsService ? settingsService.modelsWindowHeight : 700
        title: qsTr("Speech models")
        property string dependencyTitle: ""
        property string dependencyText: ""
        property bool showAllModels: false
        property bool activeModelsExpanded: false
        property bool accelerationExpanded: false
        property real modelScrollY: 0
        property bool restoringModelScroll: false
        property bool nvidiaCommandCopied: false
        property bool nvidiaCheckConfirmed: false
        property string selectedConfigLanguage: "sv"
        property string modelSearch: ""
        property string modelLanguageFilter: "all"
        property string modelRuntimeFilter: "all"
        property bool installedOnly: false

        readonly property bool accelerationNeedsAction: modelsDialog.mc
            && modelsDialog.mc.acceleratorState !== "active"
            && (modelsDialog.mc.nvidiaAction.length > 0 || modelsDialog.mc.nvidiaDetail.length > 0)

        onPersistedGeometryChanged: function(windowWidth, windowHeight) {
            if (!settingsService)
                return
            settingsService.modelsWindowWidth = windowWidth
            settingsService.modelsWindowHeight = windowHeight
        }

        ListModel { id: visibleModelRows }

        readonly property var mc:
            (typeof modelsController !== "undefined" && modelsController)
            ? modelsController : null

        function groupTitle(group) {
            if (group === "sv") return qsTr("Swedish specialists")
            if (group === "en") return qsTr("English specialists")
            return qsTr("Multilingual models")
        }

        function installedFor(code) {
            var result = [{ label: qsTr("Automatic"), value: "" }]
            var rows = mc ? mc.rows : []
            for (var i = 0; i < rows.length; i++) {
                var languages = rows[i].languages || []
                if (rows[i].installed
                        && (languages.indexOf("multi") >= 0
                            || languages.indexOf(code) >= 0))
                    result.push({
                        label: rows[i].displayName + (rows[i].ct2 ? " · CT2" : ""),
                        value: rows[i].id
                    })
            }
            return result
        }

        function downloadPhase(state) {
            if (!state)
                return ""
            return String(state).split(":")[0]
        }

        function downloadStatus(state, progressKnown, progressPercent,
                                progressReceivedMb, progressTotalMb) {
            var phase = downloadPhase(state)
            if (phase === "queued")
                return qsTr("Queued…")
            if (phase === "preparing")
                return qsTr("Preparing download…")
            if (phase === "downloading")
                return progressStatus(progressKnown, progressPercent,
                                      progressReceivedMb, progressTotalMb)
            if (phase === "verifying")
                return qsTr("Verifying download…")
            return state || ""
        }

        function progressStatus(progressKnown, progressPercent,
                                progressReceivedMb, progressTotalMb) {
            if (!progressKnown)
                return qsTr("Downloading…")
            if (progressPercent >= 0.1) {
                var pct = progressPercent < 10
                          ? progressPercent.toFixed(1)
                          : Math.round(progressPercent)
                return qsTr("Downloading %1% — %2 / %3 MB")
                    .arg(pct)
                    .arg(progressReceivedMb)
                    .arg(progressTotalMb)
            }
            return qsTr("Downloading — %1 / %2 MB")
                .arg(progressReceivedMb)
                .arg(progressTotalMb)
        }

        // Relevance lives in ModelsController.is_featured: the user's
        // languages, installed models and NVIDIA readiness decide it.
        function isFeatured(row) {
            return row.featured
        }

        function visibleRows() {
            var rows = mc ? mc.rows : []
            var result = []
            for (var i = 0; i < rows.length; i++) {
                var row = rows[i]
                var languages = row.languages || []
                if (!showAllModels && !isFeatured(row) && !installedOnly
                        && modelSearch.trim() === "" && modelLanguageFilter === "all"
                        && modelRuntimeFilter === "all") continue
                if (installedOnly && !row.installed) continue
                if (modelLanguageFilter !== "all"
                        && languages.indexOf("multi") < 0
                        && languages.indexOf(modelLanguageFilter) < 0) continue
                if (modelRuntimeFilter === "ct2" && !row.ct2) continue
                if (modelRuntimeFilter === "ggml" && row.ct2) continue
                if (modelSearch.trim() !== "" && (row.name + " " + row.displayName + " " + row.blurb)
                        .toLocaleLowerCase().indexOf(modelSearch.trim().toLocaleLowerCase()) < 0)
                    continue
                if (row)
                    result.push(rows[i])
            }
            return result
        }

        function listRow(row) {
            return {
                modelId: row.id, name: row.displayName, group: row.group, blurb: row.blurb,
                speedLabel: row.speedLabel, sizeLabel: row.sizeLabel,
                recommendedLabel: row.recommendedLabel,
                languages: row.languages,
                sizeMb: row.sizeMb, recommended: row.recommended, gpu: row.gpu,
                gpuActive: row.gpuActive, gpuDetected: row.gpuDetected,
                acceleratorLabel: row.acceleratorLabel,
                ct2: row.ct2,
                downloadable: row.downloadable, external: row.external,
                installed: row.installed, downloading: row.downloading,
                progress: row.progress, progressKnown: row.progressKnown,
                progressPercent: row.progressPercent,
                progressReceivedMb: row.progressReceivedMb,
                progressTotalMb: row.progressTotalMb, modelState: row.state,
                failed: row.failed, dependencyHint: row.dependencyHint
            }
        }

        function syncVisibleModelRows(keepScroll) {
            var y = keepScroll ? modelScrollY : 0
            var rows = visibleRows()
            var rebuild = visibleModelRows.count !== rows.length
            if (!rebuild) {
                for (var i = 0; i < rows.length; i++) {
                    if (visibleModelRows.get(i).modelId !== rows[i].id) {
                        rebuild = true
                        break
                    }
                }
            }
            if (!rebuild) {
                for (var j = 0; j < rows.length; j++)
                    visibleModelRows.set(j, listRow(rows[j]))
                return
            }
            restoringModelScroll = keepScroll
            visibleModelRows.clear()
            for (var k = 0; k < rows.length; k++)
                visibleModelRows.append(listRow(rows[k]))
            if (keepScroll) {
                Qt.callLater(function() {
                    var maxY = Math.max(0, modelList.contentHeight - modelList.height)
                    modelList.contentY = Math.max(0, Math.min(y, maxY))
                    modelScrollY = modelList.contentY
                    restoringModelScroll = false
                })
            } else {
                modelScrollY = 0
                restoringModelScroll = false
            }
        }

        function updateProgressRow(modelId) {
            var rows = mc ? mc.rows : []
            var updated = null
            for (var i = 0; i < rows.length; i++) {
                if (rows[i].id === modelId) {
                    updated = rows[i]
                    break
                }
            }
            if (!updated)
                return
            for (var j = 0; j < visibleModelRows.count; j++) {
                if (visibleModelRows.get(j).modelId === modelId) {
                    visibleModelRows.set(j, listRow(updated))
                    return
                }
            }
        }

        function hiddenModelCount() {
            var rows = mc ? mc.rows : []
            var hidden = 0
            for (var i = 0; i < rows.length; i++) {
                if (!isFeatured(rows[i]))
                    hidden += 1
            }
            return hidden
        }

        onOpened: {
            if (mc) mc.refreshAcceleration()
            accelerationExpanded = accelerationNeedsAction
            syncVisibleModelRows(false)
        }
        onShowAllModelsChanged: syncVisibleModelRows(false)
        onModelSearchChanged: syncVisibleModelRows(false)
        onModelLanguageFilterChanged: syncVisibleModelRows(false)
        onModelRuntimeFilterChanged: syncVisibleModelRows(false)
        onInstalledOnlyChanged: syncVisibleModelRows(false)

        Timer {
            id: nvidiaCopyReset
            interval: 1800
            onTriggered: modelsDialog.nvidiaCommandCopied = false
        }

        Timer {
            id: nvidiaCheckReset
            interval: 1800
            onTriggered: modelsDialog.nvidiaCheckConfirmed = false
        }

        Connections {
            target: modelsDialog.mc
            function onRowsChanged() { modelsDialog.syncVisibleModelRows(true) }
            function onProgressChanged(modelId) { modelsDialog.updateProgressRow(modelId) }
            function onAccelerationChanged() {
                modelsDialog.accelerationExpanded = modelsDialog.accelerationNeedsAction
                modelsDialog.syncVisibleModelRows(true)
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 24
            spacing: 8

            Rectangle {
                Layout.fillWidth: true
                visible: !root.isMacOS
                implicitHeight: nvidiaSetupColumn.implicitHeight + 20
                radius: 8
                color: pal.surface
                border.color: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                              ? pal.success : pal.border
                border.width: 1

                ColumnLayout {
                    id: nvidiaSetupColumn
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Rectangle {
                            width: 10; height: 10; radius: 5
                            color: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                                   ? pal.success : pal.warning
                        }
                        Label {
                            Layout.fillWidth: true
                            font.bold: true
                            color: pal.text
                            text: modelsDialog.mc && modelsDialog.mc.acceleratorProfile === "vulkan"
                                  ? qsTr("Vulkan acceleration") : qsTr("NVIDIA acceleration")
                        }
                        ToolButton {
                            id: accelerationToggle
                            text: modelsDialog.accelerationExpanded ? "▾" : "▸"
                            Accessible.name: qsTr("Acceleration details")
                            Accessible.description: modelsDialog.accelerationExpanded
                                                    ? qsTr("Hide acceleration details")
                                                    : qsTr("Show acceleration details")
                            onClicked: modelsDialog.accelerationExpanded
                                       = !modelsDialog.accelerationExpanded
                        }
                    }

                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                               ? pal.success : pal.textMuted
                        text: modelsDialog.mc ? modelsDialog.mc.gpuSummary : ""
                    }

                    ColumnLayout {
                        id: accelerationDetails
                        Layout.fillWidth: true
                        visible: modelsDialog.accelerationExpanded
                        spacing: 8

                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.textMuted
                            visible: modelsDialog.mc
                                     && modelsDialog.mc.acceleratorProfile === "nvidia-cuda"
                            text: modelsDialog.mc ? modelsDialog.mc.nvidiaAction : ""
                        }

                        Label {
                            Layout.fillWidth: true
                            visible: modelsDialog.mc
                                     && modelsDialog.mc.acceleratorProfile === "nvidia-cuda"
                                     && modelsDialog.mc.nvidiaSetupAvailable
                                     && !modelsDialog.mc.nvidiaReady
                            text: modelsDialog.mc ? modelsDialog.mc.nvidiaSetupCommand : ""
                            font.family: "monospace"
                            font.pixelSize: 12
                            color: pal.text
                        }

                        Label {
                            Layout.fillWidth: true
                            visible: modelsDialog.mc
                                     && modelsDialog.mc.acceleratorProfile === "nvidia-cuda"
                                     && text.length > 0
                            wrapMode: Text.WordWrap
                            font.pixelSize: 11
                            color: pal.danger
                            text: modelsDialog.mc ? modelsDialog.mc.nvidiaDetail : ""
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Button {
                                visible: modelsDialog.mc
                                         && modelsDialog.mc.acceleratorProfile === "nvidia-cuda"
                                         && modelsDialog.mc.nvidiaSetupAvailable
                                         && !modelsDialog.mc.nvidiaReady
                                text: modelsDialog.nvidiaCommandCopied
                                      ? qsTr("Copied") : qsTr("Copy setup command")
                                onClicked: {
                                    if (modelsDialog.mc
                                            && modelsDialog.mc.copyNvidiaSetupCommand()) {
                                        modelsDialog.nvidiaCommandCopied = true
                                        nvidiaCopyReset.restart()
                                    }
                                }
                            }
                            Item { Layout.fillWidth: true }
                            Button {
                                text: modelsDialog.nvidiaCheckConfirmed
                                      ? qsTr("Acceleration checked") : qsTr("Re-check acceleration")
                                onClicked: if (modelsDialog.mc) {
                                    modelsDialog.mc.refreshAcceleration()
                                    modelsDialog.nvidiaCheckConfirmed = true
                                    nvidiaCheckReset.restart()
                                }
                            }
                        }
                    }
                }
            }

            Label {
                Layout.fillWidth: true
                visible: root.isMacOS
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                       ? pal.success : pal.textMuted
                text: modelsDialog.mc ? modelsDialog.mc.gpuSummary : ""
            }

            // Active models: always-visible summary of which model dictates
            // each rotation language; the per-language controls fold out.
            Rectangle {
                Layout.fillWidth: true
                objectName: "activeModelsCard"
                implicitHeight: activeModelsColumn.implicitHeight + 24
                radius: 8
                color: pal.surface
                border.color: pal.border
                border.width: 1

                ColumnLayout {
                    id: activeModelsColumn
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Label {
                            Layout.fillWidth: true
                            text: qsTr("Active models")
                            font.bold: true
                            font.pixelSize: 15
                            color: pal.accent
                        }
                        Button {
                            text: modelsDialog.activeModelsExpanded ? qsTr("Done") : qsTr("Change")
                            Accessible.description: qsTr("Choose languages and models")
                            onClicked: modelsDialog.activeModelsExpanded
                                       = !modelsDialog.activeModelsExpanded
                        }
                    }

                    Repeater {
                        model: (typeof languageController !== "undefined" && languageController)
                               ? languageController.assignments : []
                        delegate: RowLayout {
                            Layout.fillWidth: true
                            spacing: 12
                            Label {
                                Layout.preferredWidth: 110
                                text: modelData.name
                                font.bold: true
                                color: pal.text
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                text: modelData.model.length > 0 ? modelData.model
                                                                 : qsTr("No installed model")
                                color: modelData.model.length > 0 ? pal.text : pal.danger
                                elide: Text.ElideRight
                            }
                            Label {
                                visible: modelData.automatic && modelData.model.length > 0
                                text: qsTr("chosen automatically")
                                font.pixelSize: 12
                                color: pal.textMuted
                            }
                            Label {
                                visible: modelData.host === true
                                text: qsTr("on the host")
                                font.pixelSize: 12
                                color: pal.textMuted
                            }
                        }
                    }

                    Label {
                        Layout.fillWidth: true
                        visible: !(typeof languageController !== "undefined" && languageController
                                   && languageController.assignments.length > 0)
                        wrapMode: Text.WordWrap
                        color: pal.textMuted
                        text: (typeof languageController !== "undefined" && languageController
                               && languageController.usesHost)
                              ? qsTr("The host serves none of your rotation languages yet.")
                              : qsTr("No dictation language has an installed model yet. Download one from the list below.")
                    }

                    Repeater {
                        objectName: "hostLanguagesRepeater"
                        model: (typeof languageController !== "undefined" && languageController)
                               ? languageController.hostLanguages.filter(function(l) {
                                     return !l.favorite
                                 }) : []
                        delegate: RowLayout {
                            Layout.fillWidth: true
                            spacing: 12
                            Label {
                                Layout.preferredWidth: 110
                                text: modelData.name
                                color: pal.textMuted
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                text: qsTr("The host serves this language")
                                color: pal.textMuted
                                elide: Text.ElideRight
                            }
                            Button {
                                text: qsTr("Add to rotation")
                                onClicked: if (settingsService)
                                    settingsService.setLanguageFavorite(modelData.code, true)
                            }
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: modelsDialog.activeModelsExpanded
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            ComboBox {
                                id: configLanguageBox
                                Layout.preferredWidth: 190
                                model: (typeof languageController !== "undefined" && languageController)
                                       ? languageController.options : []
                                textRole: "name"
                                valueRole: "code"
                                function sync() {
                                    currentIndex = Math.max(0, indexOfValue(
                                        modelsDialog.selectedConfigLanguage))
                                }
                                Component.onCompleted: sync()
                                // The options refresh when favourites or host languages change;
                                // keep showing the language being edited.
                                onModelChanged: Qt.callLater(sync)
                                onActivated: modelsDialog.selectedConfigLanguage = currentValue
                                Connections {
                                    target: modelsDialog
                                    function onSelectedConfigLanguageChanged() {
                                        configLanguageBox.sync()
                                    }
                                }
                            }
                            CheckBox {
                                id: rotationCheck
                                text: qsTr("In language rotation")
                                readonly property bool favorite: settingsService
                                         ? settingsService.languageFavorites.indexOf(
                                               modelsDialog.selectedConfigLanguage) >= 0 : false
                                checked: favorite
                                enabled: !favorite || (settingsService
                                         && settingsService.languageFavorites.length > 1)
                                onClicked: {
                                    if (settingsService)
                                        settingsService.setLanguageFavorite(
                                            modelsDialog.selectedConfigLanguage, !favorite)
                                    // A click replaces the binding; restore it so the box
                                    // follows the language picked in the list.
                                    checked = Qt.binding(function() { return rotationCheck.favorite })
                                }
                            }
                            Button {
                                text: "↑"
                                Accessible.name: qsTr("Move language earlier")
                                onClicked: if (settingsService) {
                                    var favorites = settingsService.languageFavorites
                                    var index = favorites.indexOf(modelsDialog.selectedConfigLanguage)
                                    settingsService.moveLanguageFavorite(modelsDialog.selectedConfigLanguage,
                                                                         index - 1)
                                }
                            }
                            Button {
                                text: "↓"
                                Accessible.name: qsTr("Move language later")
                                onClicked: if (settingsService) {
                                    var favorites = settingsService.languageFavorites
                                    var index = favorites.indexOf(modelsDialog.selectedConfigLanguage)
                                    settingsService.moveLanguageFavorite(modelsDialog.selectedConfigLanguage,
                                                                         index + 1)
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: typeof languageController !== "undefined" && languageController
                                     && languageController.usesHost
                            wrapMode: Text.WordWrap
                            color: pal.textMuted
                            text: qsTr("With a Remote GPU, the host chooses the model for each language. Change it on the host, for example with “viska-server models use”.")
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            visible: !(typeof languageController !== "undefined" && languageController
                                       && languageController.usesHost)
                            Label { text: qsTr("Preferred model") }
                            ComboBox {
                                id: preferredLanguageModel
                                Layout.fillWidth: true
                                textRole: "label"
                                valueRole: "value"
                                model: modelsDialog.installedFor(modelsDialog.selectedConfigLanguage)
                                function sync() {
                                    currentIndex = Math.max(0, indexOfValue(
                                        settingsService ? settingsService.languageModelFor(
                                            modelsDialog.selectedConfigLanguage) : ""))
                                }
                                Component.onCompleted: sync()
                                onModelChanged: sync()
                                Connections {
                                    target: settingsService
                                    function onLanguageModelsChanged() { preferredLanguageModel.sync() }
                                }
                                onActivated: if (settingsService)
                                    settingsService.setLanguageModel(
                                        modelsDialog.selectedConfigLanguage, currentValue)
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.danger
                            visible: {
                                if (typeof languageController !== "undefined" && languageController
                                        && languageController.usesHost) return false
                                var selected = settingsService
                                    ? settingsService.languageModelFor(modelsDialog.selectedConfigLanguage) : ""
                                if (!selected) return false
                                var compatible = modelsDialog.installedFor(modelsDialog.selectedConfigLanguage)
                                for (var i = 0; i < compatible.length; i++)
                                    if (compatible[i].value === selected) return false
                                return true
                            }
                            text: qsTr("The selected model is missing or does not support this language. Viska will use a compatible installed model if available.")
                        }
                        Label {
                            Layout.fillWidth: true
                            visible: !(typeof languageController !== "undefined" && languageController
                                       && languageController.usesHost)
                            wrapMode: Text.WordWrap
                            color: pal.textMuted
                            text: qsTr("Automatic uses any installed compatible model. One multilingual model can serve several languages without separate assignments.")
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                TextField {
                    Layout.fillWidth: true
                    placeholderText: qsTr("Search models")
                    text: modelsDialog.modelSearch
                    onTextEdited: modelsDialog.modelSearch = text
                }
                ComboBox {
                    Layout.preferredWidth: 145
                    textRole: "label"
                    valueRole: "value"
                    model: [{label: qsTr("All languages"), value: "all"}].concat(
                        (typeof languageController !== "undefined" && languageController)
                        ? languageController.options.map(function(o) {
                            return {label: o.name, value: o.code}
                        }) : [])
                    currentIndex: Math.max(0, indexOfValue(modelsDialog.modelLanguageFilter))
                    onActivated: modelsDialog.modelLanguageFilter = currentValue
                }
                ComboBox {
                    // Engine formats are an advanced detail: GGML runs everywhere,
                    // CT2 (faster-whisper) is mainly for NVIDIA GPUs.
                    Layout.preferredWidth: 150
                    textRole: "label"
                    valueRole: "value"
                    model: [
                        { label: qsTr("All engines"), value: "all" },
                        { label: qsTr("GGML (all systems)"), value: "ggml" },
                        { label: qsTr("CT2 (NVIDIA)"), value: "ct2" }
                    ]
                    currentIndex: Math.max(0, indexOfValue(modelsDialog.modelRuntimeFilter))
                    onActivated: modelsDialog.modelRuntimeFilter = currentValue
                }
                CheckBox {
                    text: qsTr("Installed")
                    checked: modelsDialog.installedOnly
                    onToggled: modelsDialog.installedOnly = checked
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: modelsDialog.showAllModels
                          ? qsTr("Showing the full catalog. Scroll the list to browse all downloadable models.")
                          : qsTr("Showing recommended and installed models. Expand to browse the full catalog.")
                }
                Button {
                    visible: modelsDialog.hiddenModelCount() > 0
                    text: modelsDialog.showAllModels
                          ? qsTr("Show recommended")
                          : qsTr("Show all models")
                    onClicked: modelsDialog.showAllModels = !modelsDialog.showAllModels
                }
            }

            ListView {
                id: modelList
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 220
                clip: true
                spacing: 8
                boundsBehavior: Flickable.DragAndOvershootBounds
                flickDeceleration: 6500
                model: visibleModelRows
                onContentYChanged: if (!modelsDialog.restoringModelScroll)
                    modelsDialog.modelScrollY = contentY
                ScrollBar.vertical: ViskaScrollBar {}

                section.property: "group"
                section.delegate: Label {
                    width: Math.max(0, ListView.view.width - 14)
                    topPadding: 10
                    bottomPadding: 2
                    font.bold: true
                    font.pixelSize: 15
                    color: pal.accent
                    text: modelsDialog.groupTitle(section)
                }

                // One card per model: name + badges, blurb, then one clear
                // action/progress line (field feedback: hard to scan).
                delegate: Rectangle {
                    width: Math.max(0, ListView.view.width - 14)
                    implicitHeight: Math.max(cardColumn.implicitHeight + 16, 106)
                    radius: 8
                    color: pal.surface
                    border.color: installed ? pal.success : pal.border
                    border.width: 1

                    ColumnLayout {
                        id: cardColumn
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Label {
                                Layout.fillWidth: true
                                font.bold: true
                                color: pal.text
                                elide: Text.ElideRight
                                text: name
                            }
                            Rectangle {
                                visible: recommendedLabel.length > 0
                                radius: height / 2
                                color: pal.accent
                                implicitWidth: recBadge.implicitWidth + 10
                                implicitHeight: recBadge.implicitHeight + 2
                                Label {
                                    id: recBadge
                                    anchors.centerIn: parent
                                    font.pixelSize: 10
                                    color: pal.onAccent
                                    text: recommendedLabel
                                }
                            }
                            Rectangle {
                                visible: gpuActive
                                radius: height / 2
                                color: pal.success
                                implicitWidth: gpuBadge.implicitWidth + 10
                                implicitHeight: gpuBadge.implicitHeight + 2
                                Label {
                                    id: gpuBadge
                                    anchors.centerIn: parent
                                    font.pixelSize: 10
                                    color: pal.onSuccess
                                    text: acceleratorLabel
                                }
                            }
                            Label {
                                visible: acceleratorLabel.length > 0 && !gpuActive
                                font.pixelSize: 10
                                color: pal.textMuted
                                text: acceleratorLabel
                            }
                            Label {
                                font.pixelSize: 12
                                color: pal.textMuted
                                text: !downloadable
                                      ? qsTr("external")
                                      : (speedLabel.length > 0
                                         ? speedLabel + " · " + sizeLabel : sizeLabel)
                            }
                        }

                        Label {
                            Layout.fillWidth: true
                            font.pixelSize: 12
                            color: pal.textMuted
                            visible: blurb.length > 0
                            elide: Text.ElideRight
                            text: blurb
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: downloading
                            Layout.preferredHeight: downloading ? 48 : 0
                            spacing: 5

                            RowLayout {
                                Layout.fillWidth: true
                                opacity: downloading ? 1 : 0

                                BusyIndicator {
                                    running: downloading
                                    implicitWidth: 18
                                    implicitHeight: 18
                                }
                                Label {
                                    Layout.fillWidth: true
                                    font.pixelSize: 12
                                    color: pal.textMuted
                                    text: downloading
                                          ? modelsDialog.downloadStatus(
                                                modelState, progressKnown, progressPercent,
                                                progressReceivedMb, progressTotalMb) : ""
                                }
                                Button {
                                    visible: downloading
                                    Layout.alignment: Qt.AlignVCenter
                                    text: qsTr("Cancel")
                                    onClicked: modelsDialog.mc.cancel(modelId)
                                }
                            }

                            ProgressBar {
                                Layout.fillWidth: true
                                opacity: downloading ? 1 : 0
                                from: 0; to: 1
                                indeterminate: downloading
                                               && (!progressKnown
                                                   || modelsDialog.downloadPhase(modelState)
                                                      !== "downloading")
                                value: progressKnown ? progress : 0
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Label {
                                visible: installed && !downloading
                                color: pal.success
                                text: qsTr("✓ Installed")
                            }
                            Item { Layout.fillWidth: true }
                            Button {
                                visible: !installed && !downloading
                                text: dependencyHint && dependencyHint.length > 0
                                      ? qsTr("Setup required")
                                      : (failed ? qsTr("Try again") : qsTr("Download"))
                                onClicked: {
                                    if (dependencyHint && dependencyHint.length > 0) {
                                        modelsDialog.dependencyTitle = name
                                        modelsDialog.dependencyText = dependencyHint
                                        modelDependencyDialog.ownerWindow = modelsDialog
                                        modelDependencyDialog.open()
                                    } else {
                                        modelsDialog.mc.download(modelId)
                                    }
                                }
                            }
                            Button {
                                visible: installed && !downloading
                                text: qsTr("Remove")
                                onClicked: modelsDialog.mc.remove(modelId)
                            }
                        }

                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.danger
                            visible: failed
                            // failures used to be invisible — "nothing happens"
                            text: modelState
                        }

                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.danger
                            visible: dependencyHint && dependencyHint.length > 0
                            maximumLineCount: 2
                            elide: Text.ElideRight
                            text: external
                                  ? qsTr("Optional runtime setup is required before this model can be used.")
                                  : dependencyHint
                        }
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: modelDependencyDialog
        width: Math.min(parent.width - 48, 520)
        height: Math.min(parent.height - 48, 420)
        title: qsTr("Model setup required")
        standardButtons: Dialog.Ok

        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            Label {
                Layout.fillWidth: true
                font.bold: true
                color: pal.text
                text: modelsDialog.dependencyTitle
            }
            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.vertical: ViskaScrollBar {}

                Label {
                    width: parent.width
                    wrapMode: Text.WrapAnywhere
                    font.family: "monospace"
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: modelsDialog.dependencyText
                }
            }
        }
    }

    ViskaDialog {
        id: historyDialog
        width: Math.min(parent.width - 48, 600)
        height: Math.min(parent.height - 48, 460)
        title: qsTr("Dictation history")
        standardButtons: Dialog.Close

        readonly property var hc:
            (typeof historyController !== "undefined" && historyController)
            ? historyController : null

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Switch {
                    text: qsTr("Keep history (stored only on this computer)")
                    checked: settingsService ? settingsService.historyEnabled : false
                    onToggled: if (settingsService) settingsService.historyEnabled = checked
                }
                Item { Layout.fillWidth: true }
                Label { color: pal.textMuted; text: qsTr("Keep for") }
                SpinBox {
                    from: 1; to: 365
                    value: settingsService ? settingsService.historyRetentionDays : 30
                    onValueModified:
                        if (settingsService) settingsService.historyRetentionDays = value
                }
                Label { color: pal.textMuted; text: qsTr("days") }
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 8
                model: historyDialog.hc ? historyDialog.hc.rows : []
                ScrollBar.vertical: ViskaScrollBar {}
                delegate: ColumnLayout {
                    width: ListView.view.width
                    spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        Label {
                            font.pixelSize: 11
                            color: pal.textMuted
                            text: modelData.ts + " · " + modelData.source
                        }
                        Item { Layout.fillWidth: true }
                        Button {
                            text: qsTr("Insert")
                            flat: true
                            onClicked: root.appendToEditor(modelData.text)
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.text
                        text: modelData.text
                    }
                }
            }

            Button {
                Layout.alignment: Qt.AlignRight
                text: qsTr("Delete all history")
                onClicked: if (historyDialog.hc) historyDialog.hc.purge()
            }
        }
    }

    ViskaDialog {
        id: recentSegmentsDialog
        objectName: "recentSegmentsDialog"
        width: Math.min(parent.width - 48, 600)
        height: Math.min(parent.height - 48, 460)
        title: qsTr("Recent segments")
        standardButtons: Dialog.Close

        readonly property var rc:
            (typeof recentSegmentsController !== "undefined" && recentSegmentsController)
            ? recentSegmentsController : null

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Saved only for this session. Recent segments are not stored in History or on disk.")
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Switch {
                    text: qsTr("Keep recent segments")
                    checked: settingsService ? settingsService.recentSegmentsEnabled : true
                    onToggled:
                        if (settingsService) settingsService.recentSegmentsEnabled = checked
                }
                Item { Layout.fillWidth: true }
                Label { color: pal.textMuted; text: qsTr("Keep") }
                SpinBox {
                    from: 1; to: 50
                    enabled: settingsService ? settingsService.recentSegmentsEnabled : true
                    value: settingsService ? settingsService.recentSegmentsLimit : 5
                    onValueModified:
                        if (settingsService) settingsService.recentSegmentsLimit = value
                }
                Label { color: pal.textMuted; text: qsTr("segments") }
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 8
                model: recentSegmentsDialog.rc ? recentSegmentsDialog.rc.rows : []
                objectName: "recentSegmentsList"
                ScrollBar.vertical: ViskaScrollBar {
                    id: recentSegmentsScrollBar
                    objectName: "recentSegmentsScrollBar"
                }
                delegate: ColumnLayout {
                    width: Math.max(0, ListView.view.width - recentSegmentsScrollBar.width - 6)
                    spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            font.pixelSize: 11
                            color: pal.textMuted
                            text: modelData.ts + " · " + modelData.source
                        }
                        Button {
                            text: qsTr("Copy segment")
                            flat: false
                            onClicked:
                                if (recentSegmentsDialog.rc) recentSegmentsDialog.rc.copy(modelData.text)
                        }
                        Button {
                            objectName: "insertRecentSegmentButton"
                            text: qsTr("Insert into Viska")
                            flat: false
                            onClicked: root.appendToEditor(modelData.text)
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.text
                        text: modelData.text
                    }
                }
            }

            Button {
                Layout.alignment: Qt.AlignRight
                text: qsTr("Clear recent segments")
                onClicked: if (recentSegmentsDialog.rc) recentSegmentsDialog.rc.clear()
            }
        }
    }

    ViskaDialog {
        id: usageDialog
        width: Math.min(parent.width - 48, 620)
        height: Math.min(parent.height - 48, 480)
        title: qsTr("Usage & costs")
        standardButtons: Dialog.Close

        readonly property var uc:
            (typeof usageController !== "undefined" && usageController) ? usageController : null

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Switch {
                    text: qsTr("Track usage (local only)")
                    checked: settingsService ? settingsService.usageTrackingEnabled : false
                    onToggled: if (settingsService) settingsService.usageTrackingEnabled = checked
                }
                Item { Layout.fillWidth: true }
                Label { color: pal.textMuted; text: qsTr("Currency") }
                ComboBox {
                    id: currencyBox
                    model: ["USD", "SEK", "EUR"]
                    function sync() {
                        currentIndex = Math.max(0, model.indexOf(
                            settingsService ? settingsService.displayCurrency : "USD"))
                    }
                    Component.onCompleted: sync()
                    onActivated: if (settingsService) settingsService.displayCurrency = currentText
                }
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 4
                model: usageDialog.uc ? usageDialog.uc.rows : []
                ScrollBar.vertical: ViskaScrollBar {}
                delegate: RowLayout {
                    width: ListView.view.width
                    spacing: 8
                    Label {
                        color: pal.textMuted; font.pixelSize: 12
                        text: modelData.day
                    }
                    Label {
                        color: pal.text
                        text: modelData.provider + " / " + modelData.model
                        elide: Text.ElideMiddle
                        Layout.fillWidth: true
                    }
                    Label {
                        color: pal.textMuted; font.pixelSize: 12
                        text: qsTr("%1 min").arg(modelData.minutes)
                    }
                    Label {
                        color: pal.text
                        text: (modelData.exact ? "" : "≈ ") + modelData.cost
                        visible: modelData.cost.length > 0
                    }
                }
            }

            Label {
                Layout.fillWidth: true
                font.bold: true
                color: pal.text
                visible: usageDialog.uc && usageDialog.uc.totalText.length > 0
                text: usageDialog.uc
                      ? qsTr("Total: %1").arg(usageDialog.uc.totalText)
                        + (usageDialog.uc.rateNote.length > 0
                           ? "  (" + qsTr("rate date: %1").arg(usageDialog.uc.rateNote) + ")"
                           : "")
                      : ""
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 11
                color: pal.textMuted
                text: usageDialog.uc
                      ? usageDialog.uc.pricingDisclaimer
                        + " " + qsTr("Pricing snapshot: %1.").arg(usageDialog.uc.pricingSnapshot)
                        + " " + qsTr("Rates by frankfurter.dev (ECB) with open.er-api.com as fallback.")
                      : ""
            }

            Button {
                Layout.alignment: Qt.AlignRight
                text: qsTr("Delete all usage data")
                onClicked: if (usageDialog.uc) usageDialog.uc.purge()
            }
        }
    }

    ViskaDialog {
        id: cloudDialog
        width: Math.min(parent.width - 48, 560)
        height: Math.min(parent.height - 48, 480)
        title: qsTr("Cloud providers")
        standardButtons: Dialog.Close

        readonly property var cp:
            (typeof cloudProviders !== "undefined" && cloudProviders) ? cloudProviders : null
        property var testResults: ({})

        Connections {
            target: cloudDialog.cp
            function onTestResult(provider, ok, message) {
                var results = cloudDialog.testResults
                results[provider] = (ok ? "✓ " : "✗ ") + message
                cloudDialog.testResults = results  // reassign to trigger bindings
            }
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.danger
                visible: cloudDialog.cp && !cloudDialog.cp.keyringOk
                text: qsTr("No system keyring available — API keys cannot be stored securely.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: pal.textMuted
                text: qsTr("Keys are stored in the system keyring, never in config files. Cloud transcription only runs when you select a cloud engine.")
            }

            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 12
                model: cloudDialog.cp ? cloudDialog.cp.providers : []
                ScrollBar.vertical: ViskaScrollBar {}
                delegate: ColumnLayout {
                    width: ListView.view.width
                    spacing: 4

                    RowLayout {
                        spacing: 8
                        Rectangle {
                            width: 10; height: 10; radius: 5
                            color: modelData.hasKey ? pal.success : pal.border
                        }
                        Label {
                            font.bold: true
                            color: pal.text
                            text: modelData.name
                        }
                        Label {
                            font.pixelSize: 12
                            color: pal.textMuted
                            text: modelData.model
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        TextField {
                            id: keyField
                            Layout.fillWidth: true
                            echoMode: TextInput.Password
                            placeholderText: modelData.hasKey
                                ? qsTr("Key stored — enter a new one to replace")
                                : qsTr("API key")
                        }
                        Button {
                            text: qsTr("Save")
                            enabled: keyField.text.length > 0
                            onClicked: {
                                cloudDialog.cp.setKey(modelData.id, keyField.text)
                                keyField.clear()
                            }
                        }
                        Button {
                            text: qsTr("Test")
                            enabled: modelData.hasKey
                            onClicked: cloudDialog.cp.testConnection(modelData.id)
                        }
                        Button {
                            text: qsTr("Remove")
                            enabled: modelData.hasKey
                            onClicked: cloudDialog.cp.deleteKey(modelData.id)
                        }
                    }

                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        visible: cloudDialog.testResults[modelData.id] !== undefined
                        text: cloudDialog.testResults[modelData.id] || ""
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: remoteHostDialog
        objectName: "remoteHostDialog"
        width: Math.min(parent.width - 48, 560)
        title: qsTr("Remote GPU (Viska host)")
        standardButtons: Dialog.Close

        readonly property var rc:
            (typeof remoteHostController !== "undefined" && remoteHostController)
            ? remoteHostController : null
        property string testMessage: ""

        Connections {
            target: remoteHostDialog.rc
            function onTestResult(ok, message) {
                remoteHostDialog.testMessage = (ok ? "✓ " : "✗ ") + message
            }
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: pal.textMuted
                text: qsTr("Send your speech to your own Viska host or Viska Server, over Tailscale or your own HTTPS address. The token is stored in the system keyring, separately for each address.")
            }

            Label {
                color: pal.text
                text: qsTr("Host address")
            }
            TextField {
                id: hostUrlField
                objectName: "hostUrlField"
                Layout.fillWidth: true
                placeholderText: qsTr("https://my-gpu.tailnet.ts.net or a pairing link")
                text: remoteHostDialog.rc ? remoteHostDialog.rc.url : ""
                onEditingFinished: if (remoteHostDialog.rc) remoteHostDialog.rc.applyAddress(text)
                // A pasted pairing link (viska-voice://pair?...) fills in address and token.
                onTextEdited: {
                    if (remoteHostDialog.rc && /^viska(-voice)?:\/\/pair/i.test(text)
                            && remoteHostDialog.rc.applyAddress(text)) {
                        remoteHostDialog.testMessage = qsTr("Paired: the address and the token were saved.")
                        text = Qt.binding(function() { return remoteHostDialog.rc.url })
                    }
                }
            }
            Label {
                objectName: "hostAddressError"
                Layout.fillWidth: true
                visible: text.length > 0
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: pal.warning
                text: remoteHostDialog.rc ? remoteHostDialog.rc.addressError : ""
            }

            Label {
                color: pal.text
                text: qsTr("Token")
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                TextField {
                    id: hostTokenField
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: remoteHostDialog.rc && remoteHostDialog.rc.hasToken
                        ? qsTr("Token stored — enter a new one to replace")
                        : qsTr("Token")
                }
                Button {
                    text: qsTr("Save")
                    enabled: hostTokenField.text.length > 0
                    onClicked: {
                        remoteHostDialog.rc.setToken(hostTokenField.text)
                        hostTokenField.clear()
                    }
                }
                Button {
                    text: qsTr("Remove")
                    enabled: remoteHostDialog.rc && remoteHostDialog.rc.hasToken
                    onClicked: remoteHostDialog.rc.clearToken()
                }
            }

            CheckBox {
                text: qsTr("Use the local model when the host cannot be reached")
                checked: settingsService ? settingsService.remoteHostFallbackLocal : true
                onToggled: if (settingsService) settingsService.remoteHostFallbackLocal = checked
            }

            Label {
                Layout.topMargin: 6
                color: pal.text
                text: qsTr("Proofreading")
            }
            Switch {
                objectName: "hostProofreadSwitch"
                Layout.fillWidth: true
                text: settingsService && settingsService.remoteProofreadWhere === "local"
                    ? qsTr("Proofread automatically (on this computer)")
                    : qsTr("Proofread automatically (on the host)")
                checked: settingsService ? settingsService.proofreadAuto : false
                onToggled: if (settingsService) settingsService.proofreadAuto = checked
            }
            Label {
                objectName: "hostProofreadStatus"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                readonly property string status: remoteHostDialog.rc
                    ? remoteHostDialog.rc.proofreadStatus : ""
                readonly property bool onHost: !settingsService
                    || settingsService.remoteProofreadWhere !== "local"
                visible: text.length > 0
                color: onHost && status.length > 0 && status !== "ok" ? pal.warning : pal.textMuted
                text: {
                    if (!onHost)
                        return qsTr("The host only transcribes; proofreading follows your settings on this computer.")
                    switch (status) {
                    case "": return ""
                    case "ok": return qsTr("The host can proofread.")
                    case "disabled": return qsTr("Proofreading is turned off on the host, so you get the text as transcribed.")
                    case "no_api_key": return qsTr("The host has no API key for proofreading, so you get the text as transcribed.")
                    case "keyring_locked":
                    case "keyring_timeout": return qsTr("The host's keyring is locked, so it cannot proofread right now.")
                    default: return qsTr("The host's proofreading service is not responding, so you get the text as transcribed.")
                    }
                }
            }
            Button {
                flat: true
                text: qsTr("Proofreading settings…")
                onClicked: {
                    remoteHostDialog.close()
                    root.openProofreadingSettings()
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Button {
                    text: qsTr("Test connection")
                    onClicked: {
                        if (remoteHostDialog.rc) {
                            remoteHostDialog.rc.url = hostUrlField.text
                            remoteHostDialog.testMessage = ""
                            remoteHostDialog.rc.testConnection()
                        }
                    }
                }
                Label {
                    objectName: "remoteHostTestResult"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: remoteHostDialog.testMessage
                }
            }
        }
    }

    ViskaDialog {
        id: hostDialog
        objectName: "hostDialog"
        width: Math.min(parent.width - 48, 640)
        height: Math.min(parent.height - 32, 760)
        title: qsTr("Host mode – share GPU")
        standardButtons: Dialog.Close

        readonly property var hc:
            (typeof hostController !== "undefined" && hostController) ? hostController : null
        readonly property var hs:
            (typeof hostSetup !== "undefined" && hostSetup) ? hostSetup : null
        readonly property bool inService: hc ? hc.externalService : false
        property string tokenShown: ""      // the secret is only held while it is shown
        property string qrSource: ""        // ditto: the pairing code contains the token
        property string copyNotice: ""
        property bool tokenRenewed: false   // a running service still uses the old token

        function hideSecrets() {
            tokenShown = ""
            qrSource = ""
        }

        function idleText(seconds, busy) {
            if (busy) return qsTr("in use now")
            if (seconds < 10) return qsTr("used just now")
            if (seconds < 60) return qsTr("used %1 s ago").arg(seconds)
            return qsTr("used %1 min ago").arg(Math.floor(seconds / 60))
        }

        function chosenModelText(lang) {
            var models = settingsService ? settingsService.hostModels : ({})
            return models && models[lang] ? models[lang] : qsTr("automatic (suggested for this GPU)")
        }

        function openModelPicker() {
            hostModelsDialog.ownerWindow = hostDialog.ownerWindow
            hostModelsDialog.open()
        }

        onAboutToShow: {
            if (hs) {
                hs.refreshModels()
                hs.refreshTailscale()
                hs.refreshService()
            }
            if (hc) hc.refresh()
        }
        onClosed: hideSecrets()

        ScrollView {
            id: hostScroll
            objectName: "hostScroll"
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
            rightPadding: 16
            // A custom bar must be placed by hand; unplaced it sat as a stray
            // 14x4 rectangle in the top-left corner of the content.
            ScrollBar.vertical: ViskaScrollBar {
                parent: hostScroll
                x: hostScroll.width - width
                y: hostScroll.topPadding
                height: hostScroll.availableHeight
            }
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                width: hostScroll.availableWidth
                spacing: 10

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Lend this computer's GPU to your other devices: the Viska Voice keyboard on your phone or Viska on another computer send speech here and get text back. The host only listens on this computer (localhost) and is published privately through Tailscale, never on the open internet.")
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.danger
                    visible: hostDialog.hc && !hostDialog.hc.available
                    text: qsTr("Host mode needs the optional network components. Install them with: pip install \"viska[host]\"")
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Switch {
                        id: hostSwitch
                        objectName: "hostEnabledSwitch"
                        text: qsTr("Share this computer's GPU")
                        enabled: hostDialog.hc && hostDialog.hc.available
                        checked: settingsService ? settingsService.hostEnabled : false
                        onToggled: {
                            if (!settingsService) return
                            settingsService.hostEnabled = checked
                            if (checked && hostDialog.hs && hostDialog.hs.needsModelChoice)
                                hostDialog.openModelPicker()  // first run: choose the models
                        }
                    }
                    Rectangle {
                        width: 10; height: 10; radius: 5
                        color: hostDialog.hc && (hostDialog.hc.running || hostDialog.inService)
                               ? pal.success : pal.border
                    }
                    Label {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        color: pal.textMuted
                        text: !hostDialog.hc ? ""
                              : hostDialog.inService ? qsTr("The host is running as a background service")
                              : hostDialog.hc.running ? qsTr("Running")
                              : qsTr("Stopped")
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.danger
                    visible: text.length > 0
                    text: hostDialog.hc ? hostDialog.hc.lastError : ""
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.hc && hostDialog.hc.lastErrorCommand.length > 0
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WrapAnywhere
                        font.family: "monospace"
                        color: pal.text
                        text: hostDialog.hc ? hostDialog.hc.lastErrorCommand : ""
                    }
                    Button {
                        objectName: "hostCopyErrorCommandButton"
                        text: qsTr("Copy")
                        onClicked: hostDialog.hc.copyErrorCommand()
                    }
                }

                // -- status ----------------------------------------------------
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    visible: hostDialog.hc && hostDialog.hc.running

                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WrapAnywhere
                        color: pal.textMuted
                        text: qsTr("Local address: %1").arg(hostDialog.hc ? hostDialog.hc.url : "")
                    }
                    Label {
                        Layout.fillWidth: true
                        color: pal.textMuted
                        text: qsTr("Requests: %1 (%2 failed)")
                              .arg(hostDialog.hc ? hostDialog.hc.requests : 0)
                              .arg(hostDialog.hc ? hostDialog.hc.errors : 0)
                    }
                    Label {
                        Layout.fillWidth: true
                        color: pal.textMuted
                        visible: hostDialog.hc && hostDialog.hc.loadedModelsInfo.length === 0
                        text: qsTr("No model is loaded right now; it loads when the first request arrives.")
                    }
                    Repeater {
                        model: hostDialog.hc ? hostDialog.hc.loadedModelsInfo : []
                        delegate: Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            color: pal.text
                            text: qsTr("Loaded: %1 — %2")
                                  .arg(modelData.name)
                                  .arg(hostDialog.idleText(modelData.idleSeconds, modelData.busy))
                        }
                    }
                }

                // -- models ------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Models") }
                Label {
                    Layout.fillWidth: true
                    color: pal.textMuted
                    wrapMode: Text.WordWrap
                    visible: hostDialog.hs && hostDialog.hs.gpuLabel.length > 0
                    text: qsTr("Detected: %1").arg(hostDialog.hs ? hostDialog.hs.gpuLabel : "")
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            color: pal.text
                            text: qsTr("Swedish: %1").arg(hostDialog.chosenModelText("sv"))
                        }
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            color: pal.text
                            text: qsTr("English: %1").arg(hostDialog.chosenModelText("en"))
                        }
                    }
                    Button {
                        objectName: "hostChangeModelsButton"
                        text: qsTr("Change models…")
                        onClicked: hostDialog.openModelPicker()
                    }
                }

                // -- limits -------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Resources") }
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 10
                    rowSpacing: 6
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.text
                        text: qsTr("Unload idle models after (minutes, 0 = never)")
                    }
                    SpinBox {
                        from: 0; to: 1440
                        editable: true
                        value: settingsService ? settingsService.engineIdleUnloadMinutes : 20
                        onValueModified: if (settingsService)
                                             settingsService.engineIdleUnloadMinutes = value
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.text
                        text: qsTr("Port")
                    }
                    SpinBox {
                        objectName: "hostPortSpin"
                        from: 1; to: 65535
                        editable: true
                        textFromValue: function(value) { return String(value) }
                        valueFromText: function(text) { return parseInt(text) }
                        value: settingsService ? settingsService.hostPort : 8765
                        onValueModified: if (settingsService) settingsService.hostPort = value
                    }
                }

                // -- proofreading ----------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Proofreading") }
                Switch {
                    text: qsTr("Allow proofreading for clients")
                    checked: settingsService ? settingsService.hostAllowProofread : true
                    onToggled: if (settingsService) settingsService.hostAllowProofread = checked
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    enabled: settingsService ? settingsService.hostAllowProofread : true
                    Label { color: pal.text; text: qsTr("Provider") }
                    ComboBox {
                        id: hostProofreadBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("Automatic — Ollama Cloud if a key exists"), value: "auto" },
                            { label: qsTr("Ollama Cloud"), value: "ollama_cloud" },
                            { label: qsTr("Local Ollama"), value: "local" }
                        ]
                        currentIndex: {
                            var v = settingsService ? settingsService.hostProofreadProvider : "auto"
                            var i = indexOfValue(v)
                            return i >= 0 ? i : 0
                        }
                        onActivated: if (settingsService)
                                         settingsService.hostProofreadProvider = currentValue
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: (hostDialog.hs ? hostDialog.hs.proofreadSummary + " " : "")
                          + qsTr("Automatic uses Ollama Cloud when its key is stored under Cloud providers, otherwise your own proofreading settings.")
                }
                Switch {
                    enabled: settingsService ? settingsService.hostAllowProofread : true
                    text: qsTr("Let clients send their own proofreading prompt")
                    checked: settingsService ? settingsService.hostAllowClientPrompt : true
                    onToggled: if (settingsService)
                        settingsService.hostAllowClientPrompt = checked
                    ToolTip.visible: hovered
                    ToolTip.delay: 600
                    ToolTip.text: qsTr("A phone or another computer may replace this host's proofreading instructions for its own dictations. Without one, the host's prompt is used.")
                }
                Switch {
                    text: qsTr("Let clients transcribe while they speak")
                    checked: settingsService ? settingsService.hostProgressive : false
                    onToggled: if (settingsService)
                        settingsService.hostProgressive = checked
                    ToolTip.visible: hovered
                    ToolTip.delay: 600
                    ToolTip.text: qsTr("Clients that ask for it get their speech transcribed in pauses during the recording, so results arrive sooner. The GPU then works while they talk.")
                }

                // -- token ---------------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Access token") }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: hostDialog.hc && hostDialog.hc.tokenFromEnvironment
                          ? qsTr("The token comes from the VISKA_HOST_TOKEN environment variable and cannot be renewed here.")
                          : qsTr("Every device needs this token. It is stored in the system keyring and only shown when you ask.")
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Label {
                        Layout.fillWidth: true
                        elide: Text.ElideMiddle
                        font.family: "monospace"
                        color: pal.text
                        text: hostDialog.tokenShown.length > 0
                              ? hostDialog.tokenShown : "••••••••••••••••"
                    }
                    Button {
                        objectName: "hostShowTokenButton"
                        text: hostDialog.tokenShown.length > 0 ? qsTr("Hide") : qsTr("Show")
                        onClicked: hostDialog.tokenShown = hostDialog.tokenShown.length > 0
                                   ? "" : (hostDialog.hc ? hostDialog.hc.revealToken() : "")
                    }
                    Button {
                        text: qsTr("Copy")
                        onClicked: hostDialog.copyNotice = hostDialog.hc && hostDialog.hc.copyToken()
                                   ? qsTr("Token copied to the clipboard") : qsTr("Could not copy")
                    }
                    Button {
                        objectName: "hostRenewTokenButton"
                        text: qsTr("Renew")
                        enabled: hostDialog.hc && !hostDialog.hc.tokenFromEnvironment
                        onClicked: {
                            hostRenewDialog.ownerWindow = hostDialog.ownerWindow
                            hostRenewDialog.open()
                        }
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    visible: hostDialog.copyNotice.length > 0
                    text: hostDialog.copyNotice
                }

                // -- Tailscale ---------------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Tailscale") }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Publishing makes the host reachable over HTTPS from the devices on your tailnet only. It runs: tailscale serve --bg --https=%1 http://127.0.0.1:%2")
                          .arg(settingsService ? settingsService.hostPublicPort : 8443)
                          .arg(settingsService ? settingsService.hostPort : 8765)
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label { color: pal.text; text: qsTr("Public HTTPS port") }
                    ComboBox {
                        objectName: "hostPublicPortBox"
                        model: [443, 8443, 10000]
                        currentIndex: {
                            var i = model.indexOf(settingsService ? settingsService.hostPublicPort : 8443)
                            return i >= 0 ? i : 1
                        }
                        enabled: hostDialog.hs && !hostDialog.hs.tailscaleBusy
                        onActivated: if (settingsService) {
                            hostDialog.qrSource = ""
                            settingsService.hostPublicPort = model[currentIndex]
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("Tailscale only allows 443, 8443 and 10000.")
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Button {
                        objectName: "hostPublishButton"
                        text: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                              ? qsTr("Stop publishing") : qsTr("Publish via Tailscale")
                        enabled: hostDialog.hs && !hostDialog.hs.tailscaleBusy
                        onClicked: {
                            hostDialog.qrSource = ""
                            if (hostDialog.hs.publicUrl.length > 0) hostDialog.hs.unpublish()
                            else hostDialog.hs.publish()
                        }
                    }
                    BusyIndicator {
                        running: hostDialog.hs && hostDialog.hs.tailscaleBusy
                        visible: running
                        Layout.preferredWidth: 24
                        Layout.preferredHeight: 24
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WrapAnywhere
                        color: pal.text
                        text: qsTr("Public address: %1").arg(hostDialog.hs ? hostDialog.hs.publicUrl : "")
                    }
                    Button {
                        text: qsTr("Copy")
                        onClicked: hostDialog.hs.copyText(hostDialog.hs.publicUrl)
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.danger
                    visible: hostDialog.hs && hostDialog.hs.tailscaleMessage.length > 0
                    text: hostDialog.hs ? hostDialog.hs.tailscaleMessage : ""
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.hs && hostDialog.hs.tailscaleCode === "access_denied"
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WrapAnywhere
                        font.family: "monospace"
                        color: pal.text
                        text: hostDialog.hs ? hostDialog.hs.operatorCommand : ""
                    }
                    Button {
                        objectName: "hostCopyOperatorButton"
                        text: qsTr("Copy")
                        onClicked: hostDialog.hs.copyText(hostDialog.hs.operatorCommand)
                    }
                }
                Button {
                    objectName: "hostOverwriteButton"
                    visible: hostDialog.hs && hostDialog.hs.tailscaleCode === "port_in_use"
                    text: qsTr("Overwrite and publish")
                    onClicked: hostDialog.hs.publishOverwrite()
                }
                Button {
                    visible: hostDialog.hs && hostDialog.hs.tailscaleHelpUrl.length > 0
                    text: qsTr("Open the Tailscale admin page")
                    onClicked: Qt.openUrlExternally(hostDialog.hs.tailscaleHelpUrl)
                }

                // -- pairing ------------------------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Pair a device") }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                          ? qsTr("Scan the code with Viska Voice on your phone, or copy the link and paste it into the host address field of Viska on another computer.")
                          : qsTr("Publish via Tailscale first: the pairing code contains the public address.")
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Button {
                        objectName: "hostShowPairingButton"
                        text: hostDialog.qrSource.length > 0
                              ? qsTr("Hide pairing code") : qsTr("Show pairing code")
                        enabled: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                        onClicked: hostDialog.qrSource = hostDialog.qrSource.length > 0
                                   ? "" : hostDialog.hc.pairingQr(hostDialog.hs.publicUrl)
                    }
                    Button {
                        text: qsTr("Copy pairing link")
                        enabled: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                        onClicked: hostDialog.copyNotice =
                                   hostDialog.hc.copyPairingLink(hostDialog.hs.publicUrl)
                                   ? qsTr("Pairing link copied to the clipboard (it contains the token)")
                                   : qsTr("Could not copy")
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.qrSource.length > 0
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.danger
                        text: qsTr("This code contains the secret token. Anyone who scans it can use your GPU. Show it only to your own devices.")
                    }
                    Rectangle {
                        Layout.alignment: Qt.AlignHCenter
                        implicitWidth: 236
                        implicitHeight: 236
                        color: "#ffffff"
                        radius: 6
                        Image {
                            objectName: "hostPairingQr"
                            anchors.centerIn: parent
                            width: 220
                            height: 220
                            fillMode: Image.PreserveAspectFit
                            smooth: false
                            source: hostDialog.qrSource
                        }
                    }
                }

                // -- background service --------------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Background service") }
                Switch {
                    id: serviceSwitch
                    objectName: "hostServiceSwitch"
                    text: qsTr("Run as a background service")
                    enabled: hostDialog.hs && !hostDialog.hs.serviceBusy
                             && hostDialog.hs.serviceStatus !== "unsupported"
                    checked: hostDialog.hs
                             && (hostDialog.hs.serviceStatus === "running"
                                 || hostDialog.hs.serviceStatus === "stopped")
                    onToggled: hostDialog.hs.setServiceEnabled(checked)
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: !hostDialog.hs ? ""
                          : hostDialog.hs.serviceStatus === "running" ? qsTr("The service is running. It keeps serving when Viska is closed and starts when you log in.")
                          : hostDialog.hs.serviceStatus === "stopped" ? qsTr("The service is installed but not running.")
                          : hostDialog.hs.serviceStatus === "unsupported" ? qsTr("A background service is not supported on this system.")
                          : qsTr("Keeps the host running without the Viska window, and starts it when you log in.")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.danger
                    visible: hostDialog.hs && hostDialog.hs.serviceMessage.length > 0
                    text: hostDialog.hs ? hostDialog.hs.serviceMessage : ""
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.hs && hostDialog.hs.lingerCommand.length > 0
                             && hostDialog.hs.serviceStatus !== "unsupported"
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("To keep the service running when you are logged out, run once in a terminal: %1").arg(hostDialog.hs ? hostDialog.hs.lingerCommand : "")
                    }
                    Button {
                        text: qsTr("Copy")
                        onClicked: hostDialog.hs.copyText(hostDialog.hs.lingerCommand)
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: hostDialog.tokenRenewed && hostDialog.hs
                             && hostDialog.hs.serviceStatus === "running"
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: pal.warning
                        text: qsTr("The service still uses the old token until it is restarted.")
                    }
                    Button {
                        objectName: "hostRestartServiceButton"
                        text: qsTr("Restart the service")
                        enabled: hostDialog.hs && !hostDialog.hs.serviceBusy
                        onClicked: {
                            hostDialog.hs.restartService()
                            hostDialog.tokenRenewed = false
                        }
                    }
                }
                CheckBox {
                    visible: hostDialog.hs && hostDialog.hs.serviceStatus === "running"
                    text: qsTr("Use the background service for dictation in this window too")
                    checked: settingsService ? settingsService.useLocalHostService : true
                    onToggled: if (settingsService) settingsService.useLocalHostService = checked
                }
            }
        }
    }

    ViskaDialog {
        id: hostRenewDialog
        objectName: "hostRenewDialog"
        width: Math.min(parent.width - 48, 460)
        title: qsTr("Renew the access token?")
        standardButtons: Dialog.NoButton

        ColumnLayout {
            anchors.fill: parent
            spacing: 12
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                text: qsTr("A new token is created and the old one stops working. Every paired device, such as your phone or another computer, must be paired again. If the host runs as a background service, restart it afterwards so that it uses the new token.")
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 8
                Button {
                    text: qsTr("Cancel")
                    onClicked: hostRenewDialog.close()
                }
                Button {
                    objectName: "hostRenewConfirmButton"
                    text: qsTr("Renew token")
                    onClicked: {
                        hostDialog.hideSecrets()
                        hostDialog.tokenRenewed = hostDialog.hc && hostDialog.hc.rotateToken()
                        hostDialog.copyNotice = hostDialog.tokenRenewed
                            ? qsTr("A new token was created. Pair your devices again.")
                            : qsTr("The token could not be renewed.")
                        hostRenewDialog.close()
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: hostModelsDialog
        objectName: "hostModelsDialog"
        width: Math.min(parent.width - 48, 620)
        title: qsTr("Choose the host's models")
        standardButtons: Dialog.NoButton

        readonly property var hs:
            (typeof hostSetup !== "undefined" && hostSetup) ? hostSetup : null
        readonly property var languages: [
            { code: "sv", name: qsTr("Swedish") },
            { code: "en", name: qsTr("English") }
        ]

        function rowsFor(code) {
            var rows = hs && hs.modelRows[code] ? hs.modelRows[code] : []
            return rows.map(function(r) {
                return { id: r.id, installed: r.installed,
                         text: r.text + (r.suggested ? "  ★ " + qsTr("suggested") : "") }
            })
        }

        function indexFor(code) {
            var rows = hs && hs.modelRows[code] ? hs.modelRows[code] : []
            var wanted = hs && hs.modelChoices[code] ? hs.modelChoices[code] : ""
            for (var i = 0; i < rows.length; i++)
                if (rows[i].id === wanted) return i
            return -1
        }

        function isInstalled(code) {
            var rows = hs && hs.modelRows[code] ? hs.modelRows[code] : []
            var i = indexFor(code)
            return i >= 0 ? rows[i].installed : true
        }

        onAboutToShow: if (hs) hs.refreshModels()

        ColumnLayout {
            anchors.fill: parent
            spacing: 10

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: pal.textMuted
                text: qsTr("The host serves one model per language. The suggestion fits your GPU; larger models are more accurate but need more video memory. Models that are not installed can be downloaded here.")
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                visible: hostModelsDialog.hs && hostModelsDialog.hs.gpuLabel.length > 0
                text: qsTr("Detected: %1").arg(hostModelsDialog.hs ? hostModelsDialog.hs.gpuLabel : "")
            }

            Repeater {
                model: hostModelsDialog.languages
                delegate: ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    readonly property string code: modelData.code
                    readonly property string chosenId:
                        hostModelsDialog.hs && hostModelsDialog.hs.modelChoices[code]
                        ? hostModelsDialog.hs.modelChoices[code] : ""
                    readonly property real progress:
                        hostModelsDialog.hs && hostModelsDialog.hs.downloadProgress[chosenId] !== undefined
                        ? hostModelsDialog.hs.downloadProgress[chosenId] : -1

                    Label { font.bold: true; color: pal.text; text: modelData.name }
                    ComboBox {
                        objectName: "hostModelBox_" + code
                        Layout.fillWidth: true
                        textRole: "text"
                        valueRole: "id"
                        model: hostModelsDialog.rowsFor(code)
                        currentIndex: hostModelsDialog.indexFor(code)
                        onActivated: hostModelsDialog.hs.chooseModel(code, currentValue)
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: !hostModelsDialog.isInstalled(code)
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.warning
                            text: progress >= 0
                                  ? qsTr("Downloading… %1%").arg(Math.round(progress * 100))
                                  : qsTr("Not installed yet. The host cannot serve this language until it is downloaded.")
                        }
                        Button {
                            objectName: "hostDownloadButton_" + code
                            text: qsTr("Download")
                            enabled: progress < 0
                            onClicked: hostModelsDialog.hs.downloadModel(chosenId)
                        }
                    }
                }
            }

            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 8
                Button {
                    text: qsTr("Close")
                    onClicked: hostModelsDialog.close()
                }
                Button {
                    objectName: "hostModelsSaveButton"
                    text: qsTr("Save")
                    highlighted: true
                    onClicked: {
                        hostModelsDialog.hs.saveModels()
                        hostModelsDialog.close()
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: systemDialog
        objectName: "systemDialog"
        width: Math.min(parent.width - 48, 720)
        title: qsTr("System-wide dictation")
        standardButtons: Dialog.Close

        readonly property var hk:
            (typeof hotkeyManager !== "undefined" && hotkeyManager) ? hotkeyManager : null
        readonly property var inj:
            (typeof injectionLadder !== "undefined" && injectionLadder) ? injectionLadder : null
        readonly property bool autoPasteReady: !!inj && inj.autoPasteReady === true
        readonly property string portalState:
            inj && inj.portalState !== undefined ? inj.portalState : "unavailable"
        readonly property var guide: inj && inj.setupGuide ? inj.setupGuide : ({})
        readonly property string guideState: guide.state || "unsupported"
        readonly property var guideCommands: guide.commands || []
        readonly property bool portalDeclined: {
            if (!inj) return false
            var rows = inj.statusList
            for (var i = 0; i < rows.length; i++)
                if (rows[i].id === "portal-remote-desktop")
                    return rows[i].detail === "the request was declined"
            return false
        }
        property bool ydotoolGuideExpanded: false
        property bool injDetailsExpanded: false
        property bool commandsCopied: false

        ScrollView {
            id: systemScroll
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
            ScrollBar.vertical: ViskaScrollBar {}

            ColumnLayout {
                width: systemScroll.availableWidth
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label {
                        color: pal.text
                        text: qsTr("Output mode")
                    }
                    ComboBox {
                        id: outputModeBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            {
                                label: root.isMacOS
                                       ? qsTr("Clipboard (macOS default)")
                                       : root.isWindows
                                         ? qsTr("Clipboard + optional auto-paste")
                                       : qsTr("Type into the focused window"),
                                value: "type"
                            },
                            { label: qsTr("Clipboard only"), value: "clipboard" },
                            { label: qsTr("Type and copy"), value: "both" },
                            { label: qsTr("In-app only"), value: "in_app" }
                        ]
                        function sync() {
                            currentIndex = indexOfValue(
                                settingsService ? settingsService.outputMode : "type")
                        }
                        Component.onCompleted: sync()
                        onModelChanged: sync()
                        onActivated: if (settingsService) settingsService.outputMode = currentValue
                    }
                }

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: root.isMacOS
                          ? qsTr("macOS copies finished text to the clipboard by default. Enable auto-paste only when dictating into another app; Viska never pastes while its own window is active.")
                          : root.isWindows
                            ? qsTr("Windows copies the transcript, then sends Ctrl+V only if the same external window is still foreground. No Windows accessibility permission is required.")
                            : qsTr("Note: terminals usually paste with Ctrl+Shift+V.")
                }

                Switch {
                    Layout.fillWidth: true
                    visible: root.isMacOS || root.isWindows
                    text: qsTr("Auto-paste after background dictation")
                    checked: settingsService ? settingsService.autoPaste : false
                    onToggled: {
                        if (settingsService) settingsService.autoPaste = checked
                        if (root.isMacOS && checked && systemDialog.inj)
                            systemDialog.inj.requestMacOSAccessibility()
                    }
                }

                Label {
                    Layout.fillWidth: true
                    visible: root.isMacOS
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Automatic paste requires Viska to be enabled separately under macOS Privacy & Security → Accessibility. Input Monitoring only enables the global shortcut.")
                }

                Label {
                    font.bold: true
                    color: pal.text
                    text: qsTr("Global hotkeys")
                }

                Repeater {
                    model: systemDialog.hk ? systemDialog.hk.statusList : []
                    delegate: ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        RowLayout {
                            spacing: 8
                            Rectangle {
                                width: 10; height: 10; radius: 5
                                color: modelData.state === "ready" ? pal.success
                                     : modelData.state === "degraded" ? pal.warning : pal.danger
                            }
                            Label {
                                color: pal.text
                                text: modelData.name
                                      + (modelData.active === "yes" ? " — " + qsTr("active") : "")
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            Layout.leftMargin: 18
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.textMuted
                            text: modelData.detail
                                  + (modelData.fixHint ? "\n" + modelData.fixHint : "")
                            visible: text.length > 0
                        }
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Switch {
                        id: evdevSwitch
                        visible: root.isLinux
                        text: qsTr("Double-tap modifier hotkey (advanced)")
                        checked: settingsService ? settingsService.evdevEnabled : false
                        onToggled: {
                            if (checked && settingsService && !settingsService.evdevEnabled) {
                                checked = false
                                evdevConsent.open()
                            } else if (!checked && settingsService) {
                                settingsService.evdevEnabled = false
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: root.isMacOS
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: qsTr("1. Input Monitoring — global shortcut")
                        }
                        Button {
                            text: qsTr("Request Input Monitoring")
                            onClicked: if (systemDialog.hk)
                                systemDialog.hk.requestMacOSInputMonitoring()
                        }
                        Button {
                            text: qsTr("Open Input Monitoring Settings")
                            onClicked: if (systemDialog.hk)
                                systemDialog.hk.openMacOSInputMonitoringSettings()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: root.isMacOS
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: qsTr("2. Accessibility — automatic paste")
                        }
                        Button {
                            text: qsTr("Request Accessibility")
                            onClicked: if (systemDialog.inj)
                                systemDialog.inj.requestMacOSAccessibility()
                        }
                        Button {
                            text: qsTr("Open Accessibility Settings")
                            onClicked: if (systemDialog.inj)
                                systemDialog.inj.openMacOSAccessibilitySettings()
                        }
                    }
                    Button {
                        Layout.alignment: Qt.AlignRight
                        text: qsTr("Re-check")
                        onClicked: {
                            if (systemDialog.hk) systemDialog.hk.restart()
                            if (systemDialog.inj) systemDialog.inj.probe_all()
                        }
                    }
                }

                Label {
                    font.bold: true
                    color: pal.text
                    text: root.isMacOS ? qsTr("Text output") : qsTr("Text injection")
                }

                // Linux: one plain answer first (does automatic paste work?),
                // then the one action that fixes it, then the technical rungs.
                Rectangle {
                    Layout.fillWidth: true
                    objectName: "autoPasteCard"
                    visible: root.isLinux && systemDialog.inj !== null
                    implicitHeight: autoPasteColumn.implicitHeight + 24
                    radius: 8
                    color: pal.surface
                    border.color: systemDialog.autoPasteReady ? pal.success : pal.warning
                    border.width: 1

                    ColumnLayout {
                        id: autoPasteColumn
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 8

                        RowLayout {
                            spacing: 8
                            Rectangle {
                                width: 10; height: 10; radius: 5
                                color: systemDialog.autoPasteReady ? pal.success : pal.warning
                            }
                            Label {
                                font.bold: true
                                color: pal.text
                                text: systemDialog.autoPasteReady
                                      ? qsTr("Automatic paste works")
                                      : qsTr("Automatic paste is not set up")
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.textMuted
                            text: systemDialog.autoPasteReady
                                  ? qsTr("Dictated text is pasted where your cursor is, via %1.")
                                        .arg(systemDialog.inj ? systemDialog.inj.autoPasteBackend : "")
                                  : qsTr("Dictated text is placed on the clipboard. Paste it yourself with Ctrl+V (Ctrl+Shift+V in terminals).")
                        }

                        // Route 1: the desktop's own Remote Desktop permission.
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            visible: !systemDialog.autoPasteReady
                                     && systemDialog.portalState !== "unavailable"
                            Label {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: pal.text
                                text: qsTr("Your desktop can let Viska press Ctrl+V for you. It asks once for permission to control the keyboard (KDE calls it “remote control”). Viska uses it only to paste your dictation.")
                            }
                            RowLayout {
                                spacing: 8
                                Button {
                                    objectName: "allowAutoPasteButton"
                                    highlighted: true
                                    enabled: systemDialog.portalState !== "pending"
                                    text: systemDialog.portalState === "pending"
                                          ? qsTr("Waiting for your answer…")
                                          : qsTr("Allow automatic paste")
                                    onClicked: if (systemDialog.inj)
                                        systemDialog.inj.requestPortalPaste()
                                }
                                Label {
                                    visible: systemDialog.portalDeclined
                                    color: pal.danger
                                    font.pixelSize: 12
                                    text: qsTr("The request was declined.")
                                }
                            }
                        }

                        // Route 2: ydotool, with commands for this system.
                        Button {
                            visible: !systemDialog.autoPasteReady
                                     && systemDialog.portalState !== "unavailable"
                                     && systemDialog.guideState !== "ready"
                            flat: true
                            text: (systemDialog.ydotoolGuideExpanded ? "▾ " : "▸ ")
                                  + qsTr("Or set up ydotool instead")
                            onClicked: systemDialog.ydotoolGuideExpanded
                                       = !systemDialog.ydotoolGuideExpanded
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            visible: !systemDialog.autoPasteReady
                                     && systemDialog.guideState !== "ready"
                                     && (systemDialog.portalState === "unavailable"
                                         || systemDialog.ydotoolGuideExpanded)
                            Label {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: pal.text
                                text: {
                                    switch (systemDialog.guideState) {
                                    case "install":
                                        return qsTr("Run these commands in a terminal, one at a time. If you were not already in the input group, restart the computer before the last command. Then click Re-check.")
                                    case "enable-service":
                                        return qsTr("ydotool is installed, but its background service is not running.")
                                    case "too-old":
                                        return qsTr("Your distribution's ydotool is too old for Viska: it lacks the ydotoold service.")
                                    default:
                                        return qsTr("Install ydotool 1.0 or later from your distribution, give your user access to /dev/uinput, then run: systemctl --user enable --now ydotool.service")
                                    }
                                }
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                visible: systemDialog.guideCommands.length > 0
                                implicitHeight: ydotoolCommands.implicitHeight + 16
                                radius: 6
                                color: pal.window
                                border.color: pal.border
                                border.width: 1
                                Label {
                                    id: ydotoolCommands
                                    objectName: "ydotoolCommands"
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    text: systemDialog.guideCommands.join("\n")
                                    font.family: "monospace"
                                    font.pixelSize: 12
                                    color: pal.text
                                    wrapMode: Text.WrapAnywhere
                                    textFormat: Text.PlainText
                                }
                            }
                            RowLayout {
                                spacing: 8
                                Button {
                                    visible: systemDialog.guideCommands.length > 0
                                    text: systemDialog.commandsCopied ? qsTr("Copied")
                                                                      : qsTr("Copy commands")
                                    onClicked: if (systemDialog.inj
                                            && systemDialog.inj.copyText(
                                                systemDialog.guideCommands.join("\n"))) {
                                        systemDialog.commandsCopied = true
                                        commandsCopiedReset.restart()
                                    }
                                }
                                Button {
                                    visible: systemDialog.guide.canEnableService === true
                                    text: qsTr("Start the ydotool service")
                                    onClicked: if (systemDialog.inj)
                                        systemDialog.inj.enableYdotoolService()
                                }
                            }
                        }
                    }
                }

                Timer {
                    id: commandsCopiedReset
                    interval: 1800
                    onTriggered: systemDialog.commandsCopied = false
                }

                ToolButton {
                    visible: root.isLinux
                    text: (systemDialog.injDetailsExpanded ? "▾ " : "▸ ")
                          + qsTr("Technical details")
                    onClicked: systemDialog.injDetailsExpanded = !systemDialog.injDetailsExpanded
                }

                Repeater {
                    model: (systemDialog.inj && (!root.isLinux || systemDialog.injDetailsExpanded))
                           ? systemDialog.inj.statusList : []
                    delegate: ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        opacity: modelData.applicable === false ? 0.6 : 1.0
                        RowLayout {
                            spacing: 8
                            Rectangle {
                                width: 10; height: 10; radius: 5
                                color: modelData.applicable === false ? pal.textMuted
                                     : modelData.state === "ready" ? pal.success
                                     : modelData.state === "degraded"
                                       || modelData.state === "setup" ? pal.warning : pal.danger
                            }
                            Label {
                                color: pal.text
                                text: modelData.name
                                      + (modelData.applicable === false
                                         ? " — " + qsTr("not used on this desktop") : "")
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            Layout.leftMargin: 18
                            wrapMode: Text.WordWrap
                            font.pixelSize: 12
                            color: pal.textMuted
                            text: modelData.detail
                                  + (modelData.fixHint && modelData.applicable !== false
                                     ? "\n" + modelData.fixHint : "")
                            visible: text.length > 0
                        }
                    }
                }

                // Live "try it here": click, focus stays here, the text should land below.
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    TextField {
                        id: tryItField
                        Layout.fillWidth: true
                        placeholderText: qsTr("Try it here — injected text should appear in this field")
                    }
                    Button {
                        text: qsTr("Inject test text")
                        onClicked: {
                            tryItField.forceActiveFocus()
                            tryItTimer.start()
                        }
                    }
                }

                Timer {
                    id: tryItTimer
                    interval: 1200  // give focus a moment to settle, like a real target window
                    onTriggered: {
                        if (typeof outputRouter !== "undefined" && outputRouter)
                            outputRouter.deliver("Viska test 123 åäö")
                    }
                }

                Label {
                    id: tryItResult
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    visible: text.length > 0
                    Connections {
                        target: (typeof outputRouter !== "undefined" && outputRouter)
                                ? outputRouter : null
                        function onDelivered(mode, backendId) {
                            if (mode === "type" && backendId.length > 0 && backendId !== "clipboard")
                                tryItResult.text = qsTr("Pasted automatically via %1.").arg(backendId)
                            else if (mode === "type" || mode === "clipboard-fallback")
                                tryItResult.text = qsTr("Placed on the clipboard but not pasted automatically. Press Ctrl+V to paste it.")
                            else if (mode === "clipboard")
                                tryItResult.text = qsTr("Copied to the clipboard (output is set to clipboard only).")
                            else if (mode === "in-app")
                                tryItResult.text = qsTr("Delivered to Viska's own editor.")
                        }
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: evdevConsent
        objectName: "evdevConsent"
        width: Math.min(parent.width - 48, 520)
        title: qsTr("Read keyboard input directly?")

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                text: qsTr("The double-tap hotkey reads raw keyboard events from /dev/input — technically the same capability as a keylogger. Viska only reacts to the chosen modifier key and discards everything else, but enabling this means trusting that claim; the source code is open for inspection.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("It also requires your current login session to be in the 'input' group. After adding the group, log out and back in before testing. You can also run the sg command below as a temporary test without a full logout.")
            }

            TextArea {
                Layout.fillWidth: true
                readOnly: true
                font.family: "monospace"
                font.pixelSize: 12
                text: "sudo usermod -aG input $USER\n# then log out and back in before normal use\n# quick test without a full logout:\nsg input -c viska"
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 8
                Button {
                    text: qsTr("I understand — enable")
                    onClicked: {
                        if (settingsService) settingsService.evdevEnabled = true
                        evdevConsent.close()
                    }
                }
                Button {
                    text: qsTr("Cancel")
                    onClicked: evdevConsent.close()
                }
            }
        }
    }

    ViskaDialog {
        id: windowsHookConsent
        objectName: "windowsHookConsent"
        width: Math.min(parent.width - 48, 520)
        title: qsTr("Let Viska watch the Ctrl keys?")

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                text: qsTr("Double-press gestures need a Windows keyboard hook that sees every key you press, in every app — technically the same capability as a keylogger. Viska only looks at when Ctrl and Shift go up and down, ignores its own paste keystrokes, and never stores or sends any keys. The source code is open for inspection.")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Double-press left Ctrl to record, hold Shift while doing it for the other proofreading choice, and double-press right Ctrl to switch language. The key combinations keep working either way.")
            }

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 8
                Button {
                    text: qsTr("I understand — enable")
                    onClicked: {
                        if (settingsService) settingsService.windowsDoubleTapEnabled = true
                        windowsHookConsent.close()
                    }
                }
                Button {
                    text: qsTr("Cancel")
                    onClicked: windowsHookConsent.close()
                }
            }
        }
    }

    // First-run wizard: languages → model → hotkeys → proofreading → done.
    Rectangle {
        id: onboardingOverlay
        objectName: "onboardingOverlay"
        anchors.fill: parent
        color: pal.window
        z: 10
        visible: settingsService ? !settingsService.onboardingDone : false

        readonly property var ob:
            (typeof onboarding !== "undefined" && onboarding) ? onboarding : null
        readonly property int stepCount: 5
        property int step: 0
        property var dictationLanguages: ["sv", "en"]
        onVisibleChanged: if (visible) step = 0

        function toggleDictationLanguage(code, on) {
            var codes = dictationLanguages.slice()
            var index = codes.indexOf(code)
            if (on && index < 0)
                codes.push(code)
            if (!on && index >= 0 && codes.length > 1)
                codes.splice(index, 1)
            dictationLanguages = codes
        }

        component StepTitle: Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            font.pixelSize: 17
            font.bold: true
            color: pal.text
        }

        component StepText: Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: pal.textMuted
        }

        Flickable {
            anchors.fill: parent
            contentWidth: width
            contentHeight: Math.max(height, onboardingColumn.implicitHeight + 64)
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: onboardingColumn
                width: Math.min(parent.width - 64, 500)
                x: (parent.width - width) / 2
                y: Math.max(32, (parent.height - implicitHeight) / 2)
                spacing: 18

                Label {
                    Layout.alignment: Qt.AlignHCenter
                    font.pixelSize: 26
                    font.bold: true
                    color: pal.text
                    text: qsTr("Welcome to Viska")
                }

                Row {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 6
                    Repeater {
                        model: onboardingOverlay.stepCount
                        Rectangle {
                            width: index === onboardingOverlay.step ? 22 : 8
                            height: 8
                            radius: 4
                            color: index <= onboardingOverlay.step ? pal.accent : pal.border
                            Behavior on width { NumberAnimation { duration: 140 } }
                        }
                    }
                }

                StackLayout {
                    Layout.fillWidth: true
                    currentIndex: onboardingOverlay.step

                    // 1: interface language and dictation languages
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("Languages") }
                        StepText { text: qsTr("Which language should Viska's menus use?") }
                        RowLayout {
                            spacing: 8
                            Repeater {
                                model: [
                                    { label: "Svenska", value: "sv" },
                                    { label: "English", value: "en" },
                                    { label: qsTr("Follow system"), value: "system" }
                                ]
                                Button {
                                    text: modelData.label
                                    highlighted: settingsService
                                                 && settingsService.language === modelData.value
                                    onClicked: if (onboardingOverlay.ob)
                                        onboardingOverlay.ob.chooseLanguage(modelData.value)
                                }
                            }
                        }
                        StepText { text: qsTr("Which languages do you dictate in? The first one is used from the start; the language hotkey switches between them.") }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            Repeater {
                                model: [
                                    { label: qsTr("Swedish"), value: "sv" },
                                    { label: qsTr("English"), value: "en" },
                                    { label: qsTr("German"), value: "de" },
                                    { label: qsTr("French"), value: "fr" },
                                    { label: qsTr("Spanish"), value: "es" },
                                    { label: qsTr("Other (detect automatically)"), value: "auto" }
                                ]
                                CheckBox {
                                    text: modelData.label
                                    checked: onboardingOverlay.dictationLanguages.indexOf(modelData.value) >= 0
                                    onToggled: onboardingOverlay.toggleDictationLanguage(modelData.value, checked)
                                }
                            }
                        }
                        Button {
                            Layout.alignment: Qt.AlignRight
                            highlighted: true
                            text: qsTr("Next")
                            onClicked: {
                                if (onboardingOverlay.ob)
                                    onboardingOverlay.ob.chooseDictationLanguages(
                                        onboardingOverlay.dictationLanguages)
                                onboardingOverlay.step = 1
                            }
                        }
                    }

                    // 2: recommended model + download
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("Speech model") }
                        StepText {
                            text: onboardingOverlay.ob
                                ? qsTr("Recommended for your languages and this computer (%1 GB RAM). It runs locally; nothing leaves the machine.")
                                      .arg(onboardingOverlay.ob.ramGb)
                                : ""
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            font.bold: true
                            color: pal.text
                            text: onboardingOverlay.ob
                                ? qsTr("%1 — %2 MB download")
                                      .arg(onboardingOverlay.ob.recommendedModelName)
                                      .arg(onboardingOverlay.ob.recommendedSizeMb)
                                : ""
                        }
                        ProgressBar {
                            Layout.fillWidth: true
                            from: 0; to: 1
                            value: onboardingOverlay.ob ? onboardingOverlay.ob.progress : 0
                            visible: onboardingOverlay.ob
                                     && onboardingOverlay.ob.downloadState === "downloading"
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.danger
                            visible: onboardingOverlay.ob
                                     && onboardingOverlay.ob.downloadState === "failed"
                            text: onboardingOverlay.ob ? onboardingOverlay.ob.errorDetail : ""
                        }
                        Label {
                            visible: onboardingOverlay.ob && onboardingOverlay.ob.modelInstalled
                            color: pal.success
                            text: qsTr("✓ Installed")
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Button {
                                visible: !onboardingOverlay.ob
                                         || onboardingOverlay.ob.downloadState !== "downloading"
                                enabled: onboardingOverlay.ob && !onboardingOverlay.ob.modelInstalled
                                text: onboardingOverlay.ob
                                      && onboardingOverlay.ob.downloadState === "failed"
                                      ? qsTr("Try again") : qsTr("Download")
                                onClicked: onboardingOverlay.ob.startDownload()
                            }
                            Button {
                                visible: onboardingOverlay.ob
                                         && onboardingOverlay.ob.downloadState === "downloading"
                                text: qsTr("Cancel")
                                onClicked: onboardingOverlay.ob.cancelDownload()
                            }
                            Button {
                                flat: true
                                text: qsTr("Choose another model…")
                                onClicked: modelsDialog.open()
                            }
                            Item { Layout.fillWidth: true }
                            Button {
                                highlighted: onboardingOverlay.ob && onboardingOverlay.ob.modelInstalled
                                text: onboardingOverlay.ob && onboardingOverlay.ob.modelInstalled
                                      ? qsTr("Next") : qsTr("Skip for now")
                                onClicked: onboardingOverlay.step = 2
                            }
                        }
                    }

                    // 3: hotkeys and typing into other apps
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("Dictate in any app") }
                        StepText { text: qsTr("Place the cursor where the text should go and use a hotkey — Viska can stay in the background.") }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: 2
                            columnSpacing: 14
                            rowSpacing: 8
                            Repeater {
                                model: root.hotkeyGuide()
                                delegate: Label {
                                    Layout.row: index
                                    Layout.column: 0
                                    font.bold: true
                                    color: pal.text
                                    text: modelData.keys
                                }
                            }
                            Repeater {
                                model: root.hotkeyGuide()
                                delegate: Label {
                                    Layout.row: index
                                    Layout.column: 1
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: pal.textMuted
                                    text: modelData.action
                                }
                            }
                        }
                        Button {
                            visible: Qt.platform.os === "windows"
                                     && settingsService
                                     && settingsService.windowsDoubleTapEnabled === false
                            text: qsTr("Use double-press Ctrl instead…")
                            onClicked: windowsHookConsent.open()
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.text
                            text: {
                                var hk = (typeof hotkeyManager !== "undefined" && hotkeyManager)
                                         ? hotkeyManager.statusList : []
                                for (var i = 0; i < hk.length; i++)
                                    if (hk[i].active === "yes")
                                        return qsTr("Hotkeys: %1 is active").arg(hk[i].name)
                                return qsTr("Hotkeys: none available — bind a system shortcut to `viska --toggle` instead")
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.text
                            text: {
                                var inj = (typeof injectionLadder !== "undefined" && injectionLadder)
                                          ? injectionLadder.statusList : []
                                for (var i = 0; i < inj.length; i++)
                                    if (inj[i].state !== "unavailable")
                                        return qsTr("Typing into windows: via %1").arg(inj[i].name)
                                return qsTr("Typing into windows: unavailable")
                            }
                        }
                        StepText {
                            font.pixelSize: 12
                            text: qsTr("You can test and fix this later in Settings under “System-wide dictation”.")
                        }
                        Button {
                            Layout.alignment: Qt.AlignRight
                            highlighted: true
                            text: qsTr("Next")
                            onClicked: onboardingOverlay.step = 3
                        }
                    }

                    // 4: optional automatic proofreading
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("Proofreading (optional)") }
                        StepText { text: qsTr("Viska can proofread each recording before it is inserted. You can change this at any time in Settings.") }
                        Switch {
                            id: onboardingProofreadSwitch
                            Layout.fillWidth: true
                            text: qsTr("Proofread automatically after each recording")
                            checked: settingsService ? settingsService.proofreadAuto : false
                            onToggled: if (settingsService) settingsService.proofreadAuto = checked
                        }
                        Repeater {
                            model: root.proofreadLevelOptions()
                            RadioButton {
                                Layout.fillWidth: true
                                text: modelData.label + " — " + root.proofreadLevelDescription(modelData.value)
                                checked: settingsService
                                         && settingsService.proofreadLevel === modelData.value
                                onClicked: if (settingsService) settingsService.proofreadLevel = modelData.value
                                contentItem: Label {
                                    leftPadding: parent.indicator.width + parent.spacing
                                    wrapMode: Text.WordWrap
                                    color: pal.text
                                    text: parent.text
                                }
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Button {
                                text: qsTr("On this computer (Ollama)")
                                highlighted: settingsService && settingsService.proofreadTarget === "local"
                                onClicked: if (settingsService) settingsService.proofreadTarget = "local"
                            }
                            Button {
                                text: qsTr("Ollama Cloud (DeepSeek)")
                                highlighted: settingsService && settingsService.proofreadTarget === "cloud"
                                onClicked: {
                                    if (!settingsService)
                                        return
                                    settingsService.proofreadTarget = "cloud"
                                    settingsService.proofreadCloudProvider = "ollama-cloud"
                                }
                            }
                        }
                        StepText {
                            font.pixelSize: 12
                            text: settingsService && settingsService.proofreadTarget === "cloud"
                                  ? qsTr("Ollama Cloud runs DeepSeek V4.1 Flash and does not log or train on your text. It needs an API key from ollama.com.")
                                  : qsTr("Local proofreading needs Ollama installed with a model such as gemma3. Nothing leaves the computer.")
                        }
                        Button {
                            visible: settingsService && settingsService.proofreadTarget === "cloud"
                            text: qsTr("Add API key…")
                            onClicked: {
                                cloudDialog.ownerWindow = root
                                cloudDialog.open()
                            }
                        }
                        Button {
                            Layout.alignment: Qt.AlignRight
                            highlighted: true
                            text: qsTr("Next")
                            onClicked: onboardingOverlay.step = 4
                        }
                    }

                    // 5: done
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("All set") }
                        StepText { text: qsTr("Press the round button or your hotkey and speak; stop the same way. The text appears here and, when you dictate into another app, at your cursor.") }
                        StepText { text: qsTr("Help in the menu has setup notes, proofreading tips and every shortcut.") }
                        Button {
                            Layout.alignment: Qt.AlignHCenter
                            highlighted: true
                            text: qsTr("Start dictating")
                            onClicked: if (onboardingOverlay.ob) onboardingOverlay.ob.finish()
                        }
                    }
                }

                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 8
                    Button {
                        flat: true
                        visible: onboardingOverlay.step > 0
                        text: qsTr("Back")
                        onClicked: onboardingOverlay.step -= 1
                    }
                    Label {
                        color: pal.textMuted
                        text: qsTr("Step %1 of %2").arg(onboardingOverlay.step + 1)
                                                   .arg(onboardingOverlay.stepCount)
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: proofreadDialog
        width: root.dialogWidth(840)
        height: Math.min(parent.height - 32, 620)
        title: qsTr("Proofreading result")
        closePolicy: Popup.NoAutoClose

        property string mode: "manual"
        property string original: ""
        property string corrected: ""
        property string diffHtml: ""
        property string streamText: ""
        property string errorText: ""

        readonly property var pc:
            (typeof proofreadController !== "undefined" && proofreadController)
            ? proofreadController : null

        function startRequest(text, level, provider) {
            corrected = ""; diffHtml = ""; streamText = ""; errorText = ""
            open()
            if (pc) pc.request(text, level, provider || "ollama")
        }

        Connections {
            target: proofreadDialog.pc
            function onPreviewChunk(text) { proofreadDialog.streamText = text }
            function onPreviewReady(original, corrected, diffHtml) {
                proofreadDialog.corrected = corrected
                proofreadDialog.diffHtml = diffHtml
            }
            function onFailed(message, hint) {
                proofreadDialog.errorText =
                    hint.length > 0 ? message + " — " + hint : message
            }
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                BusyIndicator {
                    width: 22
                    height: 22
                    running: proofreadDialog.pc && proofreadDialog.pc.busy
                    visible: running
                }
                Label {
                    Layout.fillWidth: true
                    color: pal.textMuted
                    text: proofreadDialog.pc && proofreadDialog.pc.busy
                          ? qsTr("Proofreading…")
                          : qsTr("Review changes")
                }
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.danger
                visible: proofreadDialog.errorText.length > 0
                text: proofreadDialog.errorText
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 8
                color: pal.surface
                border.color: pal.border
                border.width: 1

                Flickable {
                    id: proofreadFlick
                    anchors.fill: parent
                    anchors.margins: 14
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    flickableDirection: Flickable.VerticalFlick
                    contentWidth: width
                    contentHeight: Math.max(height, proofreadPreview.contentHeight)
                    ScrollBar.vertical: ViskaScrollBar {
                        policy: proofreadFlick.contentHeight > proofreadFlick.height + 1
                                ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                    }

                    TextEdit {
                        id: proofreadPreview
                        width: Math.max(0, proofreadFlick.width - 20)
                        height: Math.max(proofreadFlick.height, contentHeight)
                        readOnly: true
                        cursorVisible: false
                        selectByMouse: true
                        persistentSelection: true
                        wrapMode: TextEdit.WrapAtWordBoundaryOrAnywhere
                        textFormat: proofreadDialog.diffHtml.length > 0
                                    ? TextEdit.RichText : TextEdit.PlainText
                        color: pal.text
                        selectedTextColor: pal.selectionText
                        selectionColor: pal.accent
                        font.pixelSize: 15
                        // Stream plain text while working; show the diff when done.
                        text: proofreadDialog.diffHtml.length > 0
                              ? proofreadDialog.diffHtml
                              : proofreadDialog.streamText
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Item { Layout.fillWidth: true }
                Button {
                    text: qsTr("Accept")
                    highlighted: true
                    enabled: proofreadDialog.corrected.length > 0
                    onClicked: {
                        editor.text = proofreadDialog.corrected
                        proofreadDialog.close()
                    }
                }
                Button {
                    text: qsTr("Reject")
                    onClicked: {
                        proofreadDialog.close()
                    }
                }
            }
        }
    }

    ViskaDialog {
        id: micDialog
        objectName: "micDialog"
        width: Math.min(parent.width - 48, 420)
        title: qsTr("Test your microphone")
        standardButtons: Dialog.Close
        onClosed: if (typeof micTester !== "undefined" && micTester) micTester.stop()

        readonly property bool micReady:
            typeof micTester !== "undefined" && micTester && micTester.available
        readonly property bool micActive:
            typeof micTester !== "undefined" && micTester && micTester.active

        ColumnLayout {
            anchors.fill: parent
            spacing: 12

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: micDialog.micReady ? pal.textMuted : pal.danger
                text: micDialog.micReady
                    ? qsTr("Speak — the bar should move.")
                    : (typeof micTester !== "undefined" && micTester ? micTester.status : "")
            }

            ComboBox {
                id: deviceBox
                Layout.fillWidth: true
                enabled: micDialog.micReady && !micDialog.micActive
                textRole: "name"
                model: typeof micTester !== "undefined" && micTester ? micTester.devices : []
                function sync() {
                    if (!settingsService || count === 0) return
                    for (var i = 0; i < count; i++) {
                        if (model[i].name === settingsService.audioDevice) {
                            currentIndex = i
                            return
                        }
                    }
                    currentIndex = 0
                }
                Component.onCompleted: sync()
                onModelChanged: sync()
                onActivated: if (settingsService) settingsService.audioDevice = currentText
            }

            ProgressBar {
                Layout.fillWidth: true
                from: 0; to: 1
                value: typeof micTester !== "undefined" && micTester ? micTester.level : 0
            }

            Button {
                Layout.alignment: Qt.AlignHCenter
                enabled: micDialog.micReady
                text: micDialog.micActive ? qsTr("Stop test") : qsTr("Start test")
                onClicked: micDialog.micActive
                    ? micTester.stop()
                    : micTester.start(deviceBox.currentText || "default")
            }
        }
    }
}
