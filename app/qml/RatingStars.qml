import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

RowLayout {
    id: rating
    required property int score
    property int preview: 0
    property bool compact: false
    signal picked(int value)
    spacing: 0
    Text {
        visible: !rating.compact
        Layout.rightMargin: 12
        text: T.t('Моя оценка')
        color: T.ink2
        font.family: T.family
        font.pixelSize: 14
        font.weight: Font.DemiBold
    }
    Repeater {
        model: 10
        Button {
            id: star
            required property int index
            readonly property int value: index + 1
            readonly property bool filled: value <= (rating.preview || rating.score)
            objectName: 'score-' + value
            Accessible.name: T.t('Моя оценка') + ' ' + value + '/10'
            Accessible.checked: value === rating.score
            Layout.preferredWidth: 24
            Layout.preferredHeight: 40
            hoverEnabled: true
            padding: 0
            onHoveredChanged: {
                if (hovered) rating.preview = value
                else if (rating.preview === value) rating.preview = 0
            }
            onClicked: rating.picked(value)
            background: Rectangle {
                radius: T.radius
                color: T.transparent
                border.color: star.visualFocus ? T.accent : T.transparent
            }
            contentItem: UiIcon {
                glyph: star.filled ? 'star' : 'star_border'
                color: star.filled ? T.gold : T.muted
                size: 21
                scale: star.hovered ? 1.15 : 1
                Behavior on scale { NumberAnimation { duration: T.speed } }
            }
        }
    }
    Text {
        Layout.leftMargin: 9
        Layout.preferredWidth: 43
        text: (rating.preview || rating.score || '–') + '/10'
        color: rating.preview || rating.score ? T.ink : T.muted
        font.family: T.mono
        font.pixelSize: 15
    }
    IconButton {
        objectName: 'clear-rating'
        visible: rating.score > 0
        implicitWidth: 32
        glyph: 'close'
        hint: T.t('Убрать оценку')
        ink: T.muted
        flatStyle: true
        onClicked: rating.picked(0)
    }
}
