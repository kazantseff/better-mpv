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

    LibraryEntry { id: manual; backlogMode: true }
    UiButton {
        id: addTitle
        objectName: 'backlog-add'
        anchors.right: parent.right
        glyph: 'add'
        text: T.t('Добавить на потом')
        primary: true
        onClicked: manual.begin('movie', '')
    }
    EmptyState {
        anchors.top: addTitle.bottom
        anchors.topMargin: 12
        visible: !picks.count
        width: parent.width
        iconName: 'bookmark_border'
        title: T.t('Список пока пуст')
        text: T.t('Добавьте фильм, сериал или аниме вручную или сохраните рекомендацию ChatGPT.')
        actions: [{label: T.t('Что посмотреть?'), glyph: 'auto_awesome', primary: true, action: 'discover'}]
        onActionTriggered: page.discover()
    }

    ListView {
        id: picks
        visible: count > 0
        anchors.fill: parent
        anchors.topMargin: addTitle.height + 16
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
