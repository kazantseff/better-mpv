import QtQuick
import QtQuick.Layouts
import 'theme.js' as T

Rectangle {
    id: root
    property string title: ''
    property var options: []
    property string actionGlyph: ''
    property string actionHint: ''
    property bool actionChecked: false
    property bool actionEnabled: true
    property string emptyText: 'Нет доступных дорожек'

    signal picked(var value)
    signal actionClicked()

    radius: T.radiusLg
    color: T.panel
    border.color: T.line
    implicitHeight: col.implicitHeight + 30

    ColumnLayout {
        id: col
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.leftMargin: 16
        anchors.rightMargin: 16
        anchors.topMargin: 15
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Layout.preferredHeight: 34

            Text {
                Layout.fillWidth: true
                text: root.title
                color: T.ink
                font.family: T.family
                font.pixelSize: 16
                font.weight: Font.Bold
                elide: Text.ElideRight
            }
            IconButton {
                visible: root.actionGlyph !== ''
                implicitWidth: 34
                implicitHeight: 34
                glyph: root.actionGlyph
                hint: root.actionHint
                flatStyle: true
                checked: root.actionChecked
                enabled: root.actionEnabled
                onClicked: root.actionClicked()
            }
        }

        Flow {
            Layout.fillWidth: true
            spacing: 8

            Repeater {
                model: root.options.length

                UiButton {
                    required property int index
                    readonly property var option: root.options[index] || ({})
                    text: String(option.label || '')
                    width: Math.min(implicitWidth, parent.width)
                    checked: !!option.selected
                    onClicked: root.picked(option.value)
                }
            }
            Text {
                visible: !root.options || root.options.length === 0 || (root.options.length === 1 && root.options[0].value === 'no')
                text: root.emptyText
                color: T.muted
                font.family: T.family
                font.pixelSize: 13
                topPadding: 10
                bottomPadding: 10
            }
        }
    }
}
