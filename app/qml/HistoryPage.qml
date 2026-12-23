import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ListView {
    id: list
    readonly property var log: app.history
    model: log.rows
    property real savedY: 0
    onMovementEnded: savedY = contentY
    onModelChanged: Qt.callLater(restorePosition)
    function restorePosition() {
        if (!moving && savedY > 0) contentY = Math.min(savedY, Math.max(0, contentHeight - height))
    }
    clip: true; reuseItems: true; bottomMargin: 24
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    EmptyState {
        visible: !list.count; width: list.width
        title: T.t('История пока пуста'); iconName: 'schedule'
        text: T.t('Здесь появятся сеансы просмотра из библиотеки. Ручные отметки в историю не попадают.')
        actions: [{label:T.t('Открыть библиотеку'), glyph:'video_library', primary:true, action:'open'}]
        onActionTriggered: app.navigate('library')
    }
    delegate: Item {
        id: entry
        required property int index
        required property var modelData
        readonly property bool first: !index || list.log.rows[index - 1]?.day !== modelData.day
        width: list.width - 12; height: first ? (index ? 158 : 146) : 100
        Text {
            y: entry.index ? 12 : 0
            visible: entry.first
            text: entry.modelData.day; color: T.ink; font.family: T.family; font.pixelSize: 21; font.weight: Font.DemiBold
        }
        RowLayout {
            anchors.bottom: parent.bottom; width: parent.width; height: 100; spacing: 16
            Text { text: entry.modelData.clock; color: T.muted; font.family: T.mono; font.pixelSize: 16 }
            Item {
                Layout.preferredWidth: 24; Layout.fillHeight: true
                Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 2; height: parent.height; color: T.raised }
                Rectangle { anchors.centerIn: parent; width: 12; height: 12; radius: 6; color: entry.modelData.finished ? T.green : T.accent }
            }
            Button {
                id: card
                Layout.fillWidth: true; Layout.preferredHeight: 90; padding: 0
                enabled: entry.modelData.available
                Accessible.name: entry.modelData.title + ' ' + entry.modelData.label
                onClicked: app.openShow(entry.modelData.series)
                background: Rectangle {
                    radius: T.radius; color: card.hovered ? T.hover : T.panel
                    border.color: card.visualFocus ? T.accent : T.raised
                }
                contentItem: RowLayout {
                    spacing: 18
                    Poster {
                        Layout.preferredWidth: 60; Layout.preferredHeight: 90
                        path: entry.modelData.poster; imageRadius: 10
                        UiIcon { visible: !parent.path; anchors.centerIn: parent; glyph: 'movie'; color: T.accent }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true; textFormat: Text.PlainText
                            text: entry.modelData.title; color: T.ink; font.family: T.family
                            font.pixelSize: 18; font.weight: Font.DemiBold; elide: Text.ElideRight
                        }
                        Text {
                            Layout.fillWidth: true; textFormat: Text.PlainText
                            text: entry.modelData.label + (card.enabled ? '' : T.t('   ·   Нет в библиотеке'))
                            color: T.muted; font.family: T.family; font.pixelSize: 14; elide: Text.ElideRight
                        }
                    }
                    Tag { visible: entry.modelData.finished; text: T.t('Досмотрено'); ink: T.green }
                    Text { text: entry.modelData.duration; color: T.ink2; font.family: T.family; font.pixelSize: 16 }
                    UiIcon { Layout.rightMargin: 16; glyph: card.enabled ? 'chevron_right' : ''; color: T.muted }
                }
            }
        }
    }
    footer: UiButton { visible: list.log.more; text: T.t('Показать ещё'); onClicked: app.moreHistory() }
}
