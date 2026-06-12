import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    width: 520
    height: 400
    minimumWidth: 360
    minimumHeight: 280
    visible: true
    title: qsTr("Viska")

    // Null-safe views of the context properties: they can be torn down
    // before the QML engine when the application exits.
    readonly property string dictationState: appController ? appController.state : "idle"
    readonly property bool listening: appController ? appController.listening : false
    readonly property var pal: (typeof theme !== "undefined" && theme) ? theme.palette : ({
        "window": "#f5f5f7", "surface": "#ffffff", "border": "#d9d9de",
        "text": "#1b1b1f", "textMuted": "#5f6168", "accent": "#1d99f3",
        "onAccent": "#ffffff", "danger": "#b00020"
    })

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

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 20

        Item { Layout.fillHeight: true }

        Label {
            Layout.alignment: Qt.AlignHCenter
            font.pixelSize: 22
            color: root.listening ? pal.accent : pal.text
            text: {
                switch (root.dictationState) {
                case "listening": return qsTr("Listening…")
                case "transcribing": return qsTr("Transcribing…")
                case "error": return qsTr("Something went wrong")
                default: return qsTr("Ready")
                }
            }
        }

        Button {
            Layout.alignment: Qt.AlignHCenter
            text: root.listening ? qsTr("Stop dictation") : qsTr("Start dictation")
            onClicked: if (appController) appController.toggle()
        }

        Label {
            Layout.alignment: Qt.AlignHCenter
            color: pal.textMuted
            text: qsTr("Speech engines arrive in milestone M1.")
        }

        Button {
            Layout.alignment: Qt.AlignHCenter
            text: qsTr("Test microphone…")
            onClicked: {
                if (typeof micTester !== "undefined" && micTester) micTester.refresh()
                micDialog.open()
            }
        }

        Item { Layout.fillHeight: true }

        GridLayout {
            Layout.alignment: Qt.AlignHCenter
            columns: 2
            columnSpacing: 8
            rowSpacing: 8

            Label {
                color: pal.textMuted
                text: qsTr("Theme")
            }

            ComboBox {
                id: themeBox
                textRole: "label"
                valueRole: "value"
                model: [
                    { label: qsTr("Follow system"), value: "system" },
                    { label: qsTr("Light"), value: "light" },
                    { label: qsTr("Dark"), value: "dark" }
                ]
                function sync() {
                    currentIndex = indexOfValue(settingsService ? settingsService.theme : "system")
                }
                Component.onCompleted: sync()
                onModelChanged: sync()  // retranslation rebuilds the model
                onActivated: if (settingsService) settingsService.theme = currentValue
            }

            Label {
                color: pal.textMuted
                text: qsTr("Language")
            }

            ComboBox {
                id: languageBox
                textRole: "label"
                valueRole: "value"
                model: [
                    { label: qsTr("System default"), value: "system" },
                    { label: "English", value: "en" },
                    { label: "Svenska", value: "sv" }
                ]
                function sync() {
                    currentIndex = indexOfValue(settingsService ? settingsService.language : "system")
                }
                Component.onCompleted: sync()
                onModelChanged: sync()  // retranslation rebuilds the model
                onActivated: if (settingsService) settingsService.language = currentValue
            }
        }
    }

    Dialog {
        id: micDialog
        modal: true
        anchors.centerIn: parent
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
