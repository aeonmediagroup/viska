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

    // Null-safe view of the context property: the controller can be torn
    // down before the QML engine when the application exits.
    readonly property string dictationState: appController ? appController.state : "idle"
    readonly property bool listening: appController ? appController.listening : false

    ColumnLayout {
        anchors.centerIn: parent
        spacing: 20

        Label {
            Layout.alignment: Qt.AlignHCenter
            font.pixelSize: 22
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
            opacity: 0.6
            text: qsTr("Speech engines arrive in milestone M1.")
        }
    }
}
