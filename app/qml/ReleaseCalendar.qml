import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: page
    readonly property var calendar: app.releases
    spacing: 14

    Timer {
        interval: 60000
        running: page.visible
        repeat: true
        onTriggered: page.calendar.refresh(false)
    }
    RowLayout {
        visible: dates.count > 0
        Text {
            Layout.fillWidth: true
            text: T.t('Ближайшие серии')
            font.family: T.display
            font.pixelSize: 24
            font.bold: true
            color: T.ink
        }
        UiButton {
            objectName: 'refresh-releases'
            text: page.calendar.busy ? T.t('Обновление…') : T.t('Обновить')
            glyph: 'refresh'
            spinning: page.calendar.busy
            enabled: app.features.online && !page.calendar.busy
            onClicked: page.calendar.refresh(true)
        }
    }
    EmptyState {
        visible: !dates.count
        Layout.fillWidth: true
        iconName: 'event'
        title: T.t('Вы пока не следите за сериалами')
        text: T.t('Откройте сериал или аниме и нажмите «Следить за выходом».')
        actions: [{label: T.t('Открыть библиотеку'), glyph: 'video_library', primary: true, action: 'library'}]
        onActionTriggered: app.navigate('library')
    }
    ListView {
        id: dates
        Layout.fillWidth: true
        Layout.fillHeight: true
        model: page.calendar.rows
        clip: true
        spacing: 6
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}
        property var expanded: ({})
        function toggle(key) {
            let next = Object.assign({}, expanded)
            if (next[key]) delete next[key]
            else next[key] = true
            expanded = next
        }
        function dateText(day, pattern) {
            return day ? new Date(day + 'T12:00:00').toLocaleDateString(Qt.locale(app.languageId), pattern) : ''
        }
        delegate: Rectangle {
            id: row
            required property int index
            required property var modelData
            readonly property int count: modelData.episodes.length
            readonly property bool opened: count > 1 && !!dates.expanded[modelData.key]
            readonly property string toggleHint: opened ? T.t('Свернуть расписание') : T.t('Показать расписание')
            width: dates.width - 12
            height: 76 + details.height
            radius: T.radius
            color: T.panel
            border.color: opened ? T.accentBorder : T.raised
            RowLayout {
                x: 1; y: 1
                width: parent.width - 2
                height: 74
                spacing: 8
                Button {
                    id: summary
                    objectName: 'release-summary-' + row.index
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.fillHeight: true
                    padding: 0
                    hoverEnabled: true
                    Accessible.name: [row.modelData.title, row.modelData.label, row.modelData.day,
                                      row.count > 1 ? row.toggleHint : T.t('Открыть')].join(' · ')
                    onClicked: row.count > 1 ? dates.toggle(row.modelData.key) : app.openShow(row.modelData.key)
                    background: Rectangle {
                        radius: T.radius
                        color: summary.hovered ? T.hover : T.transparent
                        border.color: summary.visualFocus ? T.accent : T.transparent
                    }
                    contentItem: RowLayout {
                        spacing: 16
                        Poster {
                            Layout.preferredWidth: 50
                            Layout.preferredHeight: 74
                            path: row.modelData.poster
                            imageRadius: T.radius
                            UiIcon {
                                visible: !parent.path
                                anchors.centerIn: parent
                                glyph: 'tv'
                                color: T.accent
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            spacing: 4
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: row.modelData.title
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.family: T.family
                                font.pixelSize: 17
                                font.weight: Font.DemiBold
                                color: T.ink
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                elide: Text.ElideRight
                                text: [row.modelData.label, row.modelData.note].filter(Boolean).join('  ·  ')
                                font.family: T.family
                                font.pixelSize: 14
                                color: T.muted
                            }
                        }
                        Text {
                            text: dates.dateText(row.modelData.day, 'ddd, d MMM yyyy') || T.t('Без даты')
                            font.family: T.family
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            color: row.count ? T.ink : T.muted
                        }
                    }
                }
                UiButton {
                    objectName: 'release-toggle-' + row.index
                    Layout.preferredWidth: 134
                    opacity: row.count > 1 ? 1 : 0
                    Accessible.ignored: row.count <= 1
                    enabled: row.count > 1
                    text: row.count + ' ' + T.plural(row.count, T.t('серия'), T.t('серии'), T.t('серий'))
                    glyph: row.opened ? 'expand_less' : 'expand_more'
                    ink: T.accent
                    flatStyle: true
                    Accessible.name: row.toggleHint + ' · ' + text
                    onClicked: dates.toggle(row.modelData.key)
                }
                IconButton {
                    glyph: 'notifications_off'
                    flatStyle: true
                    ink: T.muted
                    hint: T.t('Перестать следить')
                    onClicked: app.followReleases(row.modelData.key, false)
                }
                IconButton {
                    Layout.rightMargin: 8
                    flatStyle: true
                    glyph: 'chevron_right'
                    hint: T.t('Открыть')
                    onClicked: app.openShow(row.modelData.key)
                }
            }
            Column {
                id: details
                x: 66; y: 75
                width: parent.width - x - 16
                Repeater {
                    model: row.opened ? row.modelData.episodes.slice(1) : []
                    delegate: Item {
                        required property var modelData
                        width: details.width
                        height: 38
                        Rectangle { width: parent.width; height: 1; color: T.raised }
                        RowLayout {
                            anchors.fill: parent
                            spacing: 16
                            Text {
                                text: modelData.label
                                color: T.ink2
                                font.family: T.mono
                                font.pixelSize: 14
                            }
                            Text {
                                text: dates.dateText(modelData.day, 'dddd, d MMMM yyyy')
                                color: T.muted
                                font.family: T.family
                                font.pixelSize: 14
                            }
                            Item { Layout.fillWidth: true }
                        }
                    }
                }
            }
        }
    }
}
