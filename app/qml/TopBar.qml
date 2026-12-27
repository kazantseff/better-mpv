import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    signal foldersRequested()
    signal recommendationsRequested()
    readonly property bool searchFocused: searchField.activeFocus

    implicitHeight: 96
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

    Rectangle {
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 16
        width: parent.width
        height: 1
        color: T.ink
    }

    RowLayout {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: -8
        spacing: root.width < 1120 ? 7 : 12

        IconButton {
            visible: app.page === 'show'
            glyph: 'arrow_back'
            hint: T.t('Назад')
            flatStyle: true
            onClicked: app.goBack()
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 120
            spacing: 2

            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: app.page === 'library' && app.search.trim().length > 0 ? T.t('Поиск') : app.headerTitle
                color: T.ink
                font.family: T.display
                font.capitalization: Font.AllUppercase
                font.pixelSize: root.width < 980 ? 30 : 35
                fontSizeMode: Text.HorizontalFit
                minimumPixelSize: 25
                font.weight: Font.Bold
                font.letterSpacing: -0.8
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: app.headerSubtitle
                color: T.muted
                font.family: T.mono
                font.pixelSize: 13
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        IconButton {
            objectName: 'entry-add'
            visible: ['library', 'movie', 'series', 'anime', 'continue'].includes(app.page)
            glyph: 'add'
            hint: T.t('Добавить без файла')
            primary: true
            onClicked: entry.begin(app.page, app.search.trim())
        }
        LibraryEntry { id: entry }

        IconButton {
            objectName: 'recommendations-open'
            glyph: 'auto_awesome'
            ink: T.accent
            hint: T.t('Что посмотреть?')
            onClicked: root.recommendationsRequested()
        }

        UiButton {
            visible: ['library', 'movie', 'series', 'anime', 'status', 'continue'].includes(app.page)
            glyph: root.width < 890 ? '' : 'folder_open'
            text: T.t('Папки библиотеки')
            implicitHeight: 42
            onClicked: root.foldersRequested()
        }

        // Search the entire library
        Rectangle {
            id: searchBox
            Layout.fillWidth: true
            Layout.minimumWidth: 140
            Layout.maximumWidth: Layout.preferredWidth
            Layout.preferredWidth: Math.min(278, Math.max(170, root.width * 0.23))
            Layout.preferredHeight: 42
            Layout.alignment: Qt.AlignVCenter
            radius: T.radius
            color: T.panel
            border.width: 1
            border.color: searchField.activeFocus ? T.accent : T.line
            Behavior on border.color { ColorAnimation { duration: T.speed } }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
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
                    placeholderText: searchBox.width < 190 ? T.t('Поиск') : T.t('Поиск по библиотеке')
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
            }
        }

        TrackerButton {
            objectName: 'tracker-search'
            site: 'The Pirate Bay'
            compactName: 'TPB'
            onClicked: root.openTracker('piratebay')
        }
        TrackerButton {
            objectName: 'rutracker-search'
            site: 'RuTracker'
            onClicked: root.openTracker('rutracker')
        }
        IconButton {
            spinning: app.refreshBusy
            glyph: app.refreshBusy ? 'autorenew' : 'refresh'
            hint: app.refreshBusy ? T.t('Обновляю…') : T.t('Обновить данные')
            enabled: !app.refreshBusy
            onClicked: app.manualRefresh()
        }
        IconButton {
            objectName: 'theme-toggle'
            readonly property bool dark: app.themeId === 'dark'
            glyph: dark ? 'light_mode' : 'dark_mode'
            hint: dark ? T.t('Включить светлую тему') : T.t('Включить тёмную тему')
            ink: T.accent
            onClicked: app.setTheme(dark ? 'light' : 'dark')
        }
    }

    component TrackerButton: IconButton {
        required property string site
        property string compactName: site
        readonly property bool compact: root.width < 1050
        text: compact ? compactName : site
        glyph: compact ? '' : 'open_in_new'
        implicitWidth: Math.ceil(contentItem.implicitWidth) + 28
        hint: root.trackerQueryText.length > 0
            ? T.t('Искать «%2» на %1').arg(site).arg(root.trackerQueryText)
            : T.t('Открыть поиск на %1').arg(site)
    }

    Connections {
        target: app
        function onSearchChanged() {
            if (searchField.text !== app.search)
                searchField.text = app.search
        }
    }
}
