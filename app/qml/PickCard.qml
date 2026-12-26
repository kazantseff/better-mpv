import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: card
    required property var modelData
    required property int index
    property bool inBacklog: false
    property int requestIndex: -1
    readonly property var api: app.recommendations
    readonly property bool saved: api.backlogKeys.includes(modelData.key)
    signal addRequested()
    component Copy: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: T.muted
        font.family: T.family
        font.pixelSize: 14
    }
    height: Math.max(168, info.implicitHeight) + 32
    radius: T.radiusLg
    color: T.panel
    border.color: T.line
    Poster {
        x: 16
        y: 16
        width: 112
        height: 168
        hue: card.index
        path: app.features.online ? card.modelData.poster : ''
        title: card.modelData.title
        imageRadius: T.radius
    }
    ColumnLayout {
        id: info
        x: 146
        y: 16
        width: parent.width - x - 16
        spacing: 6
        Copy {
            text: card.modelData.title
            color: T.ink
            font.bold: true
            font.pixelSize: 20
        }
        Copy {
            text: (card.modelData.kind === 'movie' ? T.t('Фильм') :
                   card.modelData.kind === 'anime' ? T.t('Аниме') : T.t('Сериал')) +
                  (card.modelData.year ? '  ·  ' + card.modelData.year : '') + '     ' + card.modelData.rating
            font.weight: Font.Bold
        }
        Copy { visible: !!text; text: card.modelData.synopsis; color: T.ink2 }
        Copy { visible: !!text; text: card.modelData.why; color: T.ink; font.weight: Font.DemiBold }
        RowLayout {
            UiButton {
                visible: !card.inBacklog
                glyph: 'thumb_up'
                text: card.width >= 820 ? T.t('Больше похожего') : ''
                Accessible.name: T.t('Больше похожего')
                checked: card.api.state.votes[card.modelData.key] === 1
                onClicked: card.api.rate(card.index, 1, card.requestIndex)
            }
            UiButton {
                visible: !card.inBacklog
                glyph: 'thumb_down'
                text: card.width >= 820 ? T.t('Не для меня') : ''
                Accessible.name: T.t('Не для меня')
                checked: card.api.state.votes[card.modelData.key] === -1
                onClicked: card.api.rate(card.index, -1, card.requestIndex)
            }
            Item { Layout.fillWidth: true }
            UiButton {
                objectName: 'save-pick-' + card.index
                glyph: card.saved ? 'bookmark' : 'bookmark_border'
                checked: card.saved && !card.inBacklog
                text: card.inBacklog ? T.t('Убрать из списка') : card.saved ? T.t('Сохранено') : T.t('На потом')
                onClicked: card.api.setSaved(card.modelData.key, !card.saved, card.requestIndex)
            }
            UiButton {
                objectName: 'entry-pick-' + card.index
                glyph: 'add'
                text: card.inBacklog ? T.t('Перенести в библиотеку') : T.t('В библиотеку')
                onClicked: card.addRequested()
            }
            UiButton {
                visible: !!card.modelData.url
                text: card.inBacklog ? 'TMDB' : ''
                ToolTip.visible: hovered && !card.inBacklog
                ToolTip.text: 'TMDB'
                Accessible.name: 'TMDB'
                glyph: 'open_in_new'
                flatStyle: true
                onClicked: Qt.openUrlExternally(card.modelData.url)
            }
        }
    }
}
