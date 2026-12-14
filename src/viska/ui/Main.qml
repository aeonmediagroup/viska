import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl as ControlsImpl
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
        "window": "#f8f6f0", "surface": "#ffffff", "surfaceElevated": "#ffffff",
        "border": "#deddd5", "text": "#21211e", "textMuted": "#62625c",
        "accent": "#bc3307", "onAccent": "#ffffff", "danger": "#b00020",
        "success": "#2e7d32", "onSuccess": "#ffffff", "warning": "#a15c00",
        "selectionText": "#ffffff"
    })

    property string partial: ""
    // The latest proofread dictation that landed in the editor, kept so it can be
    // swapped for the text as dictated. Valid only while the editor still ends with it.
    property string offerFinal: ""
    property string offerRaw: ""
    property bool offerShowingOriginal: false
    readonly property bool originalOfferValid: offerRaw.length > 0
        && editor.text.endsWith(offerShowingOriginal ? offerRaw : offerFinal)
    property string lastError: ""
    property string notice: ""  // non-fatal, e.g. the remote host fell back to the local model

    readonly property color orange: "#fa4b16"
    readonly property color plate: darkPalette ? "#353632" : "#eeece5"
    readonly property bool compact: height < 515
    property bool meetingPage: false
    property double listeningSince: 0
    property int elapsedSeconds: 0
    onListeningChanged: {
        if (listening) {
            listeningSince = Date.now()
            elapsedSeconds = 0
            meetingPage = false
        }
    }
    Timer {
        interval: 250
        repeat: true
        running: root.listening
        onTriggered: root.elapsedSeconds = Math.max(0, Math.floor((Date.now() - root.listeningSince) / 1000))
    }

    component KeyButton: Button {
        id: key
        property string glyph: ""
        property string hint: ""
        property bool quiet: false
        icon.source: glyph ? Qt.resolvedUrl("icons/" + glyph + ".svg") : ""
        icon.width: 17
        icon.height: 17
        icon.color: highlighted ? root.pal.window : quiet ? root.pal.textMuted : root.pal.text
        palette.buttonText: highlighted ? root.pal.window : quiet ? root.pal.textMuted : root.pal.text
        font.pixelSize: 13
        font.weight: Font.Medium
        horizontalPadding: display === AbstractButton.IconOnly ? 7 : 11
        verticalPadding: 6
        focusPolicy: Qt.StrongFocus
        opacity: enabled ? 1 : 0.46
        ToolTip.visible: hovered && hint.length > 0
        ToolTip.delay: 450
        ToolTip.text: hint
        background: Rectangle {
            implicitHeight: 32
            radius: 8
            color: key.highlighted ? root.pal.text
                 : key.down ? root.pal.border : key.hovered ? root.plate
                 : key.flat ? "transparent" : root.pal.surface
            border.width: key.visualFocus ? 2 : 1
            border.color: key.visualFocus ? root.orange
                        : key.flat || key.highlighted ? "transparent" : root.pal.border
            opacity: key.highlighted && key.down ? 0.76 : 1
        }
    }

    component ToolKey: KeyButton {
        flat: true
        quiet: true
        display: AbstractButton.IconOnly
        hint: text
        Accessible.name: text
    }

    component Toggle: Switch {
        id: toggle
        spacing: 9
        indicator: Rectangle {
            implicitWidth: 36
            implicitHeight: 21
            x: toggle.mirrored ? toggle.width - width - toggle.rightPadding : toggle.leftPadding
            y: Math.round((toggle.height - height) / 2)
            radius: 11
            color: toggle.checked ? root.orange : root.darkPalette ? "#686a64" : "#c2c3bd"
            border.width: toggle.visualFocus ? 2 : 0
            border.color: root.pal.text
            opacity: toggle.enabled ? 1 : 0.5
            Rectangle {
                x: 2 + toggle.visualPosition * (parent.width - width - 4)
                y: 2
                width: 17
                height: 17
                radius: 9
                color: "white"
                Behavior on x { enabled: !toggle.down; NumberAnimation { duration: 100 } }
            }
        }
    }

    component InputField: TextField {
        id: field
        padding: 7
        background: Rectangle {
            implicitWidth: 100
            implicitHeight: 32
            color: root.pal.surface
            radius: 7
            border.color: field.activeFocus ? root.orange : root.pal.border
        }
    }

    component ActionMenu: Menu {
        padding: 5
        margins: 6
        background: Rectangle {
            implicitWidth: 210
            color: root.pal.surfaceElevated
            radius: 10
            border.color: root.pal.border
        }
    }

    component Picker: ComboBox {
        id: picker
        property bool subtle: false
        property string glyph: ""
        ControlsImpl.IconImage {
            anchors.left: parent.left
            anchors.leftMargin: 9
            anchors.verticalCenter: parent.verticalCenter
            source: picker.glyph ? Qt.resolvedUrl("icons/" + picker.glyph + ".svg") : ""
            color: root.pal.textMuted
            width: 17; height: 17
            visible: picker.glyph !== ""
        }
        font.pixelSize: 13
        leftPadding: glyph ? 34 : 10
        rightPadding: 26
        background: Rectangle {
            implicitHeight: 32
            implicitWidth: 100
            radius: 8
            color: picker.hovered ? root.plate : picker.subtle ? "transparent" : root.pal.surface
            border.width: picker.visualFocus ? 2 : 1
            border.color: picker.visualFocus ? root.orange : picker.subtle ? "transparent" : root.pal.border
        }
    }

    // Track the actual microphone level. Hold a short history so the two
    // wings decay outwards when the speaker pauses.
    component LevelWing: Item {
        id: wing
        property bool reverse: false
        property var samples: []
        readonly property bool active: root.listening && visible && root.visible
        onActiveChanged: if (!active) samples = []
        Timer {
            interval: 55
            running: wing.active
            repeat: true
            onTriggered: {
                var level = root.dictation ? Math.max(0, root.dictation.level) : 0
                wing.samples = [Math.min(1, Math.sqrt(level * 3))].concat(wing.samples.slice(0, 40))
            }
        }
        Repeater {
            model: 41
            Rectangle {
                required property int index
                readonly property real sample: root.listening ? (wing.samples[index] || 0) : 0
                x: (wing.reverse ? 40 - index : index) * wing.width / 41
                width: Math.max(2, wing.width / 66)
                anchors.verticalCenter: parent.verticalCenter
                height: 3 + (wing.height - 4) * sample * (1 - index / 48)
                radius: 2
                color: root.orange
                opacity: (root.listening ? 1 : 0.46) * Math.min(1, (46 - index) / 21)
                Behavior on height { NumberAnimation { duration: 52 } }
            }
        }
    }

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

        implicitWidth: kind === "copy" ? copyText.implicitWidth + 44 : 33
        implicitHeight: 33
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
                radius: 8
                color: {
                    if (actionRoot.destructive) {
                        if (actionButton.down)
                            return Qt.tint(pal.surface, Qt.rgba(0.70, 0.18, 0.22, 0.18))
                        if (actionHover.hovered)
                            return Qt.tint(pal.surface, Qt.rgba(0.70, 0.18, 0.22, 0.09))
                    } else {
                        if (actionButton.down)
                            return Qt.tint(pal.surface, Qt.rgba(0.98, 0.35, 0.09, 0.22))
                        if (actionHover.hovered)
                            return Qt.tint(pal.surface, Qt.rgba(0.98, 0.35, 0.09, 0.12))
                    }
                    return pal.surface
                }
                border.width: actionButton.activeFocus ? 2 : 1
                border.color: actionButton.activeFocus
                    ? (actionRoot.destructive ? pal.danger : pal.accent)
                    : actionHover.hovered
                        ? Qt.tint(pal.border, Qt.rgba(0.99, 0.42, 0.20, 0.24))
                        : actionRoot.kind === "copy" ? pal.border : "transparent"

                Behavior on color {
                    ColorAnimation { duration: 110 }
                }
                Behavior on border.color {
                    ColorAnimation { duration: 110 }
                }
            }

            contentItem: Item {
                Label {
                    id: copyText
                    visible: actionRoot.kind === "copy"
                    anchors.right: parent.right
                    anchors.rightMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    text: actionRoot.accessibleName
                    font.pixelSize: 13
                    font.weight: Font.Medium
                    color: pal.text
                }
                ToolbarGlyph {
                    anchors.centerIn: parent
                    anchors.horizontalCenterOffset: opticalOffset.x - (copyText.visible ? (copyText.width + 4) / 2 : 0)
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
        // Standard buttons otherwise take their text from the system locale,
        // so an English Viska on a Swedish desktop said "Stäng". Name them
        // from Viska's own catalog; the qsTr() bindings re-evaluate when the
        // UI language changes at runtime.
        readonly property string closeButtonText: qsTr("Close")
        readonly property string okButtonText: qsTr("OK")
        function applyButtonTexts() {
            const closeButton = standardButton(Dialog.Close)
            if (closeButton) closeButton.text = closeButtonText
            const okButton = standardButton(Dialog.Ok)
            if (okButton) okButton.text = okButtonText
        }
        onCloseButtonTextChanged: applyButtonTexts()
        onOkButtonTextChanged: applyButtonTexts()
        onStandardButtonsChanged: applyButtonTexts()
        Component.onCompleted: applyButtonTexts()
        onAboutToShow: {
            applyButtonTexts()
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

    // A selectable card with a title and a short explanation. Cards in one
    // group behave as radio buttons; the owner keeps track of which is chosen.
    component ChoiceCard: Rectangle {
        id: card
        property string title: ""
        property string detail: ""
        property bool checked: false
        signal chosen()
        readonly property color accentTint: {
            var accent = Qt.color(root.pal.accent)
            return Qt.tint(root.pal.surfaceElevated || root.pal.surface,
                           Qt.rgba(accent.r, accent.g, accent.b, 0.12))
        }
        implicitHeight: cardText.implicitHeight + 26
        radius: 10
        color: checked ? accentTint : "transparent"
        border.width: checked ? 2 : 1
        border.color: checked ? root.pal.accent : root.pal.border
        activeFocusOnTab: true
        Accessible.role: Accessible.RadioButton
        Accessible.name: title
        Accessible.description: detail
        Accessible.checkable: true
        Accessible.checked: checked
        Accessible.onPressAction: card.chosen()
        Keys.onSpacePressed: card.chosen()

        Rectangle {
            anchors.fill: parent
            anchors.margins: -4
            radius: card.radius + 4
            color: "transparent"
            border.width: 2
            border.color: root.pal.accent
            visible: card.activeFocus
        }
        Rectangle {
            id: cardDot
            anchors.left: parent.left
            anchors.leftMargin: 14
            anchors.top: parent.top
            anchors.topMargin: 14
            width: 18
            height: 18
            radius: 9
            color: "transparent"
            border.width: 2
            border.color: card.checked ? root.pal.accent : root.pal.textMuted
            Rectangle {
                anchors.centerIn: parent
                width: 8
                height: 8
                radius: 4
                color: root.pal.accent
                visible: card.checked
            }
        }
        Column {
            id: cardText
            anchors.left: cardDot.right
            anchors.leftMargin: 12
            anchors.right: parent.right
            anchors.rightMargin: 14
            anchors.top: parent.top
            anchors.topMargin: 13
            spacing: 3
            Label {
                width: parent.width
                text: card.title
                font.weight: Font.DemiBold
                color: root.pal.text
                wrapMode: Text.WordWrap
            }
            Label {
                width: parent.width
                text: card.detail
                font.pixelSize: 13
                color: root.pal.textMuted
                wrapMode: Text.WordWrap
            }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: root.pointingCursorShape
            onClicked: card.chosen()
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
        // Rounding leaves size just under 1.0 when everything fits; hide the
        // bar then instead of drawing a full-height thumb.
        visible: size < 0.99
        active: hovered || pressed || size < 1.0
        interactive: true
        minimumSize: 0.08
        width: 11
        padding: 2
        background: Rectangle {
            radius: width / 2
            color: "transparent"
        }
        contentItem: Rectangle {
            implicitWidth: 7
            radius: width / 2
            color: bar.pressed || bar.hovered ? root.orange : root.pal.textMuted
            opacity: bar.pressed || bar.hovered ? 1.0 : 0.48
        }
    }

    // A global shortcut setting: shows the combo readably and records the
    // next key chord instead of making people type "ctrl+alt+d". The free
    // text field stays one click away for anything the recorder can't
    // capture. `others` lists Viska's other shortcuts as {label, combo} so a
    // chord already in use is refused instead of silently shadowing one.
    component ShortcutField: ColumnLayout {
        id: sf
        property string combo: ""
        property string placeholder: ""
        property var others: []
        // An optional shortcut may be empty: `emptyText` is shown then, and a
        // set shortcut gets a "Clear" link.
        property bool clearable: false
        property string emptyText: ""
        signal comboEdited(string combo)

        property bool listening: false
        property bool typing: false
        property string heldModifiers: ""
        property bool chordHadKey: false
        property string message: ""

        readonly property var capturer:
            (typeof shortcutCapture !== "undefined" && shortcutCapture) ? shortcutCapture : null

        spacing: 4

        function startListening() {
            message = ""
            heldModifiers = ""
            chordHadKey = false
            typing = false
            listening = true
            if (capturer) capturer.setListening(true)
            keyCatcher.forceActiveFocus()
        }
        function stopListening() {
            listening = false
            heldModifiers = ""
            if (capturer) capturer.setListening(false)
        }
        function conflictLabel(candidate) {
            for (var i = 0; i < others.length; i++) {
                var other = others[i]
                if (!other || !other.combo) continue
                var same = capturer ? capturer.sameCombo(candidate, other.combo)
                                    : candidate.toLowerCase() === String(other.combo).toLowerCase()
                if (same) return other.label
            }
            return ""
        }
        // Returns true when `candidate` was saved.
        function commit(candidate) {
            var value = String(candidate || "").trim()
            if (value.length === 0 || value === combo) {
                message = ""
                return value.length > 0
            }
            var used = conflictLabel(value)
            if (used.length > 0) {
                message = qsTr("Already used for “%1”.").arg(used)
                return false
            }
            message = ""
            comboEdited(value)
            return true
        }
        Component.onDestruction: if (listening && capturer) capturer.setListening(false)

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Rectangle {
                id: keyCatcher
                visible: !sf.typing
                Layout.fillWidth: true
                implicitHeight: Math.max(36, comboLabel.implicitHeight + 16)
                radius: 6
                color: root.pal.surface
                border.width: activeFocus || sf.listening ? 2 : 1
                border.color: sf.listening ? root.pal.accent : root.pal.border
                activeFocusOnTab: true
                Accessible.role: Accessible.EditableText
                Accessible.name: comboLabel.text

                Label {
                    id: comboLabel
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 10
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    color: sf.listening || sf.combo.length === 0 ? root.pal.textMuted : root.pal.text
                    font.bold: !sf.listening && sf.combo.length > 0
                    text: sf.listening
                          ? (sf.heldModifiers.length > 0
                             ? root.formatCombo(sf.heldModifiers, " + ") + " + …"
                             : qsTr("Press the keys…"))
                          : (sf.combo.length > 0 ? root.formatCombo(sf.combo, " + ")
                             : sf.emptyText.length > 0 ? sf.emptyText
                             : root.formatCombo(sf.placeholder, " + "))
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: if (!sf.listening) sf.startListening()
                }
                onActiveFocusChanged: if (!activeFocus && sf.listening) sf.stopListening()

                // Take Ctrl+W, Ctrl+Q … before window shortcuts can act on them.
                Keys.onShortcutOverride: event => { event.accepted = sf.listening }
                Keys.onPressed: event => {
                    if (!sf.listening) {
                        if (event.key === Qt.Key_Space || event.key === Qt.Key_Return
                                || event.key === Qt.Key_Enter) {
                            sf.startListening()
                            event.accepted = true
                        }
                        return
                    }
                    event.accepted = true
                    if (event.isAutoRepeat) return
                    var r = sf.capturer
                        ? sf.capturer.capture(event.key, event.modifiers, event.nativeScanCode)
                        : { combo: "", error: event.key === Qt.Key_Escape ? "cancel" : "unsupported",
                            modifiers: "" }
                    if (r.error === "cancel") {
                        sf.message = ""
                        sf.stopListening()
                        return
                    } else if (r.error === "pending") {
                        sf.heldModifiers = r.modifiers
                        return
                    }
                    sf.chordHadKey = true
                    if (r.error === "needs_modifier") {
                        sf.message = qsTr("Add Ctrl, Alt, Shift or ⌘/Super to the key.")
                    } else if (r.error === "unsupported") {
                        sf.message = qsTr("That key can’t be used in a shortcut. Try a letter, a digit or an F key.")
                    } else if (sf.commit(r.combo)) {
                        sf.stopListening()
                    }
                }
                Keys.onReleased: event => {
                    if (!sf.listening) return
                    event.accepted = true
                    // Qt still reports the key being released in the flags.
                    var held = event.modifiers
                    if (event.key === Qt.Key_Control) held &= ~Qt.ControlModifier
                    else if (event.key === Qt.Key_Shift) held &= ~Qt.ShiftModifier
                    else if (event.key === Qt.Key_Alt) held &= ~Qt.AltModifier
                    else if (event.key === Qt.Key_Meta) held &= ~Qt.MetaModifier
                    else return
                    var now = sf.capturer ? sf.capturer.modifierText(held) : ""
                    // Modifiers alone were pressed and let go: say what is missing.
                    if (now.length === 0 && sf.heldModifiers.length > 0 && !sf.chordHadKey)
                        sf.message = qsTr("Add Ctrl, Alt, Shift or ⌘/Super to the key.")
                    if (now.length === 0)
                        sf.chordHadKey = false
                    sf.heldModifiers = now
                }
            }

            InputField {
                id: comboText
                visible: sf.typing
                Layout.fillWidth: true
                placeholderText: sf.placeholder
                onEditingFinished: {
                    if (!sf.typing) return
                    if (sf.commit(text) || text.trim().length === 0)
                        sf.typing = false
                }
                Keys.onEscapePressed: event => {
                    sf.message = ""
                    sf.typing = false
                    event.accepted = true
                }
                // Let the settings page scroll over the field.
                WheelHandler {
                    target: null
                    onWheel: event => {
                        root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                        event.accepted = true
                    }
                }
            }

            Button {
                text: sf.listening ? qsTr("Cancel") : qsTr("Record")
                onClicked: {
                    if (sf.listening) {
                        sf.message = ""
                        sf.stopListening()
                    } else {
                        sf.startListening()
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Label {
                Layout.fillWidth: true
                visible: sf.message.length > 0
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: root.pal.danger
                text: sf.message
            }
            Item { Layout.fillWidth: true; visible: sf.message.length === 0 }
            Label {
                visible: sf.clearable && sf.combo.length > 0 && !sf.typing && !sf.listening
                font.pixelSize: 12
                font.underline: clearLinkArea.containsMouse
                color: root.pal.accent
                text: qsTr("Clear")
                Accessible.role: Accessible.Link
                MouseArea {
                    id: clearLinkArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: root.pointingCursorShape
                    onClicked: {
                        sf.message = ""
                        sf.comboEdited("")
                    }
                }
            }
            Label {
                visible: !sf.typing
                font.pixelSize: 12
                font.underline: typeLinkArea.containsMouse
                color: root.pal.accent
                text: qsTr("Type it instead")
                Accessible.role: Accessible.Link
                MouseArea {
                    id: typeLinkArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: root.pointingCursorShape
                    onClicked: {
                        sf.stopListening()
                        sf.message = ""
                        comboText.text = sf.combo
                        sf.typing = true
                        comboText.forceActiveFocus()
                        comboText.selectAll()
                    }
                }
            }
        }
    }

    // Status mark of a permission row: ✓ ready, ! needs action, – not in
    // use on this computer, empty ring = not checked yet.
    component PermissionMarker: Rectangle {
        property string status: "pending"
        readonly property bool filled: status === "ok" || status === "action"
        implicitWidth: 22
        implicitHeight: 22
        radius: 11
        color: status === "ok" ? root.pal.success
             : status === "action" ? root.pal.warning : "transparent"
        border.width: filled ? 0 : 1.5
        border.color: root.pal.textMuted
        Accessible.role: Accessible.StaticText
        Accessible.name: status === "ok" ? qsTr("Ready")
                       : status === "action" ? qsTr("Needs action")
                       : status === "off" ? qsTr("Not in use")
                       : qsTr("Not checked yet")
        Label {
            anchors.centerIn: parent
            text: parent.status === "ok" ? "✓" : parent.status === "action" ? "!"
                : parent.status === "off" ? "–" : ""
            color: parent.filled ? root.pal.onSuccess : root.pal.textMuted
            font.bold: true
            font.pixelSize: 13
        }
    }

    // One row of the permission list: mark, title, one sentence, at most
    // one action (a button or a switch).
    component PermissionRow: RowLayout {
        id: permRow
        property string status: "pending"
        property string title: ""
        property string detail: ""
        property string note: ""
        property string actionText: ""
        property bool actionEnabled: true
        property bool showSwitch: false
        property bool switchChecked: false
        property real level: -1
        signal actionTriggered()
        signal switchToggled(bool checked)

        Layout.fillWidth: true
        spacing: 12

        PermissionMarker {
            Layout.alignment: Qt.AlignTop
            Layout.topMargin: 1
            status: permRow.status
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 3
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.bold: true
                color: root.pal.text
                text: permRow.title
            }
            Label {
                Layout.fillWidth: true
                visible: text.length > 0
                wrapMode: Text.WordWrap
                color: root.pal.textMuted
                text: permRow.detail
            }
            ProgressBar {
                Layout.fillWidth: true
                Layout.maximumWidth: 240
                visible: permRow.level >= 0
                from: 0
                to: 1
                value: Math.max(0, permRow.level)
                Accessible.name: qsTr("Microphone level")
            }
            Label {
                Layout.fillWidth: true
                visible: text.length > 0
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: root.pal.textMuted
                text: permRow.note
            }
        }

        Button {
            Layout.alignment: Qt.AlignTop
            visible: permRow.actionText.length > 0 && !permRow.showSwitch
            enabled: permRow.actionEnabled
            focusPolicy: Qt.StrongFocus
            text: permRow.actionText
            Accessible.description: permRow.title
            onClicked: permRow.actionTriggered()
        }

        Toggle {
            Layout.alignment: Qt.AlignTop
            visible: permRow.showSwitch
            focusPolicy: Qt.StrongFocus
            checked: permRow.switchChecked
            Accessible.name: permRow.title
            onToggled: {
                var wanted = checked
                // Consent flows may refuse: the setting, not the click, decides.
                checked = Qt.binding(function() { return permRow.switchChecked })
                permRow.switchToggled(wanted)
            }
        }
    }

    // Everything system-wide dictation needs, as plain rows. Used by the
    // introduction and at the top of the System-wide dictation dialog.
    // Re-checks when its window becomes active and every three seconds,
    // so a permission granted in the system settings turns green by itself.
    component PermissionList: ColumnLayout {
        id: permList
        property bool onboardingMode: false
        property bool micChecked: false
        property bool micHeard: false
        property bool inputMonitoringRequested: false
        property bool pasteWasMissing: false
        property bool pasteAutoEnabled: false

        readonly property var hk:
            (typeof hotkeyManager !== "undefined" && hotkeyManager) ? hotkeyManager : null
        readonly property var inj:
            (typeof injectionLadder !== "undefined" && injectionLadder) ? injectionLadder : null
        readonly property var mic:
            (typeof micTester !== "undefined" && micTester) ? micTester : null
        readonly property bool micActive: mic !== null && mic.active
        readonly property string micStatus: micHeard ? "ok"
            : (micChecked && !micActive && mic !== null && !mic.available) ? "action"
            : "pending"
        readonly property var shortcutInfo: root.shortcutStatus(inputMonitoringRequested)
        readonly property var typingInfo: root.typingStatus()
        readonly property var doubleTapInfo: {
            if (!settingsService || !settingsService.evdevEnabled)
                return { status: "off",
                         text: qsTr("Optional. Viska then reads the keyboard directly, so it asks you first.") }
            if (root.hotkeyWorks("evdev"))
                return { status: "ok",
                         text: qsTr("Double-tap %1 to start or stop.")
                               .arg(root.modifierLabel(settingsService.evdevModifier)) }
            return { status: "action",
                     text: qsTr("Viska cannot read the keyboard yet. Add your user to the input group, then log out and back in.") }
        }
        readonly property bool macPastePermission: {
            var paste = root.statusEntry(root.injectionStatuses, "macos-paste")
            return paste !== null && paste.state === "ready"
        }
        readonly property bool needsAction: micStatus === "action"
            || shortcutInfo.status === "action" || typingInfo.status === "action"
            || (root.isLinux && doubleTapInfo.status === "action")

        spacing: 16

        function recheck() {
            if (hk) hk.recheck()
            if (inj) inj.probe_all()
        }

        function toggleMicTest() {
            if (!mic)
                return
            if (mic.active) {
                mic.stop()
                micStopTimer.stop()
                return
            }
            mic.refresh()
            micChecked = true
            mic.start(settingsService && settingsService.audioDevice.length > 0
                      ? settingsService.audioDevice : "default")
            micStopTimer.restart()
        }

        function runShortcutAction(action) {
            if (action === "enable" && settingsService) {
                settingsService.hotkeysEnabled = true
            } else if (action === "inputMonitoring" && hk) {
                hk.requestMacOSInputMonitoring()
                hk.openMacOSInputMonitoringSettings()
                inputMonitoringRequested = true
            } else if (action === "portal" && hk) {
                hk.restart()
            } else if (action === "settings") {
                settingsDialog.open()
            }
        }

        function runTypingAction(action) {
            if (action === "accessibility" && typeof outputRouter !== "undefined" && outputRouter) {
                outputRouter.requestMacOSAccessibility()
                outputRouter.openMacOSAccessibilitySettings()
            } else if (action === "portal" && inj) {
                inj.requestPortalPaste()
            } else if (action === "ydotool") {
                root.showYdotoolGuide(permList.Window.window)
            }
        }

        // Introduction only: the moment Accessibility is granted, turn on
        // automatic paste once (the user asked for it by granting).
        onMacPastePermissionChanged: {
            if (!onboardingMode || !root.isMacOS)
                return
            if (!macPastePermission) {
                pasteWasMissing = true
            } else if (pasteWasMissing && !pasteAutoEnabled && settingsService) {
                settingsService.autoPaste = true
                pasteAutoEnabled = true
            }
        }
        Component.onCompleted: if (!macPastePermission) pasteWasMissing = true

        onVisibleChanged: {
            if (visible) {
                if (mic) mic.refresh()
                micChecked = true
                recheck()
            } else if (micActive) {
                mic.stop()
            }
        }

        Timer {
            interval: 3000
            repeat: true
            running: permList.visible
            onTriggered: permList.recheck()
        }

        Timer {
            id: micStopTimer
            interval: 8000
            onTriggered: if (permList.mic && permList.mic.active) permList.mic.stop()
        }

        Connections {
            target: permList.mic
            function onLevelChanged(level) {
                if (permList.micActive && level > 0.05)
                    permList.micHeard = true
            }
        }

        Connections {
            target: permList.Window.window
            ignoreUnknownSignals: true
            function onActiveChanged() {
                if (permList.visible && permList.Window.window
                        && permList.Window.window.active)
                    permList.recheck()
            }
        }

        PermissionRow {
            title: qsTr("Microphone")
            status: permList.micStatus
            detail: permList.micStatus === "action"
                    ? qsTr("Viska could not use the microphone. Check that one is connected and that Viska may use it.")
                    : qsTr("Viska records only while you dictate.")
            level: permList.micActive ? permList.mic.level : -1
            actionText: permList.micActive ? qsTr("Stop") : qsTr("Test")
            onActionTriggered: permList.toggleMicTest()
        }

        PermissionRow {
            title: qsTr("Shortcut")
            status: permList.shortcutInfo.status
            detail: permList.shortcutInfo.text
            actionText: permList.shortcutInfo.actionText
            onActionTriggered: permList.runShortcutAction(permList.shortcutInfo.action)
        }

        PermissionRow {
            title: qsTr("Typing into other apps")
            status: permList.typingInfo.status
            detail: permList.typingInfo.text
            note: permList.typingInfo.status === "action"
                  ? qsTr("Until then the text is copied, and you paste it with %1.")
                        .arg(root.isMacOS ? "⌘V" : "Ctrl+V")
                  : ""
            actionText: permList.typingInfo.actionText
            actionEnabled: permList.typingInfo.action.length > 0
            showSwitch: permList.typingInfo.showSwitch
            switchChecked: settingsService ? settingsService.autoPaste : false
            onActionTriggered: permList.runTypingAction(permList.typingInfo.action)
            onSwitchToggled: function(checked) {
                if (settingsService) settingsService.autoPaste = checked
            }
        }

        PermissionRow {
            visible: root.isLinux
            title: qsTr("Double-tap to dictate")
            status: permList.doubleTapInfo.status
            detail: permList.doubleTapInfo.text
            showSwitch: true
            switchChecked: settingsService ? settingsService.evdevEnabled : false
            onSwitchToggled: function(checked) {
                if (!settingsService)
                    return
                if (checked && !settingsService.evdevEnabled) {
                    evdevConsent.ownerWindow = permList.Window.window || root
                    evdevConsent.open()
                } else if (!checked) {
                    settingsService.evdevEnabled = false
                }
            }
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
                InputField {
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

    // A running transcription can be stopped from the record button. The
    // button only becomes a stop button 1.5 s after transcription starts, so
    // the second click of a hurried double-click does not cancel the result.
    property bool transcriptionCancelArmed: false
    readonly property bool transcriptionCancellable: root.transcribing
        && root.transcriptionCancelArmed && root.dictation !== null
        && root.dictation.canCancelTranscription === true
    onTranscribingChanged: {
        if (root.transcribing) root.meetingPage = false
        root.transcriptionCancelArmed = false
        if (root.transcribing)
            transcriptionCancelArmTimer.restart()
        else
            transcriptionCancelArmTimer.stop()
    }
    Timer {
        id: transcriptionCancelArmTimer
        interval: 1500
        onTriggered: root.transcriptionCancelArmed = true
    }
    function cancelTranscription() {
        if (root.transcriptionCancellable)
            root.dictation.cancelTranscription()
    }
    Shortcut {
        sequence: "Escape"
        enabled: root.transcriptionCancellable
        onActivated: root.cancelTranscription()
    }

    // Speaker colours for meeting transcripts, readable on both themes.
    readonly property bool darkPalette: Qt.color(pal.window).hslLightness < 0.5
    readonly property var speakerColors: darkPalette
        ? ["#ff946a", "#c3b4ff", "#7fcf9c", "#c39bef", "#e7b85a", "#6fd0d6"]
        : ["#bc3307", "#5951a2", "#2b7a4b", "#8048b0", "#946000", "#0d7a80"]

    // Language chosen for the next meeting transcript ("" = dictation language).
    property string meetingLanguage: ""
    // How the import dialog was used last time, so the common case is one click.
    property string lastImportMode: "editor"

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

    function rememberOriginal(text) {
        var fp = (typeof finalizationPipeline !== "undefined" && finalizationPipeline)
                 ? finalizationPipeline : null
        if (fp && fp.lastWasProofread && fp.lastRawText.length > 0
                && fp.lastRawText !== text && fp.lastFinalText === text) {
            offerFinal = text
            offerRaw = fp.lastRawText
        } else {
            offerFinal = ""
            offerRaw = ""
        }
        offerShowingOriginal = false
    }

    // Swap the end of the editor between the proofread text and the text as it was
    // dictated, in place, and put what is now shown on the clipboard.
    function swapOriginal() {
        var from = offerShowingOriginal ? offerRaw : offerFinal
        var to = offerShowingOriginal ? offerFinal : offerRaw
        if (from.length === 0 || !editor.text.endsWith(from)) return
        editor.remove(editor.length - from.length, editor.length)
        editor.insert(editor.length, to)
        offerShowingOriginal = !offerShowingOriginal
        var rc = (typeof recentSegmentsController !== "undefined" && recentSegmentsController)
                 ? recentSegmentsController : null
        if (rc) rc.copy(to)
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

    // A stored combo ("cmd+shift+d", "ctrl+alt+d") as people read it.
    // `separator` joins the non-macOS form ("Ctrl + Alt + D" in the
    // shortcut recorder); macOS keeps its compact "⌘⇧D" style.
    function formatCombo(combo, separator) {
        var parts = String(combo || "").split("+")
        var macKeys = { "cmd": "⌘", "command": "⌘", "meta": "⌘", "super": "⌘", "ctrl": "⌃",
                        "control": "⌃", "alt": "⌥", "option": "⌥", "shift": "⇧" }
        var keys = { "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
                     "super": "Super", "meta": "Super", "cmd": "Super", "win": "Super" }
        var arrows = { "up": "↑", "down": "↓", "left": "←", "right": "→" }
        var out = []
        for (var i = 0; i < parts.length; i++) {
            var key = parts[i].trim().toLowerCase()
            if (key.length === 0)
                continue
            var mapped = root.isMacOS ? macKeys[key] : keys[key]
            if (mapped === undefined)
                mapped = arrows[key]
            if (mapped === undefined)
                mapped = key.length === 1 ? key.toUpperCase()
                                          : key.charAt(0).toUpperCase() + key.slice(1)
            out.push(mapped)
        }
        return root.isMacOS ? out.join("") : out.join(separator === undefined ? "+" : separator)
    }

    // Viska's own combo shortcuts on Linux/Windows except `except`, as
    // {label, combo} for ShortcutField's conflict check. Push-to-talk is
    // Linux-only, so it only counts there.
    function linuxShortcutList(except) {
        var s = settingsService
        var all = [
            { id: "toggle", label: qsTr("Toggle dictation"), combo: s ? s.hotkeyToggle : "" },
            { id: "alt", label: qsTr("Record with the other proofreading choice"),
              combo: s ? s.hotkeyToggleAlt : "" },
            { id: "ptt", label: qsTr("Push-to-talk"), combo: s ? s.hotkeyPtt : "" },
            { id: "language", label: qsTr("Switch dictation language"),
              combo: s ? s.hotkeyLanguage : "" },
            { id: "translate", label: qsTr("Dictate and translate"),
              combo: s ? s.hotkeyTranslate : "" },
            { id: "command", label: qsTr("Rewrite selection"),
              combo: s ? s.hotkeyCommand : "" }
        ]
        return all.filter(e => e.id !== except && (e.id !== "ptt" || root.isLinux))
    }
    function macShortcutList(except) {
        var s = settingsService
        var all = [
            { id: "toggle", label: qsTr("Global shortcut"),
              combo: s ? s.macosFallbackHotkey : "" },
            { id: "alt", label: qsTr("Record with the other proofreading choice"),
              combo: s ? s.macosAltHotkey : "" },
            { id: "language", label: qsTr("Switch dictation language"),
              combo: s ? s.macosLanguageHotkey : "" },
            { id: "translate", label: qsTr("Dictate and translate"),
              combo: s ? s.hotkeyTranslate : "" },
            { id: "command", label: qsTr("Rewrite selection"),
              combo: s ? s.hotkeyCommand : "" }
        ]
        return all.filter(e => e.id !== except)
    }
    // Languages a dictation can be translated into (core/translate.py).
    function translationLanguages() {
        return [
            { code: "en", name: qsTr("English") }, { code: "sv", name: qsTr("Swedish") },
            { code: "de", name: qsTr("German") }, { code: "fr", name: qsTr("French") },
            { code: "es", name: qsTr("Spanish") }, { code: "it", name: qsTr("Italian") },
            { code: "nl", name: qsTr("Dutch") }, { code: "no", name: qsTr("Norwegian") },
            { code: "da", name: qsTr("Danish") }, { code: "fi", name: qsTr("Finnish") },
            { code: "pl", name: qsTr("Polish") }, { code: "pt", name: qsTr("Portuguese") }
        ]
    }

    function modifierLabel(value) {
        return value === "alt" ? "Alt" : value === "shift" ? "Shift" : "Ctrl"
    }

    // Live backend status, shared by the permission list, the try-it step
    // and Help. Reading the lists here gives every binding a notify signal.
    readonly property var hotkeyStatuses:
        (typeof hotkeyManager !== "undefined" && hotkeyManager) ? hotkeyManager.statusList : []
    readonly property var injectionStatuses:
        (typeof injectionLadder !== "undefined" && injectionLadder)
        ? injectionLadder.statusList : []

    function statusEntry(list, id) {
        for (var i = 0; i < list.length; i++)
            if (list[i].id === id)
                return list[i]
        return null
    }

    function hotkeyWorks(id) {
        var entry = statusEntry(root.hotkeyStatuses, id)
        return entry !== null && entry.active === "yes" && entry.state === "ready"
    }

    // What actually starts a recording right now: { combo, gesture } where
    // either may be "" (the backend is missing, waiting or switched off).
    function startMethods() {
        var result = { combo: "", gesture: "" }
        if (!settingsService || !settingsService.hotkeysEnabled)
            return result
        if (root.isMacOS) {
            if (hotkeyWorks("macos")) {
                result.combo = formatCombo(settingsService.macosFallbackHotkey)
                if (settingsService.macosDoubleTapEnabled)
                    result.gesture = qsTr("left ⌘")
            }
            return result
        }
        if (root.isWindows) {
            var win = statusEntry(root.hotkeyStatuses, "windows")
            if (hotkeyWorks("windows")) {
                result.combo = formatCombo(settingsService.hotkeyToggle)
                if (settingsService.windowsDoubleTapEnabled
                        && String(win.detail).indexOf("double-tap unavailable") < 0)
                    result.gesture = qsTr("left Ctrl")
            }
            return result
        }
        if (hotkeyWorks("portal") || hotkeyWorks("x11"))
            result.combo = formatCombo(settingsService.hotkeyToggle)
        if (settingsService.evdevEnabled && hotkeyWorks("evdev"))
            result.gesture = modifierLabel(settingsService.evdevModifier)
        return result
    }

    function startMethodSummary() {
        var methods = startMethods()
        var gesture = methods.gesture.length > 0 ? qsTr("Double-tap %1").arg(methods.gesture) : ""
        if (gesture.length > 0 && methods.combo.length > 0)
            return qsTr("%1 or %2").arg(gesture).arg(methods.combo)
        return gesture.length > 0 ? gesture : methods.combo
    }

    // The "Shortcut" row of the permission list.
    function shortcutStatus(inputMonitoringRequested) {
        if (!settingsService || !settingsService.hotkeysEnabled)
            return { status: "action", text: qsTr("Shortcuts are turned off."),
                     actionText: qsTr("Turn on"), action: "enable" }
        var summary = startMethodSummary()
        if (summary.length > 0)
            return { status: "ok", text: summary, actionText: "", action: "" }
        if (root.isMacOS) {
            var mac = statusEntry(root.hotkeyStatuses, "macos")
            if (mac && String(mac.detail).indexOf("combo") >= 0)
                return { status: "action",
                         text: qsTr("Viska could not use this shortcut. Choose another one in Settings."),
                         actionText: qsTr("Open Settings"), action: "settings" }
            return { status: "action",
                     text: inputMonitoringRequested
                           ? qsTr("Restart Viska to finish.")
                           : qsTr("Allow Input Monitoring so that Viska notices the shortcut in other apps."),
                     actionText: qsTr("Open System Settings"), action: "inputMonitoring" }
        }
        if (root.isWindows)
            return { status: "action",
                     text: qsTr("Viska could not use this shortcut. Choose another one in Settings."),
                     actionText: qsTr("Open Settings"), action: "settings" }
        var portal = statusEntry(root.hotkeyStatuses, "portal")
        if (portal && (portal.active === "yes" || portal.offered === "yes"))
            return { status: "action",
                     text: qsTr("Your desktop asks you to confirm Viska's shortcut."),
                     actionText: qsTr("Set up"), action: "portal" }
        return { status: "action",
                 text: qsTr("Bind a shortcut in your system settings to “viska --toggle”."),
                 actionText: "", action: "" }
    }

    // The "Typing into other apps" row of the permission list.
    function typingStatus() {
        var mode = settingsService ? settingsService.outputMode : "type"
        if (mode === "clipboard" || mode === "in_app")
            return { status: "off",
                     text: qsTr("Off: your output setting keeps the text on the clipboard or in Viska."),
                     actionText: "", action: "", showSwitch: false }
        var autoPaste = settingsService ? settingsService.autoPaste : false
        if (root.isMacOS) {
            var paste = statusEntry(root.injectionStatuses, "macos-paste")
            if (!paste || paste.state !== "ready")
                return { status: "action",
                         text: qsTr("Allow Accessibility so that Viska can paste the text for you."),
                         actionText: qsTr("Open System Settings"), action: "accessibility",
                         showSwitch: false }
        }
        if (root.isMacOS || root.isWindows)
            return { status: autoPaste ? "ok" : "action",
                     text: autoPaste ? qsTr("Viska pastes the text where your cursor is.")
                                     : qsTr("Automatic paste is turned off."),
                     actionText: "", action: "", showSwitch: true }
        var inj = (typeof injectionLadder !== "undefined" && injectionLadder) ? injectionLadder : null
        if (inj && inj.autoPasteReady)
            return { status: "ok", text: qsTr("Viska pastes the text where your cursor is."),
                     actionText: "", action: "", showSwitch: false }
        var portalState = inj ? inj.portalState : "unavailable"
        if (portalState !== "unavailable") {
            var declined = false
            var row = statusEntry(root.injectionStatuses, "portal-remote-desktop")
            if (row)
                declined = row.detail === "the request was declined"
            return { status: "action",
                     text: declined ? qsTr("The request was declined.")
                                    : qsTr("Allow Viska to paste for you."),
                     actionText: portalState === "pending" ? qsTr("Waiting for your answer…")
                                                           : qsTr("Allow"),
                     action: portalState === "pending" ? "" : "portal", showSwitch: false }
        }
        return { status: "action", text: qsTr("Needs ydotool."),
                 actionText: qsTr("Show how"), action: "ydotool", showSwitch: false }
    }

    // Hotkey gestures as shown in Help: the configured combos, and the
    // double-tap gestures only when they are switched on.
    function hotkeyGuide() {
        var s = settingsService
        var rows = []
        if (root.isMacOS) {
            if (!s || s.macosDoubleTapEnabled)
                rows.push(
                    { keys: qsTr("Double-press left ⌘"), action: qsTr("Start or stop recording") },
                    { keys: qsTr("Hold ⇧ + double-press left ⌘"), action: qsTr("Record with the other proofreading choice") },
                    { keys: qsTr("Double-press right ⌘"), action: qsTr("Switch dictation language") })
            rows.push(
                { keys: formatCombo(s ? s.macosFallbackHotkey : "cmd+shift+d"),
                  action: qsTr("Start or stop recording") },
                { keys: formatCombo(s ? s.macosAltHotkey : "cmd+alt+shift+d"),
                  action: qsTr("Record with the other proofreading choice") },
                { keys: formatCombo(s ? s.macosLanguageHotkey : "ctrl+alt+shift+l"),
                  action: qsTr("Switch dictation language") })
            if (s && s.hotkeyTranslate.length > 0)
                rows.push({ keys: formatCombo(s.hotkeyTranslate),
                            action: qsTr("Dictate and translate") })
            if (s && s.hotkeyCommand.length > 0)
                rows.push({ keys: formatCombo(s.hotkeyCommand),
                            action: qsTr("Rewrite selection") })
            return rows
        }
        rows.push(
            { keys: formatCombo(s ? s.hotkeyToggle : "ctrl+alt+d"),
              action: qsTr("Start or stop recording") },
            { keys: formatCombo(s ? s.hotkeyToggleAlt : "ctrl+alt+shift+d"),
              action: qsTr("Record with the other proofreading choice") },
            { keys: formatCombo(s ? s.hotkeyLanguage : "ctrl+alt+shift+l"),
              action: qsTr("Switch dictation language") })
        if (s && s.hotkeyTranslate.length > 0)
            rows.push({ keys: formatCombo(s.hotkeyTranslate),
                        action: qsTr("Dictate and translate") })
        if (s && s.hotkeyCommand.length > 0)
            rows.push({ keys: formatCombo(s.hotkeyCommand),
                        action: qsTr("Rewrite selection") })
        if (root.isWindows && s && s.windowsDoubleTapEnabled)
            rows.push(
                { keys: qsTr("Double-press left Ctrl"), action: qsTr("Start or stop recording") },
                { keys: qsTr("Hold Shift + double-press left Ctrl"), action: qsTr("Record with the other proofreading choice") },
                { keys: qsTr("Double-press right Ctrl"), action: qsTr("Switch dictation language") })
        if (root.isLinux && s && s.evdevEnabled)
            rows.push({ keys: qsTr("Double-tap %1").arg(modifierLabel(s.evdevModifier)),
                        action: qsTr("Start or stop recording") })
        return rows
    }

    function openModels() {
        if (typeof modelsController !== "undefined" && modelsController)
            modelsController.refresh()
        modelsDialog.open()
    }

    function openSystemDialog(owner) {
        systemDialog.ownerWindow = owner || root
        systemDialog.open()
    }

    // "Show how" in the permission list: the ydotool guide lives in the
    // System-wide dictation dialog.
    function showYdotoolGuide(owner) {
        systemDialog.ydotoolGuideExpanded = true
        if (!systemDialog.opened)
            openSystemDialog(owner)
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
        var selected = root.dictation.chooseAudioFile(
            defaultRecordingFolderUrl(), qsTr("Import audio or video file"))
        if (selected)
            importChoiceDialog.openFor(selected)
    }

    readonly property var audioFileExtensions:
        ["mp3", "ogg", "oga", "opus", "wav", "m4a", "aac", "flac", "webm",
         "mp4", "m4v", "mov", "mkv", "avi", "wmv", "mpg", "mpeg", "mts", "m2ts", "3gp"]

    function isAudioFileUrl(url) {
        var name = String(url).toLowerCase()
        var dot = name.lastIndexOf(".")
        return dot >= 0 && root.audioFileExtensions.indexOf(name.slice(dot + 1)) >= 0
    }

    function meetingServiceOrNull() {
        return (typeof meetingService !== "undefined" && meetingService) ? meetingService : null
    }

    // Starts a meeting transcript, asking first when it would replace one
    // the user has not saved yet.
    function startMeeting(path, identify, language, ownerWindow) {
        var ms = root.meetingServiceOrNull()
        if (!ms || ms.busy)
            return
        var go = function() {
            meetingDialog.chosenPath = path
            meetingIdentifySpeakers.checked = identify
            if (ms.start(path, 0, identify, language) || ms.status === "error")
                meetingDialog.open()
        }
        if (ms.unsaved === true) {
            meetingReplaceDialog.ownerWindow = ownerWindow || root
            meetingReplaceDialog.proceed = go
            meetingReplaceDialog.open()
        } else {
            go()
        }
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

    // Pixels to scroll for one wheel event. A touchpad reports pixels; a mouse wheel
    // notch (120 units) moves about three lines, as elsewhere on the desktop.
    function wheelDelta(pixelDelta, angleDelta) {
        if (pixelDelta && pixelDelta.y !== 0)
            return pixelDelta.y
        return angleDelta ? angleDelta.y * 0.6 : 0
    }

    function scrollSettingsBy(pixelDelta, angleDelta) {
        if (!settingsScroll)
            return
        var delta = root.wheelDelta(pixelDelta, angleDelta)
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
        function onEditorReady(text) {
            root.appendToEditor(text)
            root.rememberOriginal(text)
        }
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
        id: mainContent
        anchors.fill: parent
        spacing: 0
        enabled: !onboardingOverlay.visible

        Item {
            Layout.fillWidth: true
            Layout.preferredHeight: root.compact ? 47 : 58
            Row {
                anchors.left: parent.left
                anchors.leftMargin: 20
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                Image {
                    source: "icons/anslag.svg"
                    sourceSize: Qt.size(66, 58)
                    width: 32
                    height: 28
                    anchors.verticalCenter: parent.verticalCenter
                }
                Label {
                    text: qsTr("Viska")
                    color: pal.text
                    font.pixelSize: 24
                    font.weight: Font.Bold
                    font.letterSpacing: -1
                }
            }

            Rectangle {
                anchors.centerIn: parent
                width: tabs.implicitWidth + 6
                height: 38
                radius: 11
                color: root.plate
                border.color: pal.border
                Row {
                    id: tabs
                    anchors.centerIn: parent
                    spacing: 2
                    KeyButton {
                        objectName: "dictationTab"
                        text: qsTr("Dictation")
                        glyph: "sound"
                        flat: root.meetingPage
                        quiet: flat
                        Accessible.role: Accessible.PageTab
                        Accessible.selected: !flat
                        onClicked: root.meetingPage = false
                    }
                    KeyButton {
                        objectName: "meetingTab"
                        enabled: !root.listening && !root.transcribing
                        text: qsTr("Meeting")
                        glyph: "people"
                        flat: !root.meetingPage
                        quiet: flat
                        Accessible.role: Accessible.PageTab
                        Accessible.selected: !flat
                        onClicked: meetingDialog.open()
                    }
                }
            }
            Row {
                anchors.right: parent.right
                anchors.rightMargin: 15
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                ToolKey {
                    objectName: "historyButton"
                    text: qsTr("History")
                    glyph: "clock"
                    onClicked: {
                        if (typeof historyController !== "undefined" && historyController)
                            historyController.refresh()
                        historyDialog.open()
                    }
                }
                ToolKey {
                    objectName: "settingsButton"
                    text: qsTr("Settings")
                    glyph: "settings"
                    onClicked: settingsDialog.open()
                }
                ToolKey {
                    id: mainMenuButton
                    objectName: "mainMenuButton"
                    glyph: "more"
                    text: qsTr("Menu")
                    onClicked: mainMenu.open()
                    ActionMenu {
                        id: mainMenu
                        x: mainMenuButton.width - width
                        y: mainMenuButton.height + 4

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
                        MenuItem {
                            enabled: !root.listening && !root.transcribing
                            text: qsTr("Meeting or interview…")
                            onTriggered: meetingDialog.open()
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
                        MenuItem {
                            text: qsTr("System-wide dictation…")
                            onTriggered: root.openSystemDialog(root)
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
                            text: qsTr("Support the developer…")
                            onTriggered: Qt.openUrlExternally(qsTr("https://getviska.app/about/#support"))
                        }
                        MenuItem {
                            text: qsTr("About")
                            onTriggered: aboutDialog.open()
                        }
                    }
                }
            }
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 1
                color: pal.border
            }
        }

        ColumnLayout {
            id: dictationPage
            visible: !root.meetingPage
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            spacing: root.compact ? 5 : 10

            Item {
                id: topControls
                Layout.topMargin: root.compact ? 5 : 15
                Layout.fillWidth: true
                Layout.preferredHeight: root.compact ? 60 : 88
                LevelWing {
                    id: leftTopControls
                    reverse: true
                    anchors.right: recordButton.left
                    anchors.rightMargin: 20
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(242, (parent.width - recordButton.width) / 2 - 30)
                    height: parent.height - 8
                }
                Item {
                    id: recordButton
                    objectName: "recordButton"
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.verticalCenter: parent.verticalCenter
                    width: root.compact ? 54 : 76
                    height: width
                    // Keyboard and screen-reader access to the core action.
                    activeFocusOnTab: true
                    Accessible.role: Accessible.Button
                    Accessible.name: root.listening ? qsTr("Stop")
                                   : root.transcriptionCancellable ? qsTr("Cancel transcription")
                                   : qsTr("Record")
                    Accessible.onPressAction: recordButton.activate()
                    Keys.onSpacePressed: recordButton.activate()
                    Keys.onReturnPressed: recordButton.activate()
                    Keys.onEnterPressed: recordButton.activate()

                    function activate() {
                        if (root.transcriptionCancellable)
                            root.cancelTranscription()
                        else if (recordMouse.enabled)
                            root.dictation.toggle()
                    }
                    Rectangle {
                        id: ring
                        anchors.fill: parent
                        anchors.margins: -5
                        radius: 24
                        color: "transparent"
                        border.width: 2
                        border.color: root.orange
                        visible: recordButton.activeFocus
                    }
                    Rectangle {
                        anchors.fill: parent
                        radius: width * 0.265
                        color: "#b63108"
                    }
                    Rectangle {
                        width: parent.width
                        height: parent.height - 5
                        y: recordMouse.pressed ? 4 : 0
                        Behavior on y { NumberAnimation { duration: 80 } }
                        radius: width * 0.26
                        border.width: 2
                        border.color: "#53fff9ec"
                        gradient: Gradient {
                            GradientStop { position: 0; color: recordMouse.containsMouse ? "#ff8c48" : "#ff7836" }
                            GradientStop { position: 0.52; color: "#ff5016" }
                            GradientStop { position: 1; color: "#ed400d" }
                        }
                        Image {
                            anchors.centerIn: parent
                            width: parent.width * 0.5
                            height: width
                            source: "icons/mic.svg"
                            sourceSize: Qt.size(80, 80)
                            visible: !root.transcribing && !(root.listening && recordMouse.containsMouse)
                        }
                        BusyIndicator {
                            anchors.centerIn: parent
                            width: 38
                            height: 38
                            running: root.transcribing
                            visible: running
                            palette.dark: "white"
                        }
                        Rectangle {
                            objectName: "transcriptionStopGlyph"
                            anchors.centerIn: parent
                            width: root.listening ? 23 : 12
                            height: width
                            radius: 4
                            color: "#fffefa"
                            visible: root.transcriptionCancellable || (root.listening && recordMouse.containsMouse)
                        }
                    }
                    MouseArea {
                        id: recordMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        enabled: root.dictation !== null
                                 && (!root.transcribing || root.transcriptionCancellable)
                        cursorShape: enabled ? root.pointingCursorShape : Qt.ArrowCursor
                        onClicked: recordButton.activate()
                    }

                    ToolTip.visible: recordMouse.containsMouse
                    ToolTip.delay: 300
                    ToolTip.text: root.transcriptionCancellable ? qsTr("Cancel transcription (Esc)") : recordButton.Accessible.name
                }
                LevelWing {
                    id: rightTopControls
                    anchors.left: recordButton.right
                    anchors.leftMargin: 20
                    anchors.verticalCenter: parent.verticalCenter
                    width: leftTopControls.width
                    height: leftTopControls.height
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 8

                Rectangle {
                    visible: root.listening
                    width: 7; height: 7; radius: 4
                    color: root.orange
                }
                Label {
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    color: pal.text
                    text: {
                        switch (root.dictationState) {
                        case "listening":
                            // Say when this recording will be proofread, so the
                            // second hotkey's effect is visible while speaking.
                            if (root.dictation && root.dictation.recordingCommands)
                                return qsTr("Listening… say how to change the selected text")
                            if (root.dictation && root.dictation.recordingTranslates)
                                return qsTr("Listening… (translating after)")
                            return root.dictation && root.dictation.recordingProofreads
                                   ? qsTr("Listening… (proofreading after)")
                                   : qsTr("Listening…")
                        case "transcribing": return qsTr("Transcribing…")
                        case "error": return qsTr("Something went wrong")
                        default: return qsTr("Ready")
                        }
                    }
                }

                Label {
                    visible: root.listening
                    font.pixelSize: 13
                    color: pal.textMuted
                    text: String(Math.floor(root.elapsedSeconds / 60)).padStart(2, "0")
                          + ":" + String(root.elapsedSeconds % 60).padStart(2, "0")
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
            RowLayout {
                Layout.fillWidth: true
                visible: root.lastError.length > 0
                spacing: 10

                Label {
                    Layout.fillWidth: true
                    visible: root.lastError.length > 0
                    wrapMode: Text.WordWrap
                    maximumLineCount: 3
                    elide: Text.ElideRight
                    color: pal.danger
                    text: root.lastError
                }

                // The "no speech model" error comes with its fix.
                Button {
                    objectName: "downloadModelButton"
                    visible: settingsService !== null && settingsService.engine === "local"
                             && root.dictation !== null && root.dictation.modelName.length === 0
                    text: qsTr("Download a model")
                    onClicked: root.openModels()
                }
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
            Rectangle {
                id: editorBox
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 140
                radius: 13
                clip: true
                color: pal.surface
                border.color: pal.border
                RowLayout {
                    id: editorActions
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.margins: 12
                    height: root.compact ? 40 : 52
                    spacing: 5
                    KeyButton {
                        id: languageSwitch
                        objectName: "dictationLanguage"
                        readonly property string currentValue: settingsService ? settingsService.activeLanguage : "sv"
                        readonly property string nextValue: root._nextLanguage()
                        readonly property var names: typeof languageController !== "undefined" && languageController
                                                     ? languageController.options : []
                        function nameFor(code) {
                            var option = names.find(o => o.code === code)
                            return option ? option.name : root._languageBadge(code)
                        }
                        text: nameFor(currentValue)
                        enabled: nextValue !== "" && nextValue !== currentValue
                                 && !root.listening && !root.transcribing
                        hint: enabled ? qsTr("Switch dictation language") + " → " + nameFor(nextValue) : ""
                        Accessible.name: qsTr("Language") + ": " + text
                        Accessible.description: hint
                        onClicked: root.toggleLanguage()
                        Layout.preferredWidth: 155
                        Layout.preferredHeight: root.compact ? 36 : 40
                        flat: true
                        horizontalPadding: 9
                        contentItem: RowLayout {
                            spacing: 9
                            ControlsImpl.IconImage {
                                source: "icons/globe.svg"
                                color: root.pal.textMuted
                                Layout.preferredWidth: 18
                                Layout.preferredHeight: 18
                            }
                            Label {
                                Layout.fillWidth: true
                                text: languageSwitch.text
                                font: languageSwitch.font
                                color: root.pal.text
                                elide: Text.ElideRight
                            }
                            ControlsImpl.IconImage {
                                source: "icons/swap.svg"
                                color: languageSwitch.enabled ? root.pal.accent : root.pal.textMuted
                                Layout.preferredWidth: 18
                                Layout.preferredHeight: 18
                            }
                        }
                    }
                    Item { Layout.fillWidth: true }
                    HeaderActionButton {
                        id: importAudioButton
                        kind: "import"
                        actionEnabled: root.dictation && !root.listening && !root.transcribing
                        accessibleName: qsTr("Import audio or video file")
                        accessibleDescription: qsTr("Choose an audio or video file to transcribe")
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
                    HeaderActionButton {
                        id: clearButton
                        kind: "clear"
                        actionEnabled: editor.length > 0
                        destructive: true
                        accessibleName: qsTr("Clear")
                        accessibleDescription: qsTr("Clear all text from the editor")
                        onTriggered: editor.clear()
                    }
                    Rectangle { width: 1; height: 17; color: pal.border }
                    HeaderActionButton {
                        id: copyButton
                        kind: "copy"
                        actionEnabled: editor.length > 0
                        accessibleName: qsTr("Copy")
                        accessibleDescription: qsTr("Copy all text to the clipboard")
                        onTriggered: root.copyEditorText()
                    }
                }
                Rectangle { y: editorActions.height; x: 1; width: parent.width - 2; height: 1; color: pal.border }
                Flickable {
                    id: editorFlick
                    anchors.fill: parent
                    anchors.leftMargin: 21
                    anchors.rightMargin: 10
                    anchors.topMargin: editorActions.height + 16
                    anchors.bottomMargin: editTools.height + 14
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
                            font.pixelSize: 17
                            color: pal.text
                            selectedTextColor: pal.selectionText
                            selectionColor: pal.accent
                            cursorVisible: activeFocus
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
                            font.pixelSize: 17
                            lineHeight: 1.25
                            color: pal.textMuted
                            text: root.partial
                            onTextChanged: Qt.callLater(editorFlick.followPreview)
                        }
                    }
                }

                Label {
                    anchors.fill: parent
                    anchors.leftMargin: 21
                    anchors.rightMargin: 10
                    anchors.topMargin: editorActions.height + 16
                    anchors.bottomMargin: editTools.height + 14
                    visible: editor.text.length === 0 && root.partial.length === 0
                    text: qsTr("Dictated text appears here…")
                    color: pal.textMuted
                    font.pixelSize: 17
                }
                Rectangle { y: editTools.y; x: 16; width: parent.width - 32; height: 1; color: pal.border }
                RowLayout {
                    id: editTools
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.leftMargin: 13
                    anchors.rightMargin: 13
                    height: root.compact ? 42 : 55
                    spacing: 5
                    ToolKey {
                        glyph: "undo"
                        text: qsTr("Undo")
                        enabled: editor.canUndo
                        onClicked: editor.undo()
                    }
                    ToolKey {
                        glyph: "cut"
                        text: qsTr("Cut all")
                        enabled: editor.length > 0
                        onClicked: { editor.selectAll(); editor.cut() }
                    }
                    KeyButton {
                        objectName: "originalSwapButton"
                        visible: root.originalOfferValid
                        flat: true
                        quiet: true
                        glyph: "swap"
                        display: root.compact ? AbstractButton.IconOnly
                                              : AbstractButton.TextBesideIcon
                        text: root.offerShowingOriginal ? qsTr("Show proofread")
                                                        : qsTr("Show original")
                        hint: root.offerShowingOriginal
                              ? qsTr("Put the proofread text back")
                              : qsTr("Show the text as you dictated it, before proofreading")
                        onClicked: root.swapOriginal()
                    }
                    Label {
                        visible: editorBox.width > 600 && editor.length > 0
                        Layout.leftMargin: 7
                        color: pal.textMuted
                        font.pixelSize: 12
                        text: qsTr("%1 words").arg((editor.text.match(/\S+/g) || []).length)
                    }
                    Item { Layout.fillWidth: true }
                    Picker {
                        id: levelBox
                        Layout.preferredWidth: 122
                        subtle: true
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
                    KeyButton {
                        highlighted: true
                        glyph: "pen"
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
                    ToolKey {
                        glyph: "cloud"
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
            }
        }
        Item {
            id: meetingSlot
            visible: root.meetingPage
            Layout.fillWidth: true
            Layout.fillHeight: true
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 17
            Layout.rightMargin: 17
            Layout.preferredHeight: root.compact ? 37 : 48
            spacing: 5
            Picker {
                id: engineBox
                objectName: "engineBox"
                Layout.preferredWidth: Math.min(256, root.width * 0.39)
                subtle: true
                font.pixelSize: 12
                glyph: "laptop"
                Accessible.name: qsTr("Engine")
                displayText: currentValue === "local" ? qsTr("On this computer") : currentText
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

            KeyButton {
                visible: settingsService && settingsService.engine === "remote-host"
                flat: true
                text: qsTr("Host settings…")
                onClicked: remoteHostDialog.open()
            }
            KeyButton {
                objectName: "currentModel"
                Layout.fillWidth: true
                Layout.minimumWidth: 70
                flat: true
                quiet: true
                font.pixelSize: 12
                text: root.dictation && root.dictation.modelName.length > 0
                      ? root.dictation.modelName : qsTr("Download a model")
                hint: qsTr("Models")
                onClicked: root.openModels()
                contentItem: Label {
                    text: parent.text + "  ⌄"
                    horizontalAlignment: Text.AlignRight
                    verticalAlignment: Text.AlignVCenter
                    color: pal.textMuted
                    elide: Text.ElideMiddle
                    font.pixelSize: 12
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
            color: "#f01e1f1d"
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
                          ? (settingsService && settingsService.hotkeysEnabled && settingsService.macosDoubleTapEnabled
                             ? qsTr("Recording — double-tap Command to stop")
                             : qsTr("Recording — press the microphone button to stop"))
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
                text: qsTr("Viska is ready. Record with the microphone button or your configured hotkey, then stop recording when you want the text transcribed.")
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
                KeyButton {
                    text: qsTr("Open Help")
                    onClicked: {
                        welcomeDialog.close()
                        helpDialog.open()
                    }
                }
                KeyButton {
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
            ScrollBar.vertical: ViskaScrollBar {
                // A custom bar in a ScrollView must place itself.
                parent: helpScroll
                x: helpScroll.mirrored ? 0 : helpScroll.width - width
                y: helpScroll.topPadding
                height: helpScroll.availableHeight
            }

            ColumnLayout {
                width: Math.max(0, helpScroll.availableWidth - 18)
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
                    text: qsTr("Choose an engine and model, press the microphone button, speak, then stop recording. By default Viska keeps listening until you stop manually, so pauses do not start transcription unless you enable silence auto-stop.")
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
                    text: qsTr("Local speech models (Whisper and Cohere Transcribe) run on this computer. Optional cloud providers such as Deepgram, OpenAI, OpenRouter, xAI, Gemini and Mistral can be configured from Cloud providers when you want their models inside the same desktop workflow.")
                }

                Label {
                    Layout.fillWidth: true
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Proofreading")
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Two modes: Grammar fixes spelling, punctuation and grammar with minimal changes; Intuitive also removes filler words, false starts and cut-off sentences. Turn on automatic proofreading in Settings, or use the second recording hotkey to proofread a single recording. Local proofreading runs through Ollama on this computer; the recommended cloud option, Kimi K3 on Ollama Cloud, does not log or train on your text.")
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
                    KeyButton {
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
                      ? qsTr("Viska %1 beta").arg(appVersion)
                      : qsTr("Viska beta")
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("Local-first speech-to-text for Linux, Windows and macOS, with local Whisper and Cohere Transcribe models and optional cloud engines.")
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
                textFormat: Text.RichText
                color: pal.textMuted
                linkColor: pal.accent
                text: qsTr("Viska is free. If it saves you time, you can <a href=\"https://getviska.app/about/#support\">support the developer</a>.")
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
            var delta = root.wheelDelta(pixelDelta, angleDelta)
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

        onOpened: {
            syncProofreadPromptEditor()
            syncReplacements(false)
        }

        property bool wordsAdvancedExpanded: false

        // Local rows for the replacement editor. Saved rows mirror
        // settingsService.replacements in order; at most one unsaved draft
        // row follows them, so a row's index is also its settings index.
        ListModel { id: replacementRows }

        function sameReplacements(list) {
            var saved = 0
            for (var i = 0; i < replacementRows.count; i++) {
                var row = replacementRows.get(i)
                if (!row.saved)
                    continue
                if (saved >= list.length || list[saved].from !== row.source.trim()
                        || list[saved].to !== row.target)
                    return false
                saved++
            }
            return saved === list.length
        }

        function syncReplacements(force) {
            var list = settingsService ? settingsService.replacements : []
            if (!force && sameReplacements(list))
                return
            var drafts = []
            for (var i = 0; i < replacementRows.count; i++) {
                var row = replacementRows.get(i)
                if (!row.saved)
                    drafts.push({ source: row.source, target: row.target, saved: false })
            }
            replacementRows.clear()
            for (var j = 0; j < list.length; j++)
                replacementRows.append({ source: list[j].from, target: list[j].to, saved: true })
            for (var k = 0; k < drafts.length && k < 1; k++)
                replacementRows.append(drafts[k])
        }

        function draftIndex() {
            for (var i = 0; i < replacementRows.count; i++)
                if (!replacementRows.get(i).saved)
                    return i
            return -1
        }

        function addReplacementRow() {
            var index = draftIndex()
            if (index < 0) {
                replacementRows.append({ source: "", target: "", saved: false })
                index = replacementRows.count - 1
            }
            Qt.callLater(function() {
                var item = replacementRepeater.itemAt(index)
                if (item)
                    item.focusSource()
            })
        }

        // A row is saved when its field is left, and a new row only once
        // "Heard as" has content.
        function commitReplacement(index, source, target) {
            if (!settingsService || index < 0 || index >= replacementRows.count)
                return
            var wasSaved = replacementRows.get(index).saved
            replacementRows.setProperty(index, "source", source)
            replacementRows.setProperty(index, "target", target)
            if (wasSaved) {
                if (!settingsService.setReplacement(index, source, target))
                    syncReplacements(true)  // e.g. "Heard as" emptied: show the saved value
            } else if (source.trim().length > 0) {
                // Mark the row saved first: addReplacement() notifies synchronously, and
                // a draft still marked unsaved would be rebuilt as a second row, which
                // also took the focus away from Tab into "Write as".
                replacementRows.setProperty(index, "saved", true)
                if (!settingsService.addReplacement(source, target))
                    replacementRows.setProperty(index, "saved", false)
            }
        }

        function removeReplacementRow(index) {
            if (index < 0 || index >= replacementRows.count)
                return
            var wasSaved = replacementRows.get(index).saved
            replacementRows.remove(index)
            if (wasSaved && settingsService)
                settingsService.removeReplacement(index)
        }

        function scrollInnerThenSettings(flick, pixelDelta, angleDelta) {
            var delta = root.wheelDelta(pixelDelta, angleDelta)
            if (delta === 0)
                return
            var maxY = Math.max(0, flick.contentHeight - flick.height)
            var nextY = Math.max(0, Math.min(maxY, flick.contentY - delta))
            if (nextY !== flick.contentY) {
                flick.contentY = nextY
                return
            }
            root.scrollSettingsBy(pixelDelta, angleDelta)
        }

        Component.onCompleted: syncReplacements(true)

        RowLayout {
            id: sectionBar
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: 19
            spacing: 8
            Image { source: "icons/anslag.svg"; sourceSize: Qt.size(54, 46); Layout.preferredWidth: 27; Layout.preferredHeight: 23 }
            Label { text: qsTr("Settings"); color: pal.text; font.pixelSize: 21; font.bold: true }
            Item { Layout.fillWidth: true }
            Picker {
                objectName: "settingsSectionPicker"
                Layout.preferredWidth: 236
                readonly property var headings: [appearanceHeading, dictationHeading, exportHeading,
                                                 hotkeysHeading, accelerationHeading, proofreadingHeading,
                                                 wordsHeading, setupHeading]
                model: headings.map(item => item.text)
                currentIndex: {
                    var top = settingsScroll.contentY + 16
                    if (settingsScroll.atYEnd) return headings.length - 1
                    for (var i = headings.length - 1; i > 0; --i)
                        if (headings[i].y <= top) return i
                    return 0
                }
                onActivated: index => {
                    var y = headings[index].y - 7
                    settingsScroll.contentY = Math.max(0, Math.min(y, settingsScroll.contentHeight - settingsScroll.height))
                }
            }
        }
        Flickable {
            id: settingsScroll
            objectName: "settingsFlick"
            anchors.fill: parent
            anchors.margins: 20
            anchors.topMargin: 69
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            contentWidth: width
            contentHeight: settingsColumn.implicitHeight
            ScrollBar.vertical: ViskaScrollBar {
                policy: settingsScroll.contentHeight > settingsScroll.height + 1
                        ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            }
            // Same step as the fields inside the page, instead of Flickable's slow default.
            WheelHandler {
                target: null
                onWheel: event => {
                    root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                    event.accepted = true
                }
            }

            ColumnLayout {
                id: settingsColumn
                width: Math.max(0, settingsScroll.width - 20)
                spacing: 14

                Label {
                    id: appearanceHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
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
                    Picker {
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
                    Picker {
                        id: languageBox
                        Layout.fillWidth: true
                        textRole: "label"
                        valueRole: "value"
                        model: [
                            { label: qsTr("System default"), value: "system" },
                            { label: "English", value: "en" },
                            { label: "Svenska", value: "sv" },
                            { label: "Deutsch", value: "de" },
                            { label: "Español", value: "es" },
                            { label: "Français", value: "fr" },
                            { label: "Português (Brasil)", value: "pt_BR" }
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
                    id: dictationHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Dictation")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 10

                    Toggle {
                        Layout.fillWidth: true
                        text: qsTr("Beep on start and stop")
                        checked: settingsService ? settingsService.soundCues : true
                        onToggled: if (settingsService) settingsService.soundCues = checked
                    }

                    Item { Layout.fillWidth: true; visible: parent.columns > 1 }

                    Toggle {
                        Layout.fillWidth: true
                        text: qsTr("Auto-copy")
                        checked: settingsService ? settingsService.autoCopy : true
                        onToggled: if (settingsService) settingsService.autoCopy = checked
                    }

                    Item { Layout.fillWidth: true; visible: parent.columns > 1 }

                    Toggle {
                        Layout.fillWidth: true
                        text: qsTr("Remove stray subtitle lines")
                        checked: settingsService ? settingsService.filterSubtitlePhrases : true
                        onToggled: if (settingsService) settingsService.filterSubtitlePhrases = checked
                        ToolTip.visible: hovered
                        ToolTip.delay: 600
                        ToolTip.text: qsTr("Drops lines such as “Thanks for watching” when they appear alone at the very start or end. Turn off if you dictate such phrases on purpose.")
                    }

                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 12
                    rowSpacing: 10
                    Label { color: pal.textMuted; text: qsTr("Silence auto-stop") }
                    Picker {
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
                    Picker {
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

                Toggle {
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
                    id: exportHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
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
                    Picker {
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
                    Picker {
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
                        KeyButton {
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
                    objectName: "hotkeysHeading"
                    id: hotkeysHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Hotkeys")
                }

                Toggle {
                    text: qsTr("Global hotkeys (work while other windows have focus)")
                    checked: settingsService ? settingsService.hotkeysEnabled : true
                    onToggled: if (settingsService) settingsService.hotkeysEnabled = checked
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    visible: root.isMacOS
                    spacing: 8

                    Toggle {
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

                    ShortcutField {
                        objectName: "macosFallbackShortcut"
                        Layout.fillWidth: true
                        placeholder: "cmd+shift+d"
                        combo: settingsService
                               ? settingsService.macosFallbackHotkey : "cmd+shift+d"
                        others: root.macShortcutList("toggle")
                        onComboEdited: value => {
                            if (settingsService) settingsService.macosFallbackHotkey = value
                        }
                    }

                    Label { text: qsTr("Record with the other proofreading choice") }
                    ShortcutField {
                        Layout.fillWidth: true
                        placeholder: "cmd+alt+shift+d"
                        combo: settingsService ? settingsService.macosAltHotkey : "cmd+alt+shift+d"
                        others: root.macShortcutList("alt")
                        onComboEdited: value => {
                            if (settingsService) settingsService.macosAltHotkey = value
                        }
                    }

                    Label { text: qsTr("Switch dictation language") }
                    ShortcutField {
                        Layout.fillWidth: true
                        placeholder: "ctrl+alt+shift+l"
                        combo: settingsService ? settingsService.macosLanguageHotkey
                                               : "ctrl+alt+shift+l"
                        others: root.macShortcutList("language")
                        onComboEdited: value => {
                            if (settingsService) settingsService.macosLanguageHotkey = value
                        }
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
                    ShortcutField {
                        objectName: "toggleShortcut"
                        Layout.fillWidth: true
                        placeholder: "ctrl+alt+d"
                        combo: settingsService ? settingsService.hotkeyToggle : "ctrl+alt+d"
                        others: root.linuxShortcutList("toggle")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyToggle = value
                        }
                    }
                    Label { color: pal.textMuted; text: qsTr("Record with the other proofreading choice") }
                    ShortcutField {
                        Layout.fillWidth: true
                        placeholder: "ctrl+alt+shift+d"
                        combo: settingsService ? settingsService.hotkeyToggleAlt : "ctrl+alt+shift+d"
                        others: root.linuxShortcutList("alt")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyToggleAlt = value
                        }
                    }

                    Label { visible: root.isLinux; color: pal.textMuted; text: qsTr("Push-to-talk") }
                    ShortcutField {
                        visible: root.isLinux
                        Layout.fillWidth: true
                        placeholder: "ctrl+shift+space"
                        combo: settingsService ? settingsService.hotkeyPtt : "ctrl+shift+space"
                        others: root.linuxShortcutList("ptt")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyPtt = value
                        }
                    }
                    Label { color: pal.textMuted; text: qsTr("Switch dictation language") }
                    ShortcutField {
                        Layout.fillWidth: true
                        placeholder: "ctrl+alt+shift+l"
                        combo: settingsService ? settingsService.hotkeyLanguage : "ctrl+alt+shift+l"
                        others: root.linuxShortcutList("language")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyLanguage = value
                        }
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

                // Optional action on every platform: say how the selected text
                // in another app should change, and Viska rewrites it.
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Label { color: pal.textMuted; text: qsTr("Rewrite selection") }
                    ShortcutField {
                        objectName: "commandShortcut"
                        Layout.fillWidth: true
                        clearable: true
                        emptyText: qsTr("No shortcut")
                        placeholder: root.isMacOS ? "cmd+alt+shift+r" : "ctrl+alt+shift+r"
                        combo: settingsService ? settingsService.hotkeyCommand : ""
                        others: root.isMacOS ? root.macShortcutList("command")
                                             : root.linuxShortcutList("command")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyCommand = value
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: root.isLinux
                              ? qsTr("Select text in another app, press the shortcut and say what to do, for example “make it shorter” or “more polite”, then press it again. The model chosen under Proofreading rewrites the text and Viska pastes it over the selection. On Wayland this needs wl-clipboard. You can also start it from the tray menu or with “viska --command”.")
                              : qsTr("Select text in another app, press the shortcut and say what to do, for example “make it shorter” or “more polite”, then press it again. The model chosen under Proofreading rewrites the text and Viska pastes it over the selection. You can also start it from the tray menu or with “viska --command”.")
                    }
                }

                // Optional action on every platform: record, then write the
                // text in another language.
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6

                    Label { color: pal.textMuted; text: qsTr("Dictate and translate") }
                    ShortcutField {
                        objectName: "translateShortcut"
                        Layout.fillWidth: true
                        clearable: true
                        emptyText: qsTr("No shortcut")
                        placeholder: root.isMacOS ? "cmd+alt+shift+t" : "ctrl+alt+shift+t"
                        combo: settingsService ? settingsService.hotkeyTranslate : ""
                        others: root.isMacOS ? root.macShortcutList("translate")
                                             : root.linuxShortcutList("translate")
                        onComboEdited: value => {
                            if (settingsService) settingsService.hotkeyTranslate = value
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Label { color: pal.textMuted; text: qsTr("Translate to") }
                        Picker {
                            id: translateToBox
                            objectName: "translateToBox"
                            Layout.preferredWidth: 220
                            textRole: "name"
                            valueRole: "code"
                            model: root.translationLanguages()
                            Accessible.name: qsTr("Translate to")
                            function syncFromSettings() {
                                var index = indexOfValue(settingsService
                                                         ? settingsService.translateTo : "en")
                                currentIndex = index >= 0 ? index : 0
                            }
                            Component.onCompleted: syncFromSettings()
                            onModelChanged: syncFromSettings()
                            onActivated: if (settingsService)
                                settingsService.translateTo = currentValue
                            Connections {
                                target: settingsService
                                function onTranslateToChanged() { translateToBox.syncFromSettings() }
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("Speak in your own language and Viska writes the text in the language chosen here. Translation is done by the model selected under Proofreading and replaces proofreading for that recording. You can also start it from the tray menu or with “viska --translate”.")
                    }
                }

                Toggle {
                    Layout.fillWidth: true
                    visible: root.isWindows
                    text: qsTr("Double-press Ctrl to dictate")
                    checked: settingsService ? settingsService.windowsDoubleTapEnabled === true : false
                    onToggled: {
                        if (checked && settingsService && !settingsService.windowsDoubleTapEnabled) {
                            checked = false
                            windowsHookConsent.ownerWindow = settingsDialog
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
                    Toggle {
                        id: settingsEvdevSwitch
                        text: qsTr("Double-tap to dictate")
                        checked: settingsService ? settingsService.evdevEnabled : false
                        onToggled: {
                            if (checked && settingsService && !settingsService.evdevEnabled) {
                                checked = false
                                evdevConsent.ownerWindow = settingsDialog
                                evdevConsent.open()
                            } else if (!checked && settingsService) {
                                settingsService.evdevEnabled = false
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Label { color: pal.textMuted; text: qsTr("Key") }
                        Picker {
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
                    id: accelerationHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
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
                    Picker {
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
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Proofreading")
                }

                Toggle {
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
                    Picker {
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
                    Picker {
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
                    InputField {
                        Layout.fillWidth: true
                        placeholderText: qsTr("gemma4:e4b (recommended)")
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
                    Picker {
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
                        InputField {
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
                        KeyButton {
                            id: fetchModelsButton
                            visible: cloudProviderBox.currentValue === "ollama-cloud"
                            text: qsTr("Choose…")
                            property var names: []
                            onClicked: {
                                if (typeof proofreadController !== "undefined" && proofreadController)
                                    proofreadController.fetchCloudModels(cloudProviderBox.currentValue)
                            }
                            ActionMenu {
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

                    Label {
                        visible: cloudProviderBox.currentValue === "openrouter"
                        color: pal.textMuted
                        text: qsTr("Provider")
                    }
                    InputField {
                        id: openRouterProviderField
                        objectName: "openRouterProviderField"
                        visible: cloudProviderBox.currentValue === "openrouter"
                        Layout.fillWidth: true
                        placeholderText: qsTr("Any provider with zero data retention")
                        text: settingsService ? settingsService.proofreadOpenRouterProvider : ""
                        onEditingFinished: {
                            if (!settingsService)
                                return
                            settingsService.proofreadOpenRouterProvider = text
                            text = settingsService.proofreadOpenRouterProvider
                        }
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }
                    Item {
                        visible: cloudProviderBox.currentValue === "openrouter" && parent.columns > 1
                        implicitWidth: 1
                    }
                    Label {
                        visible: cloudProviderBox.currentValue === "openrouter"
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("Fix one provider for steady response times, for example river (Finland and Iceland) or nebius (the Netherlands). Both keep no copy of your text.")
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
                                    ? settingsService.proofreadLocalModel : "gemma4:e4b"
                            where = qsTr("locally with Ollama (%1)").arg(localModel)
                        } else {
                            var cloudModel = cloudModelField.text.length > 0
                                    ? cloudModelField.text : cloudProviderBox.defaultModel()
                            where = qsTr("by %1 (%2)").arg(cloudProviderBox.currentText).arg(cloudModel)
                        }
                        var zdr = proofreadTargetBox.currentValue !== "cloud" || cloudWithoutZdr ? ""
                                  : cloudProviderBox.currentValue === "openrouter"
                                    ? " " + qsTr("Viska only lets OpenRouter use providers that keep no copy of your text.")
                                    : " " + qsTr("Ollama does not log or train on your text.")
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
                    KeyButton {
                        text: qsTr("Configure API keys")
                        onClicked: {
                            cloudDialog.ownerWindow = settingsDialog
                            cloudDialog.open()
                        }
                    }
                }

                Label {
                    objectName: "proofreadGuideLink"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    textFormat: Text.RichText
                    color: pal.textMuted
                    linkColor: pal.accent
                    // The URL is translatable so each language opens its own page.
                    text: qsTr("New to cloud proofreading? <a href=\"%1\">Read the guide</a> to accounts, API keys, costs and the models we recommend.")
                          .arg(qsTr("https://getviska.app/proofreading/"))
                    onLinkActivated: function(link) { Qt.openUrlExternally(link) }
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
                    KeyButton {
                        visible: settingsService && settingsService.proofreadCustomPrompt.length > 0
                        text: qsTr("Reset to bundled prompt")
                        onClicked: {
                            if (settingsService) settingsService.proofreadCustomPrompt = ""
                            settingsDialog.syncProofreadPromptEditor()
                        }
                    }
                }

                Label {
                    objectName: "appModesHeading"
                    Layout.topMargin: 4
                    font.bold: true
                    color: pal.text
                    text: qsTr("App modes")
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -8
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Proofread differently depending on the app you dictate in. Viska looks at which app is active when you start recording. Chat, Email and Notes adjust the Intuitive level; No proofreading and Own prompt work with every level.")
                }

                Label {
                    Layout.fillWidth: true
                    visible: root.dictation !== null && !root.dictation.appModesSupported
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.warning
                    text: qsTr("Viska can't see which app is active in this desktop session, so app modes are not used here.")
                }

                ColumnLayout {
                    objectName: "appModeList"
                    Layout.fillWidth: true
                    spacing: 6

                    Repeater {
                        model: settingsService ? settingsService.appModes : []
                        delegate: ColumnLayout {
                            id: appModeRow
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                InputField {
                                    id: appField
                                    Layout.fillWidth: true
                                    placeholderText: qsTr("App")
                                    Accessible.name: qsTr("App name or ID")
                                    text: appModeRow.modelData.app
                                    onEditingFinished: if (settingsService && text.trim().length > 0
                                                           && text !== appModeRow.modelData.app)
                                        settingsService.setAppModeApp(appModeRow.index, text)
                                    WheelHandler {
                                        target: null
                                        onWheel: event => {
                                            root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                            event.accepted = true
                                        }
                                    }
                                }
                                Picker {
                                    id: styleBox
                                    Layout.preferredWidth: 200
                                    textRole: "name"
                                    valueRole: "code"
                                    model: [
                                        { code: "chat", name: qsTr("Chat") },
                                        { code: "email", name: qsTr("Email") },
                                        { code: "notes", name: qsTr("Notes") },
                                        { code: "off", name: qsTr("No proofreading") },
                                        { code: "custom", name: qsTr("Own prompt") }
                                    ]
                                    Accessible.name: qsTr("Style for %1").arg(appField.text)
                                    Component.onCompleted: currentIndex = Math.max(
                                                               0, indexOfValue(appModeRow.modelData.style))
                                    onActivated: if (settingsService)
                                        settingsService.setAppModeStyle(appModeRow.index, currentValue)
                                }
                                KeyButton {
                                    text: qsTr("Remove")
                                    Accessible.description: appField.text
                                    onClicked: if (settingsService)
                                        settingsService.removeAppMode(appModeRow.index)
                                }
                            }

                            TextArea {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 90
                                visible: appModeRow.modelData.style === "custom"
                                wrapMode: TextEdit.Wrap
                                font.pixelSize: 12
                                placeholderText: qsTr("Your proofreading prompt for this app")
                                Accessible.name: qsTr("Your proofreading prompt for this app")
                                text: appModeRow.modelData.prompt
                                onEditingFinished: if (settingsService
                                                       && text !== appModeRow.modelData.prompt)
                                    settingsService.setAppModePrompt(appModeRow.index, text)
                            }
                        }
                    }

                    Label {
                        Layout.fillWidth: true
                        visible: root.dictation !== null && root.dictation.lastAppId.length > 0
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: root.dictation ? qsTr("Last app you dictated in: %1").arg(root.dictation.lastAppId) : ""
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        KeyButton {
                            objectName: "addLastAppButton"
                            visible: root.dictation !== null && root.dictation.lastAppId.length > 0
                            text: root.dictation ? qsTr("Add “%1”").arg(root.dictation.lastAppId) : ""
                            onClicked: if (settingsService)
                                settingsService.addAppMode(root.dictation.lastAppId)
                        }
                        InputField {
                            id: newAppField
                            objectName: "newAppField"
                            Layout.fillWidth: true
                            placeholderText: qsTr("App name, for example slack")
                            Accessible.name: qsTr("App name or ID")
                            onAccepted: addAppButton.clicked()
                        }
                        KeyButton {
                            id: addAppButton
                            text: qsTr("Add app")
                            enabled: newAppField.text.trim().length > 0
                            onClicked: if (settingsService && settingsService.addAppMode(newAppField.text))
                                newAppField.text = ""
                        }
                    }
                }

                Label {
                    id: wordsHeading
                    objectName: "wordsHeading"
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Words and punctuation")
                }

                Label {
                    font.bold: true
                    color: pal.text
                    text: qsTr("Replacements")
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -8
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Words Viska should always write your way, for example names and product terms. Applied to every dictation.")
                }

                ColumnLayout {
                    objectName: "replacementList"
                    Layout.fillWidth: true
                    spacing: 6

                    Repeater {
                        id: replacementRepeater
                        objectName: "replacementRepeater"
                        model: replacementRows
                        delegate: RowLayout {
                            id: replacementRow
                            Layout.fillWidth: true
                            spacing: 8
                            function focusSource() { sourceField.forceActiveFocus() }

                            InputField {
                                id: sourceField
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                placeholderText: qsTr("Heard as")
                                Accessible.name: qsTr("Heard as")
                                text: model.source
                                onEditingFinished: settingsDialog.commitReplacement(
                                                       index, text, targetField.text)
                                WheelHandler {
                                    target: null
                                    onWheel: event => {
                                        root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                        event.accepted = true
                                    }
                                }
                            }
                            Label {
                                color: pal.textMuted
                                text: "→"
                                Accessible.ignored: true
                            }
                            InputField {
                                id: targetField
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                placeholderText: qsTr("Write as")
                                Accessible.name: qsTr("Write as")
                                text: model.target
                                onEditingFinished: settingsDialog.commitReplacement(
                                                       index, sourceField.text, text)
                                WheelHandler {
                                    target: null
                                    onWheel: event => {
                                        root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                        event.accepted = true
                                    }
                                }
                            }
                            KeyButton {
                                text: qsTr("Remove")
                                Accessible.description: sourceField.text
                                onClicked: settingsDialog.removeReplacementRow(index)
                            }
                        }
                    }

                    KeyButton {
                        objectName: "addReplacementButton"
                        text: qsTr("Add replacement")
                        onClicked: settingsDialog.addReplacementRow()
                    }
                }

                Label {
                    Layout.topMargin: 4
                    font.bold: true
                    color: pal.text
                    text: qsTr("Names and terms")
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 112
                    radius: 6
                    color: pal.surface
                    border.color: vocabularyArea.activeFocus ? pal.accent : pal.border

                    Flickable {
                        id: vocabularyFlick
                        anchors.fill: parent
                        anchors.margins: 2
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        flickableDirection: Flickable.VerticalFlick
                        contentWidth: width
                        contentHeight: Math.max(height, vocabularyArea.contentHeight + 8)
                        ScrollBar.vertical: ViskaScrollBar {
                            policy: vocabularyFlick.contentHeight > vocabularyFlick.height + 1
                                    ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                        }
                        TextArea {
                            id: vocabularyArea
                            objectName: "vocabularyArea"
                            width: Math.max(0, vocabularyFlick.width - 20)
                            height: Math.max(vocabularyFlick.height, contentHeight + 8)
                            wrapMode: TextArea.Wrap
                            cursorVisible: activeFocus
                            selectByMouse: true
                            background: null
                            Accessible.name: qsTr("Names and terms")
                            text: settingsService ? settingsService.vocabularyText : ""
                            onEditingFinished: if (settingsService)
                                settingsService.vocabularyText = text
                            onCursorRectangleChanged: {
                                var y = cursorRectangle.y
                                if (y < vocabularyFlick.contentY)
                                    vocabularyFlick.contentY = y
                                else if (y + cursorRectangle.height
                                         > vocabularyFlick.contentY + vocabularyFlick.height)
                                    vocabularyFlick.contentY = y + cursorRectangle.height
                                                               - vocabularyFlick.height
                            }
                            WheelHandler {
                                target: null
                                onWheel: event => {
                                    settingsDialog.scrollInnerThenSettings(
                                        vocabularyFlick, event.pixelDelta, event.angleDelta)
                                    event.accepted = true
                                }
                            }
                        }
                    }
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -6
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("One per line. Viska gives these to the speech model and the proofreader so that they are spelled right more often.")
                }

                Label {
                    objectName: "vocabularyUnsupportedNote"
                    Layout.fillWidth: true
                    Layout.topMargin: -4
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.warning
                    readonly property var names:
                        (typeof modelsController !== "undefined" && modelsController)
                        ? modelsController.vocabularyUnsupported : []
                    visible: names.length > 0
                    text: qsTr("Cohere Transcribe 2 transcribes %1 without this list; proofreading still uses it.")
                          .arg(names.join(", "))
                }

                Label {
                    Layout.fillWidth: true
                    visible: settingsService !== null && settingsService.engine === "remote-host"
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.warning
                    text: qsTr("With a Remote GPU, the host's speech model does not get this list yet. Replacements still apply.")
                }

                Toggle {
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                    text: qsTr("Spoken punctuation")
                    checked: settingsService ? settingsService.spokenPunctuation : false
                    onToggled: if (settingsService) settingsService.spokenPunctuation = checked
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -8
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Say “new line”, “new paragraph”, “question mark”, “exclamation mark”, “comma”, “colon” or “semicolon”. “Period” counts at the end of what you say or before a new line. Intuitive proofreading already understands these; this switch makes them work without proofreading.")
                }

                Toggle {
                    objectName: "voiceSubmitSwitch"
                    Layout.fillWidth: true
                    text: qsTr("Say “send” to press Enter")
                    checked: settingsService ? settingsService.voiceSubmit : false
                    onToggled: if (settingsService) settingsService.voiceSubmit = checked
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -8
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("End a dictation with “send” (or “skicka” in Swedish) and Viska types the text and then presses Enter, for example to send a chat message. Only when the text is typed into another app.")
                }

                Toggle {
                    Layout.fillWidth: true
                    visible: settingsService !== null && settingsService.pauseMediaSupported
                    text: qsTr("Pause music and video while recording")
                    checked: settingsService ? settingsService.pauseMedia : false
                    onToggled: if (settingsService) settingsService.pauseMedia = checked
                }

                Label {
                    Layout.fillWidth: true
                    Layout.topMargin: -8
                    visible: settingsService !== null && settingsService.pauseMediaSupported
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Players that were playing are paused when you start dictating and resume when you stop.")
                }

                ToolButton {
                    objectName: "wordsAdvancedToggle"
                    text: (settingsDialog.wordsAdvancedExpanded ? "▾ " : "▸ ") + qsTr("Advanced")
                    Accessible.name: qsTr("Advanced")
                    onClicked: settingsDialog.wordsAdvancedExpanded
                               = !settingsDialog.wordsAdvancedExpanded
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: -6
                    visible: settingsDialog.wordsAdvancedExpanded
                    spacing: 6

                    Label {
                        color: pal.textMuted
                        text: qsTr("Run a command on the text")
                    }
                    InputField {
                        objectName: "postCommandField"
                        Layout.fillWidth: true
                        font.family: "monospace"
                        placeholderText: qsTr("for example: tr a-z A-Z")
                        Accessible.name: qsTr("Run a command on the text")
                        text: settingsService ? settingsService.postCommand : ""
                        onEditingFinished: if (settingsService)
                            settingsService.postCommand = text
                        WheelHandler {
                            target: null
                            onWheel: event => {
                                root.scrollSettingsBy(event.pixelDelta, event.angleDelta)
                                event.accepted = true
                            }
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 12
                        color: pal.textMuted
                        text: qsTr("For advanced users. The finished text is sent to this shell command, and what it prints replaces the text. If it fails or takes more than five seconds, the text is delivered unchanged.")
                    }
                }

                Label {
                    id: setupHeading
                    font.pixelSize: 17
                    Layout.topMargin: 7
                    font.bold: true
                    color: pal.accent
                    text: qsTr("Setup & statistics")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 560 ? 1 : 2
                    columnSpacing: 10
                    rowSpacing: 8

                    KeyButton {
                        Layout.fillWidth: true
                        text: qsTr("Test microphone")
                        onClicked: {
                            if (typeof micTester !== "undefined" && micTester) micTester.refresh()
                            micDialog.ownerWindow = settingsDialog
                            micDialog.open()
                        }
                    }
                    KeyButton {
                        Layout.fillWidth: true
                        text: qsTr("System-wide dictation")
                        onClicked: {
                            systemDialog.ownerWindow = settingsDialog
                            systemDialog.open()
                        }
                    }
                    KeyButton {
                        Layout.fillWidth: true
                        text: qsTr("Cloud providers")
                        onClicked: {
                            cloudDialog.ownerWindow = settingsDialog
                            cloudDialog.open()
                        }
                    }
                    KeyButton {
                        Layout.fillWidth: true
                        objectName: "hostModeButton"
                        text: qsTr("Host mode – share GPU")
                        onClicked: {
                            hostDialog.ownerWindow = settingsDialog
                            hostDialog.open()
                        }
                    }
                    KeyButton {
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
                    KeyButton {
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
            function onReplacementsChanged() { settingsDialog.syncReplacements(false) }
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

    // An imported audio file either becomes text in the editor, like
    // dictation, or a meeting transcript with speakers and timestamps.
    ViskaDialog {
        id: importChoiceDialog
        objectName: "importChoiceDialog"
        width: Math.min(parent.width - 48, 500)
        title: qsTr("Import audio or video file")

        property string path: ""
        property string mode: "editor"
        readonly property var ms: root.meetingServiceOrNull()
        readonly property bool meetingAvailable: ms !== null && ms.busy !== true
        readonly property string fileName: {
            var text = String(path)
            try { text = decodeURIComponent(text) } catch (e) {}
            return text.slice(Math.max(text.lastIndexOf("/"), text.lastIndexOf("\\")) + 1)
        }

        function openFor(selected) {
            path = String(selected)
            mode = root.lastImportMode === "meeting" && meetingAvailable ? "meeting" : "editor"
            importLanguageBox.reload()
            open()
        }

        function proceed() {
            var chosenPath = path
            var chosenMode = mode
            root.lastImportMode = chosenMode
            close()
            if (chosenMode === "meeting")
                root.startMeeting(chosenPath, importIdentifySpeakers.checked,
                                  root.meetingLanguage, root)
            else if (root.dictation) {
                root.meetingPage = false
                var language = importLanguageBox.currentValue || ""
                if (language.length > 0 && typeof root.dictation.transcribeAudioFileIn === "function")
                    root.dictation.transcribeAudioFileIn(chosenPath, language)
                else
                    root.dictation.transcribeAudioFile(chosenPath)
            }
        }

        onOpened: importContinueButton.forceActiveFocus()

        ColumnLayout {
            width: parent.width
            spacing: 12

            Label {
                Layout.fillWidth: true
                text: importChoiceDialog.fileName
                font.weight: Font.DemiBold
                color: pal.text
                elide: Text.ElideMiddle
            }
            Label {
                Layout.fillWidth: true
                text: qsTr("What should Viska make of it?")
                color: pal.textMuted
                wrapMode: Text.WordWrap
            }

            ChoiceCard {
                objectName: "importAsTextCard"
                Layout.fillWidth: true
                title: qsTr("Insert text in the editor")
                detail: qsTr("The words as one text at the cursor, just like dictation.")
                checked: importChoiceDialog.mode === "editor"
                onChosen: importChoiceDialog.mode = "editor"
            }
            ChoiceCard {
                objectName: "importAsMeetingCard"
                Layout.fillWidth: true
                title: qsTr("Create a meeting transcript")
                detail: importChoiceDialog.meetingAvailable
                        ? qsTr("For meetings and interviews: who said what, with timestamps. Opens in its own window.")
                        : qsTr("A meeting transcript is already being made. Wait until it is done.")
                checked: importChoiceDialog.mode === "meeting"
                enabled: importChoiceDialog.meetingAvailable
                opacity: enabled ? 1.0 : 0.55
                onChosen: importChoiceDialog.mode = "meeting"
            }

            GridLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 44
                columns: 2
                columnSpacing: 12
                rowSpacing: 8

                Label { text: qsTr("Language"); color: pal.textMuted }
                Picker {
                    id: importLanguageBox
                    objectName: "importLanguageBox"
                    Layout.fillWidth: true
                    textRole: "label"
                    valueRole: "code"
                    // The file's own language, so a Swedish setting does not transcribe
                    // an English clip. "" follows the dictation language.
                    function reload() {
                        var d = root.dictation
                        var ms = importChoiceDialog.ms
                        model = d && typeof d.importLanguageOptions === "function"
                                ? d.importLanguageOptions()
                                : (ms ? ms.languageOptions() : [])
                        currentIndex = Math.max(0, indexOfValue(root.meetingLanguage))
                    }
                    onActivated: root.meetingLanguage = currentValue
                }
                CheckBox {
                    id: importIdentifySpeakers
                    objectName: "importIdentifySpeakers"
                    visible: importChoiceDialog.mode === "meeting"
                    Layout.columnSpan: 2
                    Layout.leftMargin: -6
                    text: qsTr("Tell speakers apart")
                    checked: true
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 6
                spacing: 8
                Item { Layout.fillWidth: true }
                KeyButton {
                    text: qsTr("Cancel")
                    onClicked: importChoiceDialog.close()
                }
                KeyButton {
                    id: importContinueButton
                    objectName: "importContinueButton"
                    text: importChoiceDialog.mode === "meeting"
                          ? qsTr("Create transcript") : qsTr("Insert text")
                    highlighted: true
                    onClicked: importChoiceDialog.proceed()
                    Keys.onReturnPressed: importChoiceDialog.proceed()
                    Keys.onEnterPressed: importChoiceDialog.proceed()
                }
            }
        }
    }

    // A new meeting transcript replaces the current one; ask before an
    // unsaved transcript is thrown away.
    ViskaDialog {
        id: meetingReplaceDialog
        objectName: "meetingReplaceDialog"
        width: Math.min(parent.width - 48, 440)
        title: qsTr("Replace the transcript?")
        property var proceed: null

        ColumnLayout {
            width: parent.width
            spacing: 16
            Label {
                Layout.fillWidth: true
                text: qsTr("The current meeting transcript has not been saved. A new transcript replaces it.")
                color: pal.text
                wrapMode: Text.WordWrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Item { Layout.fillWidth: true }
                KeyButton {
                    text: qsTr("Keep it")
                    onClicked: {
                        meetingReplaceDialog.proceed = null
                        meetingReplaceDialog.close()
                    }
                }
                KeyButton {
                    text: qsTr("Replace")
                    highlighted: true
                    onClicked: {
                        var action = meetingReplaceDialog.proceed
                        meetingReplaceDialog.proceed = null
                        meetingReplaceDialog.close()
                        if (action)
                            action()
                    }
                }
            }
        }
    }

    // Dropping an audio file on the window offers the same choice as Import.
    DropArea {
        id: audioDropArea
        objectName: "audioDropArea"
        anchors.fill: parent
        z: 1000
        property bool acceptable: false
        onEntered: drag => {
            acceptable = root.dictation !== null && !root.listening && !root.transcribing
                && drag.hasUrls && drag.urls.length === 1 && root.isAudioFileUrl(drag.urls[0])
            drag.accepted = acceptable
        }
        onExited: acceptable = false
        onDropped: drop => {
            var ok = acceptable
            acceptable = false
            if (!ok)
                return
            drop.acceptProposedAction()
            importChoiceDialog.openFor(drop.urls[0])
        }

        Rectangle {
            anchors.fill: parent
            anchors.margins: 10
            radius: 14
            visible: audioDropArea.containsDrag && audioDropArea.acceptable
            color: {
                var accent = Qt.color(pal.accent)
                return Qt.rgba(accent.r, accent.g, accent.b, 0.10)
            }
            border.width: 2
            border.color: pal.accent
            Label {
                anchors.centerIn: parent
                text: qsTr("Drop to import the file")
                font.pixelSize: 16
                font.weight: Font.DemiBold
                color: pal.text
            }
        }
    }

    // Keep the meeting service and its document alive across workspace switches.
    Item {
        id: meetingDialog
        objectName: "meetingDialog"
        parent: meetingSlot
        anchors.fill: parent
        clip: true

        readonly property var ms: root.meetingServiceOrNull()
        readonly property string phase: ms ? ms.status : "idle"
        readonly property bool busy: ms !== null && (ms.busy === true || phase === "preparing"
                                     || phase === "transcribing" || phase === "diarizing"
                                     || phase === "cancelling")
        readonly property bool cancelling: phase === "cancelling"
        property string chosenPath: ""
        // The file the shown transcript came from; choosing a new recording
        // must not rename the document that is still on screen.
        property string documentTitle: ""

        onPhaseChanged: if (phase === "done" && ms) documentTitle = ms.fileName
        function open() {
            root.meetingPage = true
            if (ms) ms.refreshRemoteAvailability()
            meetingLanguageBox.reload()
        }

        function escapeHtml(text) {
            return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;")
                               .replace(/>/g, "&gt;").replace(/\n/g, "<br>")
        }

        function speakerColor(turn) {
            var number = parseInt(String(turn.label || "").replace(/\D+/g, ""), 10)
            if (!isFinite(number) && typeof turn.speaker === "number")
                number = turn.speaker + 1
            if (!isFinite(number) || number < 1)
                number = 1
            return root.speakerColors[(number - 1) % root.speakerColors.length]
        }

        // The transcript as a readable document: a time and speaker line,
        // then what was said, turn by turn.
        function transcriptHtml() {
            var turns = ms ? ms.turns : null
            if (!turns || turns.length === 0)
                return ""
            var muted = pal.textMuted
            var parts = []
            for (var i = 0; i < turns.length; ++i) {
                var turn = turns[i]
                var head = '<span style="color:' + muted + ';">' + escapeHtml(turn.start) + '</span>'
                if (turn.label)
                    head += '<span style="color:' + muted + ';">&nbsp;&nbsp;</span>'
                          + '<b style="color:' + speakerColor(turn) + ';">'
                          + '●&nbsp; ' + escapeHtml(turn.label) + '</b>'
                parts.push('<p style="margin-top:' + (i === 0 ? 0 : 18) + 'px; margin-bottom:4px;">'
                           + head + '</p><p style="margin-top:0px; margin-bottom:0px;">'
                           + escapeHtml(turn.text) + '</p>')
            }
            return parts.join("")
        }

        Connections {
            target: meetingDialog.ms
            function onFileChosen(path) { meetingDialog.chosenPath = path }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 20
            anchors.rightMargin: 20
            anchors.topMargin: root.compact ? 8 : 18
            spacing: root.compact ? 6 : 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Rectangle {
                    width: 43; height: 43; radius: 12
                    color: root.darkPalette ? "#4d2e23" : "#ffe7d9"
                    ControlsImpl.IconImage {
                        anchors.centerIn: parent
                        width: 23; height: 23
                        source: "icons/film.svg"
                        color: pal.accent
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    Label {
                        Layout.fillWidth: true
                        text: meetingDialog.phase === "done" && meetingDialog.documentTitle
                              ? meetingDialog.documentTitle : qsTr("Transcribe a meeting or interview")
                        font.pixelSize: root.compact ? 16 : 18
                        font.weight: Font.DemiBold
                        color: pal.text
                        elide: Text.ElideMiddle
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: meetingDialog.phase !== "done" || text !== meetingDialog.documentTitle
                        text: meetingDialog.ms && meetingDialog.ms.fileName
                              ? meetingDialog.ms.fileName : qsTr("No file chosen")
                        color: pal.textMuted
                        elide: Text.ElideMiddle
                    }
                }
                KeyButton {
                    glyph: "folder"
                    text: qsTr("Choose file…")
                    enabled: meetingDialog.ms !== null && !meetingDialog.busy
                    onClicked: meetingDialog.ms.chooseFile(root.defaultRecordingFolderUrl(),
                                                           qsTr("Choose a recording or video"))
                }
            }
            Label {
                Layout.fillWidth: true
                visible: meetingDialog.phase !== "done" && (!root.compact || !meetingDialog.busy)
                text: meetingDialog.ms && meetingDialog.ms.remoteAvailable
                      ? qsTr("Choose a recording or a video. Viska writes down what was said and who said it. Your Viska Server does the work; the sound is removed from it afterwards.")
                      : qsTr("Choose a recording or a video. Viska writes down what was said and who said it. Everything happens on this computer; the first time, about 47 MB of speaker models are downloaded.")
                color: pal.textMuted
                wrapMode: Text.WordWrap
            }

            // No speaker-count choice: measured on Riksdag voices, a given count made the
            // clustering worse (73 % against 95 % speaker accuracy detected automatically).
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Label { visible: root.width > 640; text: qsTr("Language"); color: pal.textMuted }
                Picker {
                    id: meetingLanguageBox
                    Accessible.name: qsTr("Language")
                    objectName: "meetingLanguageBox"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 100
                    Layout.maximumWidth: 220
                    textRole: "label"
                    valueRole: "code"
                    enabled: !meetingDialog.busy
                    function reload() {
                        var ms = meetingDialog.ms
                        model = ms ? ms.languageOptions() : []
                        currentIndex = Math.max(0, indexOfValue(root.meetingLanguage))
                    }
                    onActivated: root.meetingLanguage = currentValue
                    Connections {
                        target: root
                        function onMeetingLanguageChanged() {
                            meetingLanguageBox.currentIndex =
                                Math.max(0, meetingLanguageBox.indexOfValue(root.meetingLanguage))
                        }
                    }
                }
                CheckBox {
                    id: meetingIdentifySpeakers
                    objectName: "meetingIdentifySpeakers"
                    text: qsTr("Tell speakers apart")
                    checked: true
                    enabled: !meetingDialog.busy
                }
                Item { Layout.fillWidth: true }
                KeyButton {
                    objectName: "meetingTranscribeButton"
                    text: meetingDialog.phase === "done" ? qsTr("Transcribe again") : qsTr("Transcribe")
                    highlighted: true
                    visible: !meetingDialog.busy
                    enabled: meetingDialog.ms !== null && meetingDialog.chosenPath !== ""
                    onClicked: root.startMeeting(meetingDialog.chosenPath,
                                                 meetingIdentifySpeakers.checked,
                                                 root.meetingLanguage, root)
                }
                KeyButton {
                    objectName: "meetingCancelButton"
                    text: meetingDialog.cancelling ? qsTr("Cancelling…") : qsTr("Cancel")
                    visible: meetingDialog.busy
                    enabled: !meetingDialog.cancelling
                    onClicked: meetingDialog.ms.cancel()
                }
            }

            // ---- progress ----
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6
                visible: meetingDialog.busy
                ProgressBar {
                    Layout.fillWidth: true
                    from: 0; to: 1
                    indeterminate: meetingDialog.cancelling
                    value: meetingDialog.ms ? meetingDialog.ms.progress : 0
                }
                Label {
                    Layout.fillWidth: true
                    text: meetingDialog.ms ? meetingDialog.ms.statusText : ""
                    color: pal.textMuted
                    wrapMode: Text.WordWrap
                }
                Label {
                    Layout.fillWidth: true
                    visible: !meetingDialog.cancelling
                    text: qsTr("You can keep dictating meanwhile; dictation goes first.")
                    color: pal.textMuted
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            Label {
                Layout.fillWidth: true
                visible: text !== ""
                text: meetingDialog.ms && (meetingDialog.phase === "error") ? meetingDialog.ms.errorText : ""
                color: pal.danger
                wrapMode: Text.WordWrap
            }

            // ---- the transcript ----
            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 4
                spacing: 8
                visible: meetingDialog.phase === "done"
                Label {
                    Layout.fillWidth: true
                    text: !meetingDialog.ms || meetingDialog.ms.speakerCount === 0
                          ? qsTr("Transcript")
                          : meetingDialog.ms.speakerCount === 1
                            ? qsTr("Transcript · 1 speaker")
                            : qsTr("Transcript · %1 speakers").arg(meetingDialog.ms.speakerCount)
                    font.weight: Font.DemiBold
                    color: pal.text
                }
                KeyButton {
                    glyph: "copy"
                    text: qsTr("Copy")
                    onClicked: meetingDialog.ms.copyResult()
                }
                KeyButton {
                    id: meetingSaveButton
                    glyph: "save"
                    objectName: "meetingSaveButton"
                    text: qsTr("Save as…")
                    highlighted: meetingDialog.ms !== null && meetingDialog.ms.unsaved === true
                    onClicked: meetingSaveMenu.open()
                    ActionMenu {
                        id: meetingSaveMenu
                        y: meetingSaveButton.height
                        MenuItem {
                            text: qsTr("Document (.md)")
                            onTriggered: meetingDialog.ms.chooseAndSave("md")
                        }
                        MenuItem {
                            text: qsTr("Text with timestamps (.txt)")
                            onTriggered: meetingDialog.ms.chooseAndSave("txt")
                        }
                        MenuItem {
                            text: qsTr("Subtitles (.srt)")
                            onTriggered: meetingDialog.ms.chooseAndSave("srt")
                        }
                        MenuItem {
                            text: qsTr("Web subtitles (.vtt)")
                            onTriggered: meetingDialog.ms.chooseAndSave("vtt")
                        }
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                visible: text !== "" && meetingDialog.phase === "done"
                text: meetingDialog.ms && meetingDialog.ms.savedTo
                      ? qsTr("Saved: %1").arg(meetingDialog.ms.savedTo) : ""
                color: pal.success
                elide: Text.ElideMiddle
            }
            Label {
                objectName: "meetingSaveErrorLabel"
                Layout.fillWidth: true
                visible: text !== "" && meetingDialog.phase === "done"
                text: meetingDialog.ms ? meetingDialog.ms.saveError : ""
                color: pal.danger
                wrapMode: Text.WordWrap
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumHeight: 58
                visible: meetingDialog.phase === "done"
                color: pal.surface
                border.color: pal.border
                radius: 12
                ScrollView {
                    id: meetingTranscriptScroll
                    contentWidth: availableWidth
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    anchors.fill: parent
                    anchors.margins: 1
                    ScrollBar.vertical: ViskaScrollBar {
                        parent: meetingTranscriptScroll
                        x: meetingTranscriptScroll.mirrored ? 0
                           : meetingTranscriptScroll.width - width
                        y: meetingTranscriptScroll.topPadding
                        height: meetingTranscriptScroll.availableHeight
                        visible: size < 0.99  // a pixel of padding must not show a full bar
                    }
                    TextArea {
                        objectName: "meetingTranscript"
                        readonly property string html: meetingDialog.transcriptHtml()
                        readOnly: true
                        selectByMouse: true
                        wrapMode: TextEdit.Wrap
                        textFormat: html ? TextEdit.RichText : TextEdit.PlainText
                        text: html ? html : (meetingDialog.ms ? meetingDialog.ms.resultText : "")
                        font.pixelSize: 15
                        color: pal.text
                        selectedTextColor: pal.selectionText
                        selectionColor: pal.accent
                        leftPadding: 20
                        rightPadding: 20
                        topPadding: 16
                        bottomPadding: 16
                        background: null
                    }
                }
            }
            Item {
                Layout.fillHeight: true
                visible: meetingDialog.phase !== "done"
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
                failed: row.failed, dependencyHint: row.dependencyHint,
                vocabulary: row.vocabulary !== false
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

        readonly property bool compactLayout: height < 515

        // Local building blocks. Soft surfaces, quiet pills and a single
        // small status dot keep this window in the same visual family as
        // Settings. Green is reserved for a verified, working accelerator.
        component ModelsCard: Rectangle {
            radius: 10
            color: pal.surface
            border.width: 1
            border.color: pal.border
        }

        component ModelsPill: Rectangle {
            id: pill
            property string text: ""
            property bool accented: false
            readonly property color accentTint: {
                var accent = Qt.color(pal.accent)
                return Qt.tint(pal.surface, Qt.rgba(accent.r, accent.g, accent.b, 0.14))
            }
            implicitWidth: pillLabel.implicitWidth + 16
            implicitHeight: pillLabel.implicitHeight + 4
            radius: height / 2
            color: accented ? accentTint : root.plate
            Label {
                id: pillLabel
                anchors.centerIn: parent
                font.pixelSize: 11
                font.weight: Font.Medium
                color: pill.accented ? pal.accent : pal.textMuted
                text: pill.text
            }
        }

        component ModelsStatusDot: Rectangle {
            width: 8
            height: 8
            radius: 4
            color: pal.success
            Accessible.ignored: true
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 20
            anchors.rightMargin: 20
            anchors.topMargin: modelsDialog.compactLayout ? 8 : 18
            anchors.bottomMargin: 16
            spacing: modelsDialog.compactLayout ? 8 : 10

            RowLayout {
                Layout.fillWidth: true
                visible: !modelsDialog.compactLayout
                spacing: 8
                Image {
                    source: "icons/anslag.svg"
                    sourceSize: Qt.size(54, 46)
                    Layout.preferredWidth: 27
                    Layout.preferredHeight: 23
                }
                Label {
                    Layout.fillWidth: true
                    text: modelsDialog.title
                    color: pal.text
                    font.pixelSize: 21
                    font.bold: true
                    elide: Text.ElideRight
                }
            }

            ModelsCard {
                Layout.fillWidth: true
                visible: !root.isMacOS
                implicitHeight: nvidiaSetupColumn.implicitHeight + 24

                ColumnLayout {
                    id: nvidiaSetupColumn
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Rectangle {
                            width: 8; height: 8; radius: 4
                            color: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                                   ? pal.success
                                   : modelsDialog.accelerationNeedsAction
                                     ? pal.warning : pal.textMuted
                            Accessible.ignored: true
                        }
                        Label {
                            Layout.fillWidth: true
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                            color: pal.text
                            elide: Text.ElideRight
                            text: modelsDialog.mc && modelsDialog.mc.acceleratorProfile === "vulkan"
                                  ? qsTr("Vulkan acceleration") : qsTr("NVIDIA acceleration")
                        }
                        KeyButton {
                            id: accelerationToggle
                            flat: true
                            quiet: true
                            font.pixelSize: 15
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
                        color: pal.textMuted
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

                        Rectangle {
                            Layout.fillWidth: true
                            visible: modelsDialog.mc
                                     && modelsDialog.mc.acceleratorProfile === "nvidia-cuda"
                                     && modelsDialog.mc.nvidiaSetupAvailable
                                     && !modelsDialog.mc.nvidiaReady
                            implicitHeight: setupCommandLabel.implicitHeight + 16
                            radius: 8
                            color: root.plate
                            Label {
                                id: setupCommandLabel
                                anchors.fill: parent
                                anchors.margins: 8
                                wrapMode: Text.WrapAnywhere
                                text: modelsDialog.mc ? modelsDialog.mc.nvidiaSetupCommand : ""
                                font.family: "monospace"
                                font.pixelSize: 12
                                color: pal.text
                            }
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
                            KeyButton {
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
                            KeyButton {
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

            RowLayout {
                Layout.fillWidth: true
                visible: root.isMacOS
                spacing: 8
                Rectangle {
                    visible: modelsDialog.mc && modelsDialog.mc.acceleratorState === "active"
                    width: 8; height: 8; radius: 4
                    color: pal.success
                    Accessible.ignored: true
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: modelsDialog.mc ? modelsDialog.mc.gpuSummary : ""
                }
            }

            // Active models: always-visible summary of which model dictates
            // each rotation language; the per-language controls fold out.
            ModelsCard {
                Layout.fillWidth: true
                objectName: "activeModelsCard"
                implicitHeight: activeModelsColumn.implicitHeight + 24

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
                            font.pixelSize: 16
                            color: pal.accent
                        }
                        KeyButton {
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
                                font.weight: Font.DemiBold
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
                            ModelsPill {
                                visible: modelData.automatic && modelData.model.length > 0
                                text: qsTr("chosen automatically")
                            }
                            ModelsPill {
                                visible: modelData.host === true
                                text: qsTr("on the host")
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
                            KeyButton {
                                text: qsTr("Add to rotation")
                                onClicked: if (settingsService)
                                    settingsService.setLanguageFavorite(modelData.code, true)
                            }
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: modelsDialog.activeModelsExpanded
                        spacing: 8

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: 1
                            color: pal.border
                        }

                        // Wraps in narrow windows instead of running out of room.
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            Picker {
                                id: configLanguageBox
                                width: 190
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
                            Toggle {
                                id: rotationCheck
                                height: configLanguageBox.height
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
                                    // A click replaces the binding; restore it so the toggle
                                    // follows the language picked in the list.
                                    checked = Qt.binding(function() { return rotationCheck.favorite })
                                }
                            }
                            KeyButton {
                                text: "↑"
                                Accessible.name: qsTr("Move language earlier")
                                onClicked: if (settingsService) {
                                    var favorites = settingsService.languageFavorites
                                    var index = favorites.indexOf(modelsDialog.selectedConfigLanguage)
                                    settingsService.moveLanguageFavorite(modelsDialog.selectedConfigLanguage,
                                                                         index - 1)
                                }
                            }
                            KeyButton {
                                text: "↓"
                                Accessible.name: qsTr("Move language later")
                                onClicked: if (settingsService) {
                                    var favorites = settingsService.languageFavorites
                                    var index = favorites.indexOf(modelsDialog.selectedConfigLanguage)
                                    settingsService.moveLanguageFavorite(modelsDialog.selectedConfigLanguage,
                                                                         index + 1)
                                }
                            }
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
                            spacing: 10
                            visible: !(typeof languageController !== "undefined" && languageController
                                       && languageController.usesHost)
                            Label { color: pal.textMuted; text: qsTr("Preferred model") }
                            Picker {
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
                            font.pixelSize: 12
                            color: pal.textMuted
                            text: qsTr("Automatic uses any installed compatible model. One multilingual model can serve several languages without separate assignments.")
                        }
                    }
                }
            }

            GridLayout {
                id: modelFilters
                Layout.fillWidth: true
                readonly property bool narrow: width < 480
                columns: narrow ? 2 : 4
                columnSpacing: 8
                rowSpacing: 8
                InputField {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 100
                    Layout.columnSpan: modelFilters.narrow ? 2 : 1
                    placeholderText: qsTr("Search models")
                    text: modelsDialog.modelSearch
                    onTextEdited: modelsDialog.modelSearch = text
                }
                Picker {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 110
                    Layout.preferredWidth: 145
                    Layout.maximumWidth: modelFilters.narrow ? 100000 : 170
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
                Picker {
                    // Engine formats are an advanced detail: GGML runs everywhere,
                    // CT2 (faster-whisper) is mainly for NVIDIA GPUs.
                    Layout.fillWidth: true
                    Layout.minimumWidth: 110
                    Layout.preferredWidth: 150
                    Layout.maximumWidth: modelFilters.narrow ? 100000 : 180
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
                Toggle {
                    Layout.columnSpan: modelFilters.narrow ? 2 : 1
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
                KeyButton {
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
                    topPadding: 8
                    bottomPadding: 2
                    font.bold: true
                    font.pixelSize: 16
                    color: pal.accent
                    text: modelsDialog.groupTitle(section)
                }

                // One card per model: name + size, badges, blurb, then one
                // clear action/progress line (field feedback: hard to scan).
                delegate: ModelsCard {
                    width: Math.max(0, ListView.view.width - 14)
                    implicitHeight: Math.max(cardColumn.implicitHeight + 24, 96)
                    Accessible.role: Accessible.Grouping
                    Accessible.name: name

                    ColumnLayout {
                        id: cardColumn
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Label {
                                Layout.fillWidth: true
                                font.pixelSize: 15
                                font.weight: Font.DemiBold
                                color: pal.text
                                elide: Text.ElideRight
                                text: name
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

                        Flow {
                            Layout.fillWidth: true
                            visible: recommendedLabel.length > 0 || acceleratorLabel.length > 0
                            spacing: 8
                            ModelsPill {
                                visible: recommendedLabel.length > 0
                                accented: true
                                text: recommendedLabel
                            }
                            Row {
                                visible: acceleratorLabel.length > 0
                                spacing: 5
                                height: acceleratorText.implicitHeight + 4
                                ModelsStatusDot {
                                    visible: gpuActive
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                                Label {
                                    id: acceleratorText
                                    anchors.verticalCenter: parent.verticalCenter
                                    font.pixelSize: 11
                                    color: pal.textMuted
                                    text: acceleratorLabel
                                }
                            }
                        }

                        Label {
                            Layout.fillWidth: true
                            font.pixelSize: 13
                            color: pal.textMuted
                            visible: blurb.length > 0
                            wrapMode: Text.WordWrap
                            text: blurb
                        }

                        // Cohere takes no word list; say so where the model is chosen.
                        Label {
                            objectName: "modelNoVocabularyNote"
                            Layout.fillWidth: true
                            font.pixelSize: 12
                            color: pal.textMuted
                            visible: !vocabulary
                            wrapMode: Text.WordWrap
                            text: qsTr("Does not use your names and terms while transcribing; proofreading still does.")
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
                                KeyButton {
                                    visible: downloading
                                    Layout.alignment: Qt.AlignVCenter
                                    text: qsTr("Cancel")
                                    onClicked: modelsDialog.mc.cancel(modelId)
                                }
                            }

                            ProgressBar {
                                id: downloadBar
                                Layout.fillWidth: true
                                opacity: downloading ? 1 : 0
                                from: 0; to: 1
                                indeterminate: downloading
                                               && (!progressKnown
                                                   || modelsDialog.downloadPhase(modelState)
                                                      !== "downloading")
                                value: progressKnown ? progress : 0
                                background: Rectangle {
                                    implicitWidth: 200
                                    implicitHeight: 6
                                    radius: 3
                                    color: root.plate
                                }
                                contentItem: Item {
                                    implicitHeight: 6
                                    clip: true
                                    Rectangle {
                                        visible: !downloadBar.indeterminate
                                        width: downloadBar.visualPosition * parent.width
                                        height: parent.height
                                        radius: 3
                                        color: root.orange
                                    }
                                    Rectangle {
                                        id: downloadSweep
                                        visible: downloadBar.indeterminate
                                        width: parent.width * 0.3
                                        height: parent.height
                                        radius: 3
                                        color: root.orange
                                        SequentialAnimation on x {
                                            running: downloadBar.indeterminate && downloadBar.visible
                                            loops: Animation.Infinite
                                            NumberAnimation {
                                                from: -downloadSweep.width
                                                to: downloadSweep.parent.width
                                                duration: 1200
                                                easing.type: Easing.InOutQuad
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Label {
                                visible: installed && !downloading
                                font.weight: Font.Medium
                                color: pal.text
                                text: qsTr("✓ Installed")
                            }
                            Item { Layout.fillWidth: true }
                            KeyButton {
                                visible: !installed && !downloading
                                highlighted: !(dependencyHint && dependencyHint.length > 0)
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
                            KeyButton {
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
                id: dependencyScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                ScrollBar.vertical: ViskaScrollBar {
                    // A custom bar in a ScrollView must place itself.
                    parent: dependencyScroll
                    x: dependencyScroll.mirrored ? 0 : dependencyScroll.width - width
                    y: dependencyScroll.topPadding
                    height: dependencyScroll.availableHeight
                }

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
        objectName: "historyDialog"
        width: Math.min(parent.width - 48, 600)
        height: Math.min(parent.height - 48, 460)
        title: qsTr("Dictation history")
        standardButtons: Dialog.Close

        readonly property var hc:
            (typeof historyController !== "undefined" && historyController)
            ? historyController : null

        function applySearch() {
            historySearchDelay.stop()
            if (hc && hc.searchText !== historySearchField.text)
                hc.searchText = historySearchField.text
        }
        // A closed history window starts unfiltered next time.
        onClosed: {
            historySearchDelay.stop()
            historySearchField.text = ""
            if (hc) hc.searchText = ""
        }

        Timer {
            id: historySearchDelay
            interval: 200
            onTriggered: historyDialog.applySearch()
        }

        ColumnLayout {
            anchors.fill: parent
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                InputField {
                    id: historySearchField
                    objectName: "historySearchField"
                    Layout.fillWidth: true
                    placeholderText: qsTr("Search history")
                    onTextEdited: historySearchDelay.restart()
                    Keys.onReturnPressed: historyDialog.applySearch()
                    Keys.onEnterPressed: historyDialog.applySearch()
                }
                KeyButton {
                    text: qsTr("Clear")
                    flat: true
                    visible: historySearchField.text.length > 0
                    onClicked: {
                        historySearchField.text = ""
                        historyDialog.applySearch()
                        historySearchField.forceActiveFocus()
                    }
                }
            }

            // Wraps the retention controls under the switch in narrow windows.
            Flow {
                Layout.fillWidth: true
                spacing: 8
                Toggle {
                    text: qsTr("Keep history (stored only on this computer)")
                    checked: settingsService ? settingsService.historyEnabled : false
                    onToggled: if (settingsService) settingsService.historyEnabled = checked
                }
                Row {
                    spacing: 8
                    Label {
                        anchors.verticalCenter: parent.verticalCenter
                        color: pal.textMuted
                        text: qsTr("Keep for")
                    }
                    SpinBox {
                        from: 1; to: 365
                        value: settingsService ? settingsService.historyRetentionDays : 30
                        onValueModified:
                            if (settingsService) settingsService.historyRetentionDays = value
                    }
                    Label {
                        anchors.verticalCenter: parent.verticalCenter
                        color: pal.textMuted
                        text: qsTr("days")
                    }
                }
            }

            Label {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: historyList.count === 0 && historyDialog.hc !== null
                    && historyDialog.hc.searchText.length > 0
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                wrapMode: Text.WordWrap
                color: pal.textMuted
                text: qsTr("No dictations match “%1”.").arg(
                    historyDialog.hc ? historyDialog.hc.searchText : "")
            }

            ListView {
                id: historyList
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !(count === 0 && historyDialog.hc !== null
                    && historyDialog.hc.searchText.length > 0)
                clip: true
                spacing: 8
                model: historyDialog.hc ? historyDialog.hc.rows : []
                ScrollBar.vertical: ViskaScrollBar {}
                delegate: ColumnLayout {
                    id: historyRow
                    width: ListView.view.width
                    spacing: 2
                    readonly property string raw: modelData.raw || ""
                    property bool showRaw: false
                    RowLayout {
                        Layout.fillWidth: true
                        Label {
                            font.pixelSize: 11
                            color: pal.textMuted
                            text: modelData.ts + " · " + modelData.source
                        }
                        Item { Layout.fillWidth: true }
                        KeyButton {
                            visible: historyRow.raw.length > 0
                            flat: true
                            quiet: !historyRow.showRaw
                            glyph: "swap"
                            text: historyRow.showRaw ? qsTr("Hide original")
                                                     : qsTr("Before proofreading")
                            onClicked: historyRow.showRaw = !historyRow.showRaw
                        }
                        KeyButton {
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
                    Rectangle {
                        visible: historyRow.showRaw
                        Layout.fillWidth: true
                        Layout.topMargin: 4
                        implicitHeight: rawColumn.implicitHeight + 16
                        radius: 8
                        color: root.plate
                        ColumnLayout {
                            id: rawColumn
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 4
                            RowLayout {
                                Layout.fillWidth: true
                                Label {
                                    font.pixelSize: 11
                                    color: pal.textMuted
                                    text: qsTr("As dictated, before proofreading")
                                }
                                Item { Layout.fillWidth: true }
                                KeyButton {
                                    text: qsTr("Insert original")
                                    flat: true
                                    onClicked: root.appendToEditor(historyRow.raw)
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: pal.textMuted
                                text: historyRow.raw
                            }
                        }
                    }
                }
            }

            KeyButton {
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
                Toggle {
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
                        KeyButton {
                            text: qsTr("Copy segment")
                            flat: false
                            onClicked:
                                if (recentSegmentsDialog.rc) recentSegmentsDialog.rc.copy(modelData.text)
                        }
                        KeyButton {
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

            KeyButton {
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

                Toggle {
                    text: qsTr("Track usage (local only)")
                    checked: settingsService ? settingsService.usageTrackingEnabled : false
                    onToggled: if (settingsService) settingsService.usageTrackingEnabled = checked
                }
                Item { Layout.fillWidth: true }
                Label { color: pal.textMuted; text: qsTr("Currency") }
                Picker {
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

            KeyButton {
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

        // A new object each time: reassigning the same object does not notify bindings,
        // so the result line never appeared.
        function setTestResult(provider, text) {
            var results = {}
            for (var key in testResults)
                results[key] = testResults[key]
            results[provider] = text
            testResults = results
        }

        Connections {
            target: cloudDialog.cp
            function onTestResult(provider, ok, message) {
                cloudDialog.setTestResult(provider, (ok ? "✓ " : "✗ ") + message)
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
                        InputField {
                            id: keyField
                            Layout.fillWidth: true
                            echoMode: TextInput.Password
                            placeholderText: modelData.hasKey
                                ? qsTr("Key stored — enter a new one to replace")
                                : qsTr("API key")
                        }
                        KeyButton {
                            text: qsTr("Save")
                            enabled: keyField.text.length > 0
                            onClicked: {
                                cloudDialog.cp.setKey(modelData.id, keyField.text)
                                keyField.clear()
                            }
                        }
                        KeyButton {
                            text: qsTr("Test")
                            enabled: modelData.hasKey
                            onClicked: {
                                cloudDialog.setTestResult(modelData.id, qsTr("Testing…"))
                                cloudDialog.cp.testConnection(modelData.id)
                            }
                        }
                        KeyButton {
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
                text: qsTr("Send your speech to your own Viska host or Viska Server, over Tailscale, your own HTTPS address or your local network. Paste the host's pairing link to connect. The token is stored in the system keyring.")
            }

            Label {
                color: pal.text
                text: qsTr("Host address")
            }
            InputField {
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
                objectName: "hostPinnedNote"
                Layout.fillWidth: true
                visible: remoteHostDialog.rc && remoteHostDialog.rc.pinned
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: pal.accent
                text: qsTr("Local network: the connection is encrypted, and only this host's own certificate is accepted.")
            }

            Label {
                color: pal.text
                text: qsTr("Token")
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                InputField {
                    id: hostTokenField
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: remoteHostDialog.rc && remoteHostDialog.rc.hasToken
                        ? qsTr("Token stored — enter a new one to replace")
                        : qsTr("Token")
                }
                KeyButton {
                    text: qsTr("Save")
                    enabled: hostTokenField.text.length > 0
                    onClicked: {
                        remoteHostDialog.rc.setToken(hostTokenField.text)
                        hostTokenField.clear()
                    }
                }
                KeyButton {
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
            Toggle {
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
            KeyButton {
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
                KeyButton {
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
        property string lanQrSource: ""     // the local-network pairing code (also holds the token)
        property string copyNotice: ""
        property bool tokenRenewed: false   // a running service still uses the old token

        function hideSecrets() {
            tokenShown = ""
            qrSource = ""
            lanQrSource = ""
        }

        function lanStatusText(status) {
            if (status === "port_busy")
                return qsTr("Port %1 is already in use by another program. Choose another port.")
                       .arg(hc ? hc.lanPort : 8766)
            if (status === "cert_error")
                return qsTr("The certificate could not be created or read. Renew the certificate.")
            if (status === "error")
                return qsTr("The local network could not be started. Try switching it off and on again.")
            if (status === "host_off")
                return qsTr("Switch on host mode at the top of this window first.")
            if (status === "service_restart")
                return qsTr("The background service is being restarted so that it serves the local network. If this stays, restart the service below.")
            return ""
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
                    Toggle {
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
                    KeyButton {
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
                    KeyButton {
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
                Toggle {
                    text: qsTr("Allow proofreading for clients")
                    checked: settingsService ? settingsService.hostAllowProofread : true
                    onToggled: if (settingsService) settingsService.hostAllowProofread = checked
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    enabled: settingsService ? settingsService.hostAllowProofread : true
                    Label { color: pal.text; text: qsTr("Provider") }
                    Picker {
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
                Toggle {
                    enabled: settingsService ? settingsService.hostAllowProofread : true
                    text: qsTr("Let clients send their own proofreading prompt")
                    checked: settingsService ? settingsService.hostAllowClientPrompt : true
                    onToggled: if (settingsService)
                        settingsService.hostAllowClientPrompt = checked
                    ToolTip.visible: hovered
                    ToolTip.delay: 600
                    ToolTip.text: qsTr("A phone or another computer may replace this host's proofreading instructions for its own dictations. Without one, the host's prompt is used.")
                }
                Toggle {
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
                    KeyButton {
                        objectName: "hostShowTokenButton"
                        text: hostDialog.tokenShown.length > 0 ? qsTr("Hide") : qsTr("Show")
                        onClicked: hostDialog.tokenShown = hostDialog.tokenShown.length > 0
                                   ? "" : (hostDialog.hc ? hostDialog.hc.revealToken() : "")
                    }
                    KeyButton {
                        text: qsTr("Copy")
                        onClicked: hostDialog.copyNotice = hostDialog.hc && hostDialog.hc.copyToken()
                                   ? qsTr("Token copied to the clipboard") : qsTr("Could not copy")
                    }
                    KeyButton {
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
                    Picker {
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
                    KeyButton {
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
                    KeyButton {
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
                    KeyButton {
                        objectName: "hostCopyOperatorButton"
                        text: qsTr("Copy")
                        onClicked: hostDialog.hs.copyText(hostDialog.hs.operatorCommand)
                    }
                }
                KeyButton {
                    objectName: "hostOverwriteButton"
                    visible: hostDialog.hs && hostDialog.hs.tailscaleCode === "port_in_use"
                    text: qsTr("Overwrite and publish")
                    onClicked: hostDialog.hs.publishOverwrite()
                }
                KeyButton {
                    visible: hostDialog.hs && hostDialog.hs.tailscaleHelpUrl.length > 0
                    text: qsTr("Open the Tailscale admin page")
                    onClicked: Qt.openUrlExternally(hostDialog.hs.tailscaleHelpUrl)
                }

                // -- local network (pinned HTTPS, no Tailscale) ------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Local network") }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    text: qsTr("Devices on the same network as this computer can connect directly, without Tailscale. The connection is encrypted with a certificate that this computer creates, and each paired device accepts only this computer's own certificate. It works only on your local network.")
                }
                Toggle {
                    objectName: "hostLanSwitch"
                    text: qsTr("Reachable on the local network (HTTPS)")
                    enabled: hostDialog.hc !== null
                    checked: hostDialog.hc ? hostDialog.hc.lanEnabled : false
                    onToggled: if (hostDialog.hc) {
                        hostDialog.lanQrSource = ""
                        hostDialog.hc.lanEnabled = checked
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    visible: hostDialog.inService && hostDialog.hc && hostDialog.hc.lanEnabled
                             && hostDialog.hc.lanStatus === "running"
                    text: qsTr("The background service serves the local network.")
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 8
                    rowSpacing: 6
                    visible: hostDialog.hc && hostDialog.hc.lanEnabled
                    Label { color: pal.text; text: qsTr("Port") }
                    SpinBox {
                        objectName: "hostLanPortSpin"
                        from: 1024; to: 65535
                        editable: true
                        textFromValue: function(value) { return String(value) }
                        valueFromText: function(text) { return parseInt(text, 10) }
                        value: hostDialog.hc ? hostDialog.hc.lanPort : 8766
                        onValueModified: if (hostDialog.hc) {
                            hostDialog.lanQrSource = ""
                            hostDialog.hc.lanPort = value
                        }
                    }
                    Label { color: pal.text; text: qsTr("Address") }
                    InputField {
                        objectName: "hostLanAddressField"
                        Layout.fillWidth: true
                        placeholderText: hostDialog.hc && hostDialog.hc.lanAddress.length > 0
                                         ? qsTr("Detected: %1").arg(hostDialog.hc.lanAddress)
                                         : qsTr("For example 192.168.1.20")
                        text: hostDialog.hc ? hostDialog.hc.lanAddressOverride : ""
                        onEditingFinished: if (hostDialog.hc) {
                            hostDialog.lanQrSource = ""
                            hostDialog.hc.lanAddressOverride = text.trim()
                        }
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: pal.textMuted
                    visible: hostDialog.hc && hostDialog.hc.lanEnabled
                    text: qsTr("Leave the address empty to use the detected one. Give this computer a fixed address in your router, so that paired devices keep finding it. The firewall may ask once whether Viska may accept connections: allow it for private networks only.")
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.hc && hostDialog.hc.lanStatus === "running"
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WrapAnywhere
                        color: pal.text
                        text: qsTr("Local address: %1").arg(hostDialog.hc ? hostDialog.hc.lanUrl : "")
                    }
                    KeyButton {
                        text: qsTr("Copy")
                        enabled: hostDialog.hs !== null
                        onClicked: hostDialog.hs.copyText(hostDialog.hc.lanUrl)
                    }
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: hostDialog.hc && (hostDialog.hc.lanStatus === "host_off"
                                             || hostDialog.hc.lanStatus === "service_restart")
                           ? pal.warning : pal.danger
                    visible: text.length > 0
                    text: hostDialog.hc && hostDialog.hc.lanEnabled
                          ? hostDialog.lanStatusText(hostDialog.hc.lanStatus) : ""
                }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.warning
                    visible: hostDialog.hc && hostDialog.hc.lanStatus === "running"
                             && hostDialog.hc.lanUrl.length === 0
                    text: qsTr("No address on the local network was found. Enter this computer's address above.")
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: hostDialog.hc && hostDialog.hc.lanEnabled
                    KeyButton {
                        objectName: "hostLanShowPairingButton"
                        text: hostDialog.lanQrSource.length > 0
                              ? qsTr("Hide pairing code") : qsTr("Show pairing code")
                        enabled: hostDialog.hc && hostDialog.hc.lanStatus === "running"
                                 && hostDialog.hc.lanUrl.length > 0
                        onClicked: hostDialog.lanQrSource = hostDialog.lanQrSource.length > 0
                                   ? "" : hostDialog.hc.lanPairingQr()
                    }
                    KeyButton {
                        text: qsTr("Copy pairing link")
                        enabled: hostDialog.hc && hostDialog.hc.lanStatus === "running"
                                 && hostDialog.hc.lanUrl.length > 0
                        onClicked: hostDialog.copyNotice = hostDialog.hc.copyLanPairingLink()
                                   ? qsTr("Pairing link copied to the clipboard (it contains the token)")
                                   : qsTr("Could not copy")
                    }
                    KeyButton {
                        objectName: "hostRenewCertificateButton"
                        text: qsTr("Renew certificate")
                        onClicked: {
                            hostCertDialog.ownerWindow = hostDialog.ownerWindow
                            hostCertDialog.open()
                        }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: hostDialog.lanQrSource.length > 0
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
                            objectName: "hostLanPairingQr"
                            anchors.centerIn: parent
                            width: 220
                            height: 220
                            fillMode: Image.PreserveAspectFit
                            smooth: false
                            source: hostDialog.lanQrSource
                        }
                    }
                }

                // -- pairing ------------------------------------------------------------------------
                Label { font.bold: true; color: pal.accent; text: qsTr("Pair a device over Tailscale") }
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
                    KeyButton {
                        objectName: "hostShowPairingButton"
                        text: hostDialog.qrSource.length > 0
                              ? qsTr("Hide pairing code") : qsTr("Show pairing code")
                        enabled: hostDialog.hs && hostDialog.hs.publicUrl.length > 0
                        onClicked: hostDialog.qrSource = hostDialog.qrSource.length > 0
                                   ? "" : hostDialog.hc.pairingQr(hostDialog.hs.publicUrl)
                    }
                    KeyButton {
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
                Toggle {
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
                    KeyButton {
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
                    KeyButton {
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
                KeyButton {
                    text: qsTr("Cancel")
                    onClicked: hostRenewDialog.close()
                }
                KeyButton {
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
        id: hostCertDialog
        objectName: "hostCertDialog"
        width: Math.min(parent.width - 48, 460)
        title: qsTr("Renew the certificate?")
        standardButtons: Dialog.NoButton

        ColumnLayout {
            anchors.fill: parent
            spacing: 12
            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: pal.text
                text: qsTr("A new certificate is created. Every device paired over the local network stops connecting and must scan the new pairing code. Devices that connect through Tailscale are not affected.")
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 8
                KeyButton {
                    text: qsTr("Cancel")
                    onClicked: hostCertDialog.close()
                }
                KeyButton {
                    objectName: "hostCertConfirmButton"
                    text: qsTr("Renew certificate")
                    onClicked: {
                        hostDialog.hideSecrets()
                        var renewed = hostDialog.hc && hostDialog.hc.renewCertificate()
                        hostDialog.copyNotice = renewed
                            ? qsTr("A new certificate was created. Pair your local-network devices again.")
                            : qsTr("The certificate could not be renewed.")
                        hostCertDialog.close()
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
                    Picker {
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
                        KeyButton {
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
                KeyButton {
                    text: qsTr("Close")
                    onClicked: hostModelsDialog.close()
                }
                KeyButton {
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
        property bool ydotoolGuideExpanded: false
        property bool injDetailsExpanded: false
        property bool commandsCopied: false

        // Status codes from the backends, in the user's language. The
        // backend names themselves stay as they are (they are product names).
        function stateText(state) {
            switch (state) {
            case "ready": return qsTr("ready")
            case "degraded": return qsTr("limited")
            case "setup": return qsTr("needs setup")
            default: return qsTr("unavailable")
            }
        }

        function detailText(detail) {
            return detail === "not probed yet" ? qsTr("not checked yet") : detail
        }

        ScrollView {
            id: systemScroll
            objectName: "systemScroll"
            anchors.fill: parent
            clip: true
            contentWidth: availableWidth
            ScrollBar.vertical: ViskaScrollBar {
                // A custom bar in a ScrollView must place itself.
                parent: systemScroll
                x: systemScroll.mirrored ? 0 : systemScroll.width - width
                y: systemScroll.topPadding
                height: systemScroll.availableHeight
            }
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                width: Math.max(0, systemScroll.availableWidth - 18)
                spacing: 12

                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: pal.textMuted
                    text: qsTr("Viska needs a few permissions to hear you and to put text where your cursor is.")
                }

                PermissionList {
                    id: systemPermissions
                    objectName: "systemPermissionList"
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                }

                // Linux: the second route to automatic paste, with commands
                // for this system. The permission row links here.
                KeyButton {
                    visible: root.isLinux && !systemDialog.autoPasteReady
                             && systemDialog.portalState !== "unavailable"
                             && systemDialog.guideState !== "ready"
                    flat: true
                    text: (systemDialog.ydotoolGuideExpanded ? "▾ " : "▸ ")
                          + qsTr("Or set up ydotool instead")
                    onClicked: systemDialog.ydotoolGuideExpanded
                               = !systemDialog.ydotoolGuideExpanded
                }

                Rectangle {
                    Layout.fillWidth: true
                    objectName: "ydotoolGuideCard"
                    visible: root.isLinux && systemDialog.inj !== null
                             && !systemDialog.autoPasteReady
                             && systemDialog.guideState !== "ready"
                             && (systemDialog.portalState === "unavailable"
                                 || systemDialog.ydotoolGuideExpanded)
                    implicitHeight: ydotoolColumn.implicitHeight + 24
                    radius: 8
                    color: pal.surface
                    border.color: pal.warning
                    border.width: 1

                    ColumnLayout {
                        id: ydotoolColumn
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 8

                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: pal.text
                            text: {
                                switch (systemDialog.guideState) {
                                case "install":
                                    return qsTr("Run these commands in a terminal, one at a time, then click Re-check. They install ydotool and let it create a virtual keyboard for pasting; Viska does not get to read your keyboard.")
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
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            KeyButton {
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
                            KeyButton {
                                visible: systemDialog.guide.canEnableService === true
                                text: qsTr("Start the ydotool service")
                                onClicked: if (systemDialog.inj)
                                    systemDialog.inj.enableYdotoolService()
                            }
                            KeyButton {
                                text: qsTr("Re-check")
                                onClicked: systemPermissions.recheck()
                            }
                        }
                    }
                }

                Timer {
                    id: commandsCopiedReset
                    interval: 1800
                    onTriggered: systemDialog.commandsCopied = false
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                    implicitHeight: 1
                    color: pal.border
                }

                Label {
                    font.bold: true
                    color: pal.text
                    text: qsTr("Text output")
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 420 ? 1 : 2
                    columnSpacing: 8
                    rowSpacing: 6
                    Label {
                        color: pal.text
                        text: qsTr("Output mode")
                    }
                    Picker {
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

                // Live "try it here": click, focus stays here, the text should land below.
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    InputField {
                        id: tryItField
                        Layout.fillWidth: true
                        placeholderText: qsTr("Try it here — injected text should appear in this field")
                    }
                    KeyButton {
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

                ToolButton {
                    text: (systemDialog.injDetailsExpanded ? "▾ " : "▸ ")
                          + qsTr("Technical details")
                    Accessible.name: qsTr("Technical details")
                    onClicked: systemDialog.injDetailsExpanded = !systemDialog.injDetailsExpanded
                }

                // Backend names stay in English (product names); states are translated.
                ColumnLayout {
                    id: technicalDetails
                    objectName: "systemTechnicalDetails"
                    Layout.fillWidth: true
                    visible: systemDialog.injDetailsExpanded
                    spacing: 8

                    Label {
                        font.bold: true
                        color: pal.text
                        text: qsTr("Global hotkeys")
                    }

                    Repeater {
                        model: systemDialog.injDetailsExpanded ? root.hotkeyStatuses : []
                        delegate: ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Rectangle {
                                    width: 10; height: 10; radius: 5
                                    color: modelData.state === "ready" ? pal.success
                                         : modelData.state === "degraded" ? pal.warning : pal.danger
                                }
                                Label {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: pal.text
                                    text: modelData.name + " — " + systemDialog.stateText(modelData.state)
                                          + (modelData.active === "yes" ? ", " + qsTr("active") : "")
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                Layout.leftMargin: 18
                                wrapMode: Text.WordWrap
                                font.pixelSize: 12
                                color: pal.textMuted
                                text: systemDialog.detailText(modelData.detail)
                                      + (modelData.fixHint ? "\n" + modelData.fixHint : "")
                                visible: text.length > 0
                            }
                        }
                    }

                    Label {
                        Layout.topMargin: 6
                        font.bold: true
                        color: pal.text
                        text: root.isMacOS ? qsTr("Text output") : qsTr("Text injection")
                    }

                    Repeater {
                        model: systemDialog.injDetailsExpanded ? root.injectionStatuses : []
                        delegate: ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            opacity: modelData.applicable === false ? 0.6 : 1.0
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Rectangle {
                                    width: 10; height: 10; radius: 5
                                    color: modelData.applicable === false ? pal.textMuted
                                         : modelData.state === "ready" ? pal.success
                                         : modelData.state === "degraded"
                                           || modelData.state === "setup" ? pal.warning : pal.danger
                                }
                                Label {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: pal.text
                                    text: modelData.name + " — "
                                          + (modelData.applicable === false
                                             ? qsTr("not used on this desktop")
                                             : systemDialog.stateText(modelData.state))
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                Layout.leftMargin: 18
                                wrapMode: Text.WordWrap
                                font.pixelSize: 12
                                color: pal.textMuted
                                text: systemDialog.detailText(modelData.detail)
                                      + (modelData.fixHint && modelData.applicable !== false
                                         ? "\n" + modelData.fixHint : "")
                                visible: text.length > 0
                            }
                        }
                    }

                    KeyButton {
                        Layout.alignment: Qt.AlignRight
                        text: qsTr("Re-check")
                        onClicked: {
                            if (systemDialog.hk) systemDialog.hk.restart()
                            if (systemDialog.inj) systemDialog.inj.probe_all()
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
                color: pal.text
                text: qsTr("With this on, Viska also checks whether Ctrl, Shift, Alt or Super is still held down before it types, so the text is not read as shortcuts.")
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
                KeyButton {
                    text: qsTr("I understand — enable")
                    onClicked: {
                        if (settingsService) settingsService.evdevEnabled = true
                        evdevConsent.close()
                    }
                }
                KeyButton {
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
                KeyButton {
                    text: qsTr("I understand — enable")
                    onClicked: {
                        if (settingsService) settingsService.windowsDoubleTapEnabled = true
                        windowsHookConsent.close()
                    }
                }
                KeyButton {
                    text: qsTr("Cancel")
                    onClicked: windowsHookConsent.close()
                }
            }
        }
    }

    // First-run introduction: language → permissions → try it. The speech
    // model downloads in the background from the first page on, so the
    // first dictation can happen as soon as possible.
    Rectangle {
        id: onboardingOverlay
        objectName: "onboardingOverlay"
        anchors.fill: parent
        color: pal.window
        z: 10
        visible: settingsService ? !settingsService.onboardingDone : false

        readonly property var ob:
            (typeof onboarding !== "undefined" && onboarding) ? onboarding : null
        readonly property int stepCount: 3
        property int step: 0
        property var dictationLanguages: defaultDictationLanguages()
        // Set once the user ticks or unticks a dictation language: from then on
        // a change of interface language no longer replaces their choice.
        property bool dictationLanguagesChosen: false
        property string tryFinal: ""
        property string tryPartial: ""
        readonly property string downloadState: ob ? ob.downloadState : ""
        readonly property bool modelReady: (ob !== null && ob.modelInstalled)
            || (root.dictation !== null && root.dictation.modelName.length > 0)
        readonly property bool listPermissionsNeedAction: onboardingPermissions.needsAction
        readonly property bool dialogOpen: evdevConsent.opened || windowsHookConsent.opened
            || systemDialog.opened || micDialog.opened

        onVisibleChanged: {
            if (!visible)
                return
            step = 0
            tryFinal = ""
            tryPartial = ""
            dictationLanguagesChosen = false
            dictationLanguages = defaultDictationLanguages()
            Qt.callLater(ensureDownload)
        }
        Component.onCompleted: if (visible) Qt.callLater(ensureDownload)
        onStepChanged: Qt.callLater(function() { onboardingPrimary.forceActiveFocus() })

        // Dictation languages preselected from the interface language.
        function defaultDictationLanguages() {
            var code = settingsService && settingsService.language !== "system"
                       ? settingsService.language : Qt.locale().name.substring(0, 2)
            if (code === "pt_BR" || code === "pt")
                return ["pt"]
            if (code === "sv")
                return ["sv", "en"]
            if (["en", "de", "fr", "es"].indexOf(code) >= 0)
                return [code]
            return ["en"]
        }

        // Starts the recommended model once; a usable model means nothing to do.
        function ensureDownload() {
            if (ob && visible && !modelReady && ob.downloadState === "")
                ob.startDownload()
        }

        function toggleDictationLanguage(code, on) {
            var codes = dictationLanguages.slice()
            var index = codes.indexOf(code)
            if (on && index < 0)
                codes.push(code)
            if (!on && index >= 0 && codes.length > 1)
                codes.splice(index, 1)
            dictationLanguages = codes
            dictationLanguagesChosen = true
        }

        // The preselection follows the interface language until the user chooses.
        Connections {
            target: settingsService
            enabled: onboardingOverlay.visible && !onboardingOverlay.dictationLanguagesChosen
            function onLanguageChanged() {
                onboardingOverlay.dictationLanguages = onboardingOverlay.defaultDictationLanguages()
            }
        }

        function finish() {
            if (ob)
                ob.finish()
            else if (settingsService)
                settingsService.onboardingDone = true
        }

        function primaryAction() {
            if (step === 0) {
                if (ob)
                    ob.chooseDictationLanguages(dictationLanguages)
                step = 1
            } else if (step === 1) {
                step = 2
            } else {
                finish()
            }
        }

        Connections {
            target: root.dictation
            enabled: onboardingOverlay.visible && onboardingOverlay.step === 2
            function onPartialText(text) { onboardingOverlay.tryPartial = text }
            function onFinalText(text) {
                onboardingOverlay.tryPartial = ""
                if (text.length === 0)
                    return
                onboardingOverlay.tryFinal = onboardingOverlay.tryFinal.length > 0
                        ? onboardingOverlay.tryFinal + " " + text : text
            }
        }

        // Enter is the primary action on every page; Esc does nothing here.
        Shortcut {
            sequences: ["Return", "Enter"]
            enabled: onboardingOverlay.visible && !onboardingOverlay.dialogOpen
            onActivated: onboardingOverlay.primaryAction()
        }

        component StepTitle: Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            font.pixelSize: 19
            font.bold: true
            color: pal.text
        }

        component StepText: Label {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: pal.textMuted
        }

        Flickable {
            id: onboardingFlick
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: onboardingFooter.top
            contentWidth: width
            contentHeight: Math.max(height, onboardingColumn.implicitHeight + 48)
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ViskaScrollBar {
                policy: onboardingFlick.contentHeight > onboardingFlick.height + 1
                        ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            }

            ColumnLayout {
                id: onboardingColumn
                width: Math.min(onboardingFlick.width - 64, 540)
                x: (onboardingFlick.width - width) / 2
                y: Math.max(24, (onboardingFlick.height - implicitHeight) / 2)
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
                    Accessible.role: Accessible.StaticText
                    Accessible.name: qsTr("Step %1 of %2").arg(onboardingOverlay.step + 1)
                                                         .arg(onboardingOverlay.stepCount)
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
                    id: onboardingPages
                    Layout.fillWidth: true
                    currentIndex: onboardingOverlay.step

                    // 1: interface language and dictation languages
                    ColumnLayout {
                        spacing: 12
                        StepTitle { text: qsTr("Your language") }
                        StepText { text: qsTr("Which language should Viska's menus use?") }
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            Repeater {
                                model: [
                                    { label: "Svenska", value: "sv" },
                                    { label: "English", value: "en" },
                                    { label: "Deutsch", value: "de" },
                                    { label: "Español", value: "es" },
                                    { label: "Français", value: "fr" },
                                    { label: "Português (Brasil)", value: "pt_BR" },
                                    { label: qsTr("Follow system"), value: "system" }
                                ]
                                KeyButton {
                                    text: modelData.label
                                    focusPolicy: Qt.StrongFocus
                                    highlighted: settingsService
                                                 && settingsService.language === modelData.value
                                    onClicked: if (onboardingOverlay.ob)
                                        onboardingOverlay.ob.chooseLanguage(modelData.value)
                                }
                            }
                        }
                        StepText {
                            Layout.topMargin: 6
                            text: qsTr("Which languages do you dictate in? The first one is used from the start; the language hotkey switches between them.")
                        }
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
                                    { label: qsTr("Portuguese"), value: "pt" },
                                    { label: qsTr("Other (detect automatically)"), value: "auto" }
                                ]
                                CheckBox {
                                    text: modelData.label
                                    focusPolicy: Qt.StrongFocus
                                    checked: onboardingOverlay.dictationLanguages.indexOf(modelData.value) >= 0
                                    onToggled: onboardingOverlay.toggleDictationLanguage(modelData.value, checked)
                                }
                            }
                        }
                    }

                    // 2: the permissions that system-wide dictation needs
                    ColumnLayout {
                        spacing: 14
                        StepTitle { text: qsTr("Let Viska type for you") }
                        StepText { text: qsTr("Viska needs a few permissions to hear you and to put text where your cursor is.") }
                        PermissionList {
                            id: onboardingPermissions
                            objectName: "onboardingPermissionList"
                            Layout.fillWidth: true
                            Layout.topMargin: 4
                            onboardingMode: true
                        }
                    }

                    // 3: a first dictation, right here
                    ColumnLayout {
                        spacing: 14
                        StepTitle { text: qsTr("Try it") }
                        StepText {
                            color: pal.text
                            text: {
                                var methods = root.startMethods()
                                if (methods.gesture.length > 0)
                                    return qsTr("Double-tap %1 and say a sentence. Double-tap it again when you are done.").arg(methods.gesture)
                                if (methods.combo.length > 0)
                                    return qsTr("Press %1 and say a sentence. Press it again when you are done.").arg(methods.combo)
                                return qsTr("Use the Record button below.")
                            }
                        }

                        KeyButton {
                            id: tryRecordButton
                            objectName: "tryRecordButton"
                            Layout.alignment: Qt.AlignHCenter
                            Layout.topMargin: 4
                            implicitHeight: 52
                            implicitWidth: Math.max(220, tryRecordLabel.implicitWidth + 48)
                            focusPolicy: Qt.StrongFocus
                            enabled: onboardingOverlay.modelReady && root.dictation !== null
                                     && !root.transcribing
                            text: !onboardingOverlay.modelReady
                                  ? qsTr("Waiting for the speech model…")
                                  : root.listening ? qsTr("Stop") : qsTr("Record")
                            Accessible.name: text
                            onClicked: root.dictation.toggle()
                            contentItem: Label {
                                id: tryRecordLabel
                                text: tryRecordButton.text
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                font.pixelSize: 16
                                font.bold: true
                                color: tryRecordButton.enabled ? pal.onAccent : pal.textMuted
                            }
                            background: Rectangle {
                                radius: height / 2
                                color: !tryRecordButton.enabled ? pal.border
                                     : root.listening ? pal.danger : pal.accent
                                opacity: tryRecordButton.down ? 0.85 : 1.0
                                border.width: tryRecordButton.visualFocus ? 3 : 0
                                border.color: pal.text
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.max(96, tryTextColumn.implicitHeight + 24)
                            radius: 8
                            color: pal.surface
                            border.color: pal.border
                            border.width: 1
                            Accessible.role: Accessible.StaticText
                            Accessible.name: onboardingOverlay.tryFinal

                            Column {
                                id: tryTextColumn
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.margins: 12
                                spacing: 4
                                Label {
                                    width: parent.width
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 15
                                    color: onboardingOverlay.tryFinal.length > 0
                                           || onboardingOverlay.tryPartial.length > 0
                                           ? pal.text : pal.textMuted
                                    text: onboardingOverlay.tryFinal.length > 0
                                          || onboardingOverlay.tryPartial.length > 0
                                          ? onboardingOverlay.tryFinal
                                          : qsTr("The text appears here.")
                                    visible: text.length > 0
                                }
                                Label {
                                    width: parent.width
                                    visible: onboardingOverlay.tryPartial.length > 0
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 15
                                    font.italic: true
                                    color: pal.textMuted
                                    text: onboardingOverlay.tryPartial
                                }
                            }
                        }

                        Label {
                            visible: onboardingOverlay.tryFinal.length > 0
                            font.bold: true
                            color: pal.success
                            text: "✓ " + qsTr("It works.")
                        }
                    }
                }

                // Back on the left, the primary action on the right.
                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    spacing: 8
                    KeyButton {
                        id: onboardingBack
                        flat: true
                        focusPolicy: Qt.StrongFocus
                        enabled: onboardingOverlay.step > 0
                        opacity: enabled ? 1 : 0
                        text: qsTr("Back")
                        onClicked: onboardingOverlay.step -= 1
                    }
                    Item { Layout.fillWidth: true }
                    Label {
                        color: pal.textMuted
                        font.pixelSize: 12
                        text: qsTr("Step %1 of %2").arg(onboardingOverlay.step + 1)
                                                   .arg(onboardingOverlay.stepCount)
                    }
                    Item { Layout.fillWidth: true }
                    KeyButton {
                        id: onboardingPrimary
                        objectName: "onboardingPrimary"
                        highlighted: true
                        focusPolicy: Qt.StrongFocus
                        text: {
                            if (onboardingOverlay.step === 1)
                                return onboardingOverlay.listPermissionsNeedAction
                                       ? qsTr("Continue anyway") : qsTr("Next")
                            if (onboardingOverlay.step === 2)
                                return onboardingOverlay.tryFinal.length > 0
                                       ? qsTr("Done", "finish the introduction")
                                       : qsTr("Finish without trying")
                            return qsTr("Next")
                        }
                        onClicked: onboardingOverlay.primaryAction()
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    visible: onboardingOverlay.step === 2
                    spacing: 2
                    StepText {
                        horizontalAlignment: Text.AlignRight
                        font.pixelSize: 12
                        text: qsTr("Want cleaner text? Turn on proofreading in Settings.")
                    }
                    KeyButton {
                        Layout.alignment: Qt.AlignRight
                        flat: true
                        focusPolicy: Qt.StrongFocus
                        palette.buttonText: pal.accent  // reads as a link
                        text: qsTr("Open proofreading settings")
                        onClicked: {
                            onboardingOverlay.finish()
                            root.openProofreadingSettings()
                        }
                    }
                }
            }
        }

        // Speech model status, on every page until the model is ready.
        RowLayout {
            id: onboardingFooter
            objectName: "onboardingModelStatus"
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 14
            anchors.horizontalCenter: parent.horizontalCenter
            width: Math.min(parent.width - 48, 540)
            spacing: 10

            readonly property var ob: onboardingOverlay.ob
            readonly property bool downloading: onboardingOverlay.downloadState === "downloading"
            readonly property bool failed: !onboardingOverlay.modelReady
                && (onboardingOverlay.downloadState === "failed"
                    || onboardingOverlay.downloadState === "canceled")

            Label {
                Layout.fillWidth: !onboardingFooter.downloading
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: onboardingOverlay.modelReady ? pal.success
                     : onboardingFooter.failed ? pal.danger : pal.textMuted
                text: {
                    var ob = onboardingFooter.ob
                    if (onboardingOverlay.modelReady)
                        return "✓ " + qsTr("Speech model ready")
                    if (onboardingFooter.downloading)
                        return qsTr("Downloading the speech model… %1 %")
                               .arg(Math.round((ob ? ob.progress : 0) * 100))
                    if (onboardingOverlay.downloadState === "canceled")
                        return qsTr("The download was canceled.")
                    if (onboardingOverlay.downloadState === "failed")
                        return qsTr("The download failed: %1").arg(ob ? ob.errorDetail : "")
                    return ""
                }
            }
            ProgressBar {
                Layout.fillWidth: true
                Layout.minimumWidth: 60
                visible: onboardingFooter.downloading && !onboardingOverlay.modelReady
                from: 0
                to: 1
                value: onboardingFooter.ob ? onboardingFooter.ob.progress : 0
                Accessible.name: qsTr("Speech model download")
            }
            KeyButton {
                visible: onboardingFooter.failed
                focusPolicy: Qt.StrongFocus
                text: qsTr("Try again")
                onClicked: if (onboardingFooter.ob) onboardingFooter.ob.startDownload()
            }
            KeyButton {
                flat: true
                focusPolicy: Qt.StrongFocus
                font.pixelSize: 12
                palette.buttonText: pal.accent  // reads as a link
                text: qsTr("Choose another model")
                onClicked: root.openModels()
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
                KeyButton {
                    text: qsTr("Accept")
                    highlighted: true
                    enabled: proofreadDialog.corrected.length > 0
                    onClicked: {
                        editor.text = proofreadDialog.corrected
                        proofreadDialog.close()
                    }
                }
                KeyButton {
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

            Picker {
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

            KeyButton {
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
