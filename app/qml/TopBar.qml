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
    readonly property string trackerHintText: trackerQueryText.length > 0
        ? T.t('Искать «') + trackerQueryText + T.t('» на The Pirate Bay')
        : T.t('Открыть поиск на The Pirate Bay')

    function openTracker() {
        if (app.search.trim().length > 0) {
            app.openTrackerSearch(app.search)
            return
        }
        if (app.page === 'show' && app.selectedOverview && app.selectedOverview.id) {
            app.openTrackerForShow(app.selectedOverview.id)
            return
        }
        if (app.page === 'player' && app.playerPanel && app.playerPanel.current) {
            app.openTrackerForCurrent()
            return
        }
        app.openTrackerSearch('')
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
        spacing: root.width < 950 ? 7 : 12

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
            visible: ['library', 'recent', 'movie', 'series', 'anime', 'continue'].includes(app.page)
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
            visible: ['library', 'recent', 'movie', 'series', 'anime', 'status', 'continue'].includes(app.page)
            glyph: 'folder_open'
            text: T.t('Папки библиотеки')
            implicitHeight: 42
            onClicked: root.foldersRequested()
        }

        // Поиск по всей библиотеке
        Rectangle {
            id: searchBox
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
                    placeholderText: T.t('Поиск по библиотеке')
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

        UiButton {
            objectName: 'tracker-search'
            implicitWidth: text ? 162 : 42
            implicitHeight: 42
            text: root.width >= 1050 ? 'The Pirate Bay' : ''
            Accessible.name: root.trackerHintText
            ToolTip.visible: hovered
            ToolTip.delay: 400
            ToolTip.text: root.trackerHintText
            glyph: 'open_in_new'
            onClicked: root.openTracker()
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

    Connections {
        target: app
        function onSearchChanged() {
            if (searchField.text !== app.search)
                searchField.text = app.search
        }
    }
}
