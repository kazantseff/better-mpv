import QtQuick
import QtQuick.Controls.Basic
import 'theme.js' as T

Button {
    id: ctl
    property string glyph: ''
    property bool primary: false
    property bool spinning: false
    property bool flatStyle: false
    property bool alignStart: false
    property color ink: primary || checked ? T.accentInk : T.ink
    property int rounding: T.radius

    implicitHeight: 44
    implicitWidth: Math.ceil(contentItem.implicitWidth) + 28
    opacity: enabled ? 1 : 0.45
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    font.family: T.family
    font.pixelSize: 15
    font.weight: Font.DemiBold
    Accessible.name: text

    scale: down ? 0.975 : 1
    Behavior on scale { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }
    background: Rectangle {
        radius: ctl.rounding
        border.width: ctl.visualFocus ? 2 : 1
        border.color: ctl.visualFocus ? (ctl.primary || ctl.checked ? T.accentBorder : T.accent)
                : ctl.primary ? T.transparent : ctl.checked ? T.selectedBorder
                : ctl.flatStyle ? T.transparent : ctl.hovered ? T.accent : T.line
        color: {
            if (ctl.down) return ctl.primary || ctl.checked ? T.accentHover : T.raised
            if (ctl.primary) return ctl.hovered ? T.accentHover : T.accent
            if (ctl.checked) return ctl.hovered ? T.accentHover : T.selected
            if (ctl.hovered) return T.hover
            return ctl.flatStyle ? T.transparent : T.panel
        }
        Behavior on color { ColorAnimation { duration: T.speed } }
    }

    contentItem: Item {
        implicitWidth: measure.advanceWidth + (ctl.glyph ? (ctl.text ? 31 : 22) : 0)
        TextMetrics { id: measure; text: ctl.text; font: controlText.font }
        implicitHeight: line.implicitHeight

        Row {
            id: line
            property real budget: Math.max(0, ctl.availableWidth - (ctl.glyph ? 46 : 20))
            x: ctl.alignStart ? 12 : Math.round((parent.width - width) / 2)
            y: Math.round((parent.height - height) / 2)
            spacing: 7

            UiIcon {
                visible: ctl.glyph !== ''
                glyph: ctl.glyph
                RotationAnimator on rotation {
                    running: ctl.spinning && ctl.visible
                    from: 0
                    to: 360
                    duration: 900
                    loops: Animation.Infinite
                }
                size: 20
                color: ctl.ink
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                visible: ctl.text !== ''
                width: Math.min(implicitWidth, line.budget)
                elide: Text.ElideRight
                textFormat: Text.PlainText
                id: controlText
                text: ctl.text
                color: ctl.ink
                font.family: T.family
                font.pixelSize: 14
                font.weight: ctl.alignStart ? Font.DemiBold : Font.Bold
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
}
