import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    signal foldersRequested()
    signal recommendationsRequested()
    readonly property bool searchFocused: searchField.activeFocus

    readonly property bool narrow: width < 1110
    implicitHeight: 84
    readonly property string trackerQueryText: {
        let query = app.search.trim()
        if (query.length > 0) return query
        if (app.page === 'show' && app.selectedOverview && app.selectedOverview.id)
            return String(app.selectedOverview.displayTitle || app.selectedOverview.folder || '')
        if (app.page === 'player' && app.playerPanel && app.playerPanel.current)
            return String(app.playerPanel.current.showTitle || app.playerPanel.current.episodeTitle || '')
        return ''
    }

    function openTracker(tracker) {
        if (app.search.trim().length > 0) {
            app.openTrackerSearch(tracker, app.search)
            return
        }
        if (app.page === 'show' && app.selectedOverview && app.selectedOverview.id) {
            app.openTrackerForShow(tracker, app.selectedOverview.id)
            return
        }
        if (app.page === 'player' && app.playerPanel && app.playerPanel.current) {
            app.openTrackerForCurrent(tracker)
            return
        }
        app.openTrackerSearch(tracker, '')
    }

    component Tab: Button {
        id: tab
        required property string section
        property int count: -1
        readonly property bool chosen: app.navSection === section
        visible: section === 'continue' ? app.features.continuePage : app.features[section] !== false
        implicitHeight: 44
        padding: 0
        hoverEnabled: true
        Accessible.selected: chosen
        Accessible.name: text + (count >= 0 ? ' (' + count + ')' : '')
        ToolTip.visible: hovered && count >= 0
        ToolTip.delay: 600
        ToolTip.text: section === 'continue' && app.page === 'continue' ? app.headerSubtitle : Accessible.name
        onClicked: app.navigate(section)
        contentItem: Text {
            text: tab.text
            color: tab.chosen || tab.hovered ? T.ink : T.ink2
            verticalAlignment: Text.AlignVCenter
            font.family: T.family
            font.pixelSize: root.narrow ? 14 : 16
            font.weight: tab.chosen ? Font.ExtraBold : Font.DemiBold
            Behavior on color { ColorAnimation { duration: T.speed } }
        }
        background: Rectangle {
            color: T.transparent
            border.color: tab.visualFocus ? T.accent : T.transparent
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                width: 24; height: 3; radius: 2
                color: T.accent
                opacity: tab.chosen ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: T.speed } }
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        spacing: root.narrow ? 4 : 10
        Row {
            spacing: root.narrow ? 17 : 30
            Tab { section: 'continue'; text: T.t('Главная'); count: app.counts.continue }
            Tab { section: 'movie'; text: T.t('Фильмы'); count: app.counts.movie }
            Tab { section: 'series'; text: T.t('Сериалы'); count: app.counts.series }
            Tab { section: 'anime'; text: T.t('Аниме'); count: app.counts.anime }
            Tab { section: 'backlog'; text: T.t('На потом'); count: app.recommendations.backlogKeys.length }
            Tab { section: 'library'; text: T.t('Вся библиотека'); count: app.counts.all }
        }
        Item { Layout.fillWidth: true; Layout.minimumWidth: 12 }

        // Search the entire library
        Rectangle {
            id: searchBox
            objectName: 'search-box'
            Layout.fillWidth: true
            Layout.minimumWidth: 160
            Layout.maximumWidth: Layout.preferredWidth
            Layout.preferredWidth: root.narrow ? 190 : 276
            Layout.preferredHeight: 42
            Layout.alignment: Qt.AlignVCenter
            radius: height / 2
            color: T.panel
            border.width: 1
            border.color: searchField.activeFocus ? T.accent : T.line
            Behavior on border.color { ColorAnimation { duration: T.speed } }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 4
                spacing: 6

                UiIcon {
                    glyph: 'search'
                    size: 20
                    color: searchField.activeFocus ? T.ink : T.muted
                    Layout.alignment: Qt.AlignVCenter
                }
                TextField {
                    id: searchField
                    Component.onCompleted: text = app.search
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    leftPadding: 0
                    rightPadding: 0
                    topPadding: 0
                    bottomPadding: 0
                    background: Item {}
                    color: T.ink
                    placeholderText: searchBox.width < 252 ? T.t('Поиск') : T.t('Поиск по библиотеке')
                    placeholderTextColor: T.muted
                    font.family: T.family
                    font.pixelSize: 14
                    selectByMouse: true
                    selectionColor: T.accent
                    selectedTextColor: T.accentInk
                    verticalAlignment: TextInput.AlignVCenter
                    onTextEdited: app.setSearch(text)
                    Keys.onEscapePressed: {
                        if (app.search.length > 0) {
                            app.clearSearch()
                            focus = false
                        }
                    }
                }
                IconButton {
                    visible: app.search.length > 0
                    Layout.preferredWidth: 34
                    Layout.preferredHeight: 34
                    implicitWidth: 34
                    implicitHeight: 34
                    glyph: 'close'
                    hint: T.t('Очистить поиск')
                    flatStyle: true
                    onClicked: app.clearSearch()
                }
                Rectangle { width: 1; height: 18; color: T.line }
                IconButton {
                    objectName: 'tracker-menu'
                    glyph: 'open_in_new'
                    flatStyle: true
                    implicitWidth: 36; implicitHeight: 34
                    ink: T.muted
                    hint: T.t('Поиск на сайтах')
                    onClicked: trackers.open()
                    Popup {
                        id: trackers
                        y: parent.height + 8
                        x: parent.width - width
                        width: 204; padding: 6
                        focus: true
                        background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
                        contentItem: ColumnLayout {
                            spacing: 2
                            TrackerButton {
                                objectName: 'tracker-search'
                                text: 'The Pirate Bay'
                                onClicked: { trackers.close(); root.openTracker('piratebay') }
                            }
                            TrackerButton {
                                objectName: 'rutracker-search'
                                text: 'RuTracker'
                                onClicked: { trackers.close(); root.openTracker('rutracker') }
                            }
                        }
                    }
                }
            }
        }

        ImportTitle {
            visible: ['library', 'movie', 'series', 'anime', 'continue'].includes(app.page)
            onFoldersRequested: root.foldersRequested()
        }
        IconButton {
            objectName: 'entry-add'
            visible: ['library', 'movie', 'series', 'anime', 'continue'].includes(app.page)
            glyph: 'add'
            hint: T.t('Добавить без файла')
            flatStyle: true
            onClicked: entry.begin(app.page, app.search.trim())
        }
        LibraryEntry { id: entry }

        IconButton {
            objectName: 'recommendations-open'
            flatStyle: true
            glyph: 'auto_awesome'
            ink: T.accent
            hint: T.t('Что посмотреть?')
            onClicked: root.recommendationsRequested()
        }

        IconButton {
            iconOnly: true
            flatStyle: true
            hint: text
            visible: ['library', 'movie', 'series', 'anime', 'status', 'continue'].includes(app.page)
            glyph: 'folder_open'
            text: T.t('Папки библиотеки')
            implicitHeight: 42
            onClicked: root.foldersRequested()
        }
    }

    component TrackerButton: IconButton {
        Layout.fillWidth: true
        flatStyle: true
        alignStart: true
        glyph: 'open_in_new'
        hint: root.trackerQueryText.length > 0
            ? T.t('Искать «%2» на %1').arg(text).arg(root.trackerQueryText)
            : T.t('Открыть поиск на %1').arg(text)
    }

    Connections {
        target: app
        function onSearchChanged() {
            if (searchField.text !== app.search)
                searchField.text = app.search
        }
    }
}
