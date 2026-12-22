import QtQuick
import 'theme.js' as T

Rectangle {
    id: root
    property string text: ''
    property string glyph: ''
    property color ink: T.ink
    property color bg: T.tagBg

    radius: 3
    color: bg
    implicitWidth: tagText.implicitWidth + 18 + (glyph ? 20 : 0)
    implicitHeight: 26

    Row {
        id: tagRow
        anchors.centerIn: parent
        spacing: 5

        UiIcon {
            visible: root.glyph !== ''
            glyph: root.glyph
            size: 15
            color: root.ink
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            id: tagText
            width: Math.max(0, root.width - 18 - (root.glyph ? 20 : 0))
            textFormat: Text.PlainText
            maximumLineCount: 1
            elide: Text.ElideRight
            text: root.text
            color: root.ink
            font.family: T.family
            font.pixelSize: 12
            font.weight: Font.Bold
            anchors.verticalCenter: parent.verticalCenter
        }
    }
}
