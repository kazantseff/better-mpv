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
    // Store expansion by file and day, independent of scrolling and live updates.
    property var expanded: ({})
    function toggle(key) {
        const next = Object.assign({}, expanded)
        if (next[key]) delete next[key]
        else next[key] = true
        expanded = next
    }

    Popup {
        id: removal
        property var row: ({})
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(560, parent.width - 48)
        padding: 24
        modal: true
        focus: true
        onOpened: cancel.forceActiveFocus()
        background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                text: T.t('Удалить из истории')
                color: T.ink; font.family: T.family; font.pixelSize: 22; font.bold: true
            }
            Text {
                Layout.fillWidth: true
                text: [removal.row.title, removal.row.label].filter(Boolean).join(' · ')
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                maximumLineCount: 4
                elide: Text.ElideRight
                color: T.ink; font.family: T.family; font.pixelSize: 16
            }
            RadioButton {
                id: daily
                text: T.t('Сеансы за этот день') + ' · ' + (removal.row.day || '')
                font.family: T.family; font.pixelSize: 15
            }
            RadioButton {
                id: whole
                objectName: 'history-all'
                text: removal.row.movie ? T.t('Вся история этого фильма') :
                                          T.t('Вся история этого названия, включая все серии')
                font.family: T.family; font.pixelSize: 15
            }
            Text {
                Layout.fillWidth: true
                text: T.t('История будет удалена навсегда. Файлы и прогресс просмотра сохранятся.')
                wrapMode: Text.Wrap
                color: T.muted; font.family: T.family; font.pixelSize: 15
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                UiButton { id: cancel; text: T.t('Отмена'); onClicked: removal.close() }
                UiButton {
                    objectName: 'history-confirm'
                    text: T.t('Удалить')
                    ink: T.danger
                    onClicked: {
                        const row = removal.row
                        removal.close()
                        app.removeHistory(row.key, row.historySeries, whole.checked)
                    }
                }
            }
        }
    }

    delegate: Item {
        id: entry
        required property int index
        required property var modelData
        readonly property bool first: !index || list.log.rows[index - 1]?.day !== modelData.day
        readonly property bool opened: !!list.expanded[modelData.key]
        readonly property int count: modelData.sessions.length
        readonly property string countText: count + ' ' + T.plural(count, T.t('сеанс'), T.t('сеанса'), T.t('сеансов'))
        readonly property string toggleLabel: opened ? T.t('Свернуть сеансы') : T.t('Показать сеансы')
        readonly property int heading: first ? (index ? 56 : 42) : 0
        width: list.width - 12
        height: heading + card.height + 10

        Text {
            y: entry.index ? 12 : 0
            visible: entry.first
            text: entry.modelData.day
            color: T.ink; font.family: T.family; font.pixelSize: 21; font.weight: Font.DemiBold
        }
        Text {
            y: entry.heading + 38 - height / 2
            text: entry.modelData.clock
            color: T.muted; font.family: T.mono; font.pixelSize: 16
            HoverHandler { id: clockHover }
            ToolTip.visible: clockHover.hovered
            ToolTip.text: T.t('Первый запуск')
        }
        Rectangle {
            x: 70; y: entry.heading
            width: 2; height: card.height + 10
            color: T.raised
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 32; width: 12; height: 12; radius: 6
                color: entry.modelData.finished ? T.green : T.accent
            }
        }

        Rectangle {
            id: card
            x: 98; y: entry.heading
            width: parent.width - x
            height: 76 + details.height
            radius: T.radius
            color: T.panel
            border.color: entry.opened ? T.accentBorder : T.raised
            Rectangle {
                x: 1; y: 1; width: parent.width - 2; height: 74
                radius: T.radius
                color: summary.hovered ? T.hover : T.transparent
            }
            RowLayout {
                x: 1; y: 1
                width: parent.width - 2; height: 74
                spacing: 10
                Button {
                    id: summary
                    objectName: 'history-summary-' + entry.index
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.fillHeight: true
                    padding: 0
                    hoverEnabled: true
                    readonly property bool direct: entry.count === 1 && entry.modelData.available
                    Accessible.name: [entry.modelData.title, entry.modelData.label, entry.countText,
                                      direct ? T.t('Открыть') : entry.toggleLabel].join(' · ')
                    onClicked: direct ? app.openShow(entry.modelData.series) : list.toggle(entry.modelData.key)
                    background: Rectangle {
                        radius: T.radius
                        color: T.transparent
                        border.color: summary.visualFocus ? T.accent : T.transparent
                    }
                    contentItem: RowLayout {
                        spacing: 16
                        Poster {
                            Layout.preferredWidth: 50; Layout.preferredHeight: 74
                            path: entry.modelData.poster; imageRadius: T.radius
                            UiIcon {
                                visible: !parent.path; anchors.centerIn: parent
                                glyph: 'movie'; color: T.accent
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                            Text {
                                Layout.fillWidth: true; Layout.minimumWidth: 0
                                textFormat: Text.PlainText
                                text: entry.modelData.title
                                color: T.ink; font.family: T.family
                                font.pixelSize: 17; font.weight: Font.DemiBold; elide: Text.ElideRight
                            }
                            Text {
                                Layout.fillWidth: true; Layout.minimumWidth: 0
                                textFormat: Text.PlainText
                                text: entry.modelData.label + (entry.modelData.available ? '' : T.t('   ·   Нет в библиотеке'))
                                color: T.muted; font.family: T.family; font.pixelSize: 14; elide: Text.ElideRight
                            }
                        }
                        Tag { visible: entry.modelData.finished; text: T.t('Досмотрено'); ink: T.green }
                        Text {
                            text: entry.modelData.duration
                            color: T.ink; font.family: T.mono; font.pixelSize: 15
                        }
                    }
                }
                Button {
                    id: toggle
                    objectName: 'history-toggle-' + entry.index
                    Layout.preferredWidth: 124; Layout.preferredHeight: 36
                    hoverEnabled: true
                    Accessible.name: entry.toggleLabel + ' · ' + entry.countText
                    ToolTip.visible: hovered
                    ToolTip.delay: 450
                    ToolTip.text: entry.toggleLabel
                    onClicked: list.toggle(entry.modelData.key)
                    background: Rectangle {
                        radius: T.radius
                        color: toggle.hovered ? T.hover : entry.opened ? T.tint : T.transparent
                        border.color: toggle.visualFocus ? T.accent : T.transparent
                    }
                    contentItem: RowLayout {
                        spacing: 4
                        Text {
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignRight
                            text: entry.countText; color: T.accent
                            font.family: T.family; font.pixelSize: 14; font.weight: Font.DemiBold
                        }
                        UiIcon { glyph: entry.opened ? 'expand_less' : 'expand_more'; color: T.accent }
                    }
                }
                IconButton {
                    objectName: 'history-delete-' + entry.index
                    flatStyle: true; glyph: 'delete_outline'
                    ink: hovered ? T.danger : T.muted
                    hint: T.t('Удалить из истории')
                    onClicked: {
                        removal.row = entry.modelData
                        daily.checked = true
                        removal.open()
                    }
                }
                IconButton {
                    objectName: 'history-open-' + entry.index
                    Layout.rightMargin: 8
                    flatStyle: true; glyph: 'chevron_right'
                    enabled: entry.modelData.available
                    opacity: enabled ? 1 : 0
                    hint: T.t('Открыть')
                    onClicked: app.openShow(entry.modelData.series)
                }
            }

            Column {
                id: details
                x: 16; y: 75; width: parent.width - 32
                Repeater {
                    model: entry.opened ? entry.modelData.sessions : []
                    delegate: Item {
                        id: session
                        required property var modelData
                        required property int index
                        objectName: 'history-session-' + entry.index + '-' + index
                        width: details.width; height: 38
                        Rectangle { width: parent.width; height: 1; color: T.raised }
                        RowLayout {
                            anchors.fill: parent
                            anchors.rightMargin: card.width - summary.width - details.x - 1
                            spacing: 12
                            UiIcon { glyph: 'schedule'; size: 17; color: T.muted }
                            Text {
                                text: session.modelData.clock
                                color: T.ink2; font.family: T.mono; font.pixelSize: 14
                            }
                            Item { Layout.fillWidth: true }
                            Text {
                                visible: session.modelData.finished
                                text: T.t('Досмотрено')
                                color: T.green; font.family: T.family; font.pixelSize: 13
                            }
                            Text {
                                text: session.modelData.duration
                                color: T.ink2; font.family: T.mono; font.pixelSize: 14
                            }
                        }
                    }
                }
            }
        }
    }
    footer: UiButton { visible: list.log.more; text: T.t('Показать ещё'); onClicked: app.moreHistory() }
}
