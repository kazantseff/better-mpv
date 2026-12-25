import QtQuick
import QtQuick.Controls.Basic

Item {
    id: page
    signal discover()
    property string movingKey: ''

    LibraryEntry {
        id: entry
        onSaved: app.recommendations.setSaved(page.movingKey, false)
    }

    EmptyState {
        visible: !picks.count
        width: parent.width
        iconName: 'bookmark_border'
        title: T.t('Список пока пуст')
        text: T.t('Сохраните рекомендацию ChatGPT на потом. Она останется здесь после закрытия приложения.')
        actions: [{label: T.t('Что посмотреть?'), glyph: 'auto_awesome', primary: true, action: 'discover'}]
        onActionTriggered: page.discover()
    }

    ListView {
        id: picks
        visible: count > 0
        anchors.fill: parent
        clip: true
        spacing: 12
        bottomMargin: 28
        model: app.recommendations.backlog
        ScrollBar.vertical: ScrollBar {}
        delegate: PickCard {
            width: picks.width - 16
            inBacklog: true
            onAddRequested: {
                page.movingKey = modelData.key
                entry.beginPick(modelData)
            }
        }
    }
}
