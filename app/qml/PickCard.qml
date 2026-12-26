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
    property int revision: 0
    readonly property var details: {
        // Re-evaluate the cached result when a worker finishes or the metadata settings change.
        const refresh = [revision, app.languageId, app.features.online]
        return visible ? api.pickDetails(modelData.key, inBacklog ? -2 : requestIndex) : {}
    }
    readonly property var pick: Object.assign({}, modelData, details)
    Connections {
        target: card.api
        function onPickUpdated(key) { if (key === card.modelData.key) ++card.revision }
    }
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
        objectName: 'pick-poster-' + card.index
        path: card.details.posterUrl || ''
        title: card.modelData.title
        imageRadius: T.radius
        HoverHandler { id: posterHover }
        ToolTip.visible: posterHover.hovered && typographic && (!app.features.online || !!card.details.needsToken)
        ToolTip.text: !app.features.online ? T.t('Включите загрузку TMDB в настройках.') :
                      T.t('Для загрузки постеров нужен токен TMDB.')
        ToolTip.delay: 400
    }
    ColumnLayout {
        id: info
        x: 146
        y: 16
        width: parent.width - x - 16
        spacing: 6
        RowLayout {
            Text {
                visible: !card.inBacklog
                Layout.alignment: Qt.AlignTop
                text: '#' + (card.index + 1)
                color: T.accent
                font.family: T.mono
                font.pixelSize: 18
                font.bold: true
            }
            Copy {
                text: card.modelData.title
                color: T.ink
                font.bold: true
                font.pixelSize: 20
            }
            UiButton {
                id: priority
                objectName: 'priority-' + card.index
                visible: card.inBacklog
                Layout.alignment: Qt.AlignTop
                readonly property var labels: [T.t('Низкий приоритет'), T.t('Обычный приоритет'), T.t('Высокий приоритет')]
                readonly property int level: card.modelData.priority ?? 1
                implicitHeight: 34
                glyph: 'flag'
                ink: level === 2 ? T.accent : T.muted
                text: labels[level]
                flatStyle: true
                onClicked: menu.open()
                Popup {
                    id: menu
                    padding: 5
                    width: 235
                    x: priority.width - width
                    y: priority.mapToItem(null, 0, 0).y + height + 48 > priority.Window.height ? -height : priority.height
                    focus: true
                    background: Rectangle { radius: T.radius; color: T.panel; border.color: T.line }
                    contentItem: ColumnLayout {
                        Repeater {
                            model: menu.visible ? priority.labels : []
                            UiButton {
                                required property int index
                                required property string modelData
                                Layout.fillWidth: true
                                objectName: 'priority-level-' + index
                                text: modelData
                                flatStyle: true
                                checked: index === priority.level
                                onClicked: {
                                    const key = card.modelData.key
                                    const level = index
                                    const api = card.api
                                    menu.close()
                                    api.setPriority(key, level)
                                }
                            }
                        }
                    }
                }
            }
        }
        Copy {
            objectName: 'pick-info-' + card.index
            readonly property string kind: card.pick.kind === 'movie' ? T.t('Фильм') :
                                           card.pick.kind === 'anime' ? T.t('Аниме') : T.t('Сериал')
            text: [kind, card.pick.year, (card.pick.genres || []).join(', '), card.pick.rating]
                  .filter(value => !!value).join('  ·  ')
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
                visible: !!card.pick.url
                text: card.inBacklog ? 'TMDB' : ''
                ToolTip.visible: hovered && !card.inBacklog
                ToolTip.text: 'TMDB'
                Accessible.name: 'TMDB'
                glyph: 'open_in_new'
                flatStyle: true
                onClicked: Qt.openUrlExternally(card.pick.url)
            }
        }
    }
}
