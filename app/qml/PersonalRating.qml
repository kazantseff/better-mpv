import QtQuick
import QtQuick.Layouts

RowLayout {
    id: rating
    property int score: 0
    signal picked(int value)
    spacing: 5
    Text {
        text: T.t('Моя оценка')
        color: T.ink
        font.family: T.family
        font.pixelSize: 15
        font.weight: Font.Bold
        Layout.rightMargin: 8
    }
    Repeater {
        model: 10
        UiButton {
            required property int index
            objectName: 'score-' + (index + 1)
            Layout.preferredWidth: 42
            implicitHeight: 38
            text: String(index + 1)
            primary: rating.score === index + 1
            Accessible.name: T.t('Моя оценка') + ' ' + text + '/10'
            onClicked: rating.picked(index + 1)
        }
    }
    IconButton {
        glyph: 'close'
        hint: T.t('Убрать оценку')
        flatStyle: true
        enabled: rating.score > 0
        onClicked: rating.picked(0)
    }
}
