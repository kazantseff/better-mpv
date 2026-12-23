import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    signal foldersRequested()

    implicitHeight: 96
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
        spacing: 12

        IconButton {
            visible: app.page === 'show'
            glyph: 'arrow_back'
            hint: 'Назад'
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
                text: app.page === 'library' && app.search.trim().length > 0 ? 'Поиск' : app.headerTitle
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

        UiButton {
            visible: ['library', 'recent', 'movie', 'series', 'anime', 'status', 'continue'].includes(app.page)
            glyph: 'folder_open'
            text: 'Папки библиотеки'
            implicitHeight: 42
            onClicked: root.foldersRequested()
        }

        // Поиск по всей библиотеке
        Rectangle {
            id: searchBox
            Layout.preferredWidth: Math.min(278, Math.max(170, root.width * 0.255))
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
                    placeholderText: 'Поиск по библиотеке'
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
                    hint: 'Очистить поиск'
                    flatStyle: true
                    onClicked: app.clearSearch()
                }
            }
        }

        IconButton {
            spinning: app.refreshBusy
            glyph: app.refreshBusy ? 'autorenew' : 'refresh'
            hint: app.refreshBusy ? 'Обновляю…' : 'Обновить данные'
            enabled: !app.refreshBusy
            onClicked: app.manualRefresh()
        }
        IconButton {
            objectName: 'theme-toggle'
            readonly property bool dark: app.themeId === 'dark'
            glyph: dark ? 'light_mode' : 'dark_mode'
            hint: dark ? 'Включить светлую тему' : 'Включить тёмную тему'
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
