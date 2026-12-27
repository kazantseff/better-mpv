import QtQuick

Rectangle {
    id: root
    property string text: ''
    property string glyph: ''
    property int glyphSize: 15
    readonly property int glyphSpace: glyph ? glyphSize + tagRow.spacing : 0
    property color ink: T.ink
    property color bg: T.tagBg

    radius: 3
    color: bg
    implicitWidth: tagText.implicitWidth + 18 + glyphSpace
    implicitHeight: 26

    Row {
        id: tagRow
        anchors.centerIn: parent
        spacing: 5

        UiIcon {
            visible: root.glyph !== ''
            glyph: root.glyph
            size: root.glyphSize
            color: root.ink
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            id: tagText
            visible: root.text.length > 0
            width: Math.max(0, root.width - 18 - root.glyphSpace)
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
