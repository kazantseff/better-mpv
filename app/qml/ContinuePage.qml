import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    signal foldersRequested()

    readonly property bool hasShows: app.counts.continue > 0
    readonly property int otherCount: Math.max(0, app.counts.continue - 1)
    property int continueRevision: 0
    property int libraryRevision: 0
    Connections {
        target: app
        function onContinueShowsChanged() { page.continueRevision++ }
        function onLibraryShowsChanged() { page.libraryRevision++ }
    }
    function continueAt(index, revision) { return app.continueCard(index) }
    function libraryAt(index, revision) { return app.libraryCard(index) }

    // Filters apply only to the library. Hide a lone result if it just repeats the hero.
    readonly property bool browse: !app.libraryError && library.count > 0 &&
        (library.count > 1 || !hasShows || libraryAt(0, libraryRevision).id !== app.latestCard.id)

    spacing: 0

    // Library loading error
    EmptyState {
        visible: !app.loading && app.libraryError.length > 0 && !page.hasShows
        Layout.fillWidth: true
        iconName: 'error_outline'
        title: T.t('Не удалось загрузить библиотеку')
        text: app.libraryError
        hint: T.t('Проверьте пути в разделе «Папки библиотеки».')
        actions: [{ label: T.t('Повторить'), glyph: 'refresh', primary: true, action: 'retry' }]
        onActionTriggered: function (action) { if (action === 'retry') app.manualRefresh() }
    }

    // Empty state
    EmptyState {
        visible: !app.loading && app.libraryError.length === 0 && !page.hasShows
        Layout.fillWidth: true
        hasShelf: page.browse
        iconName: 'history'
        title: app.counts.all > 0 ? T.t('Пока нечего продолжить') : T.t('Библиотека пуста')
        text: app.counts.all > 0
              ? T.t('Запустите видео из библиотеки или откройте файл в mpv — прогресс появится здесь автоматически.')
              : T.t('Проверьте папки с видео. Когда начнёте просмотр, здесь появится кнопка «Продолжить».')
        actions: [
            { label: T.t('Открыть библиотеку'), glyph: 'video_library', primary: app.counts.all > 0, action: 'library' },
            { label: T.t('Выбрать папки'), glyph: 'folder_open', primary: !app.counts.all, action: 'folders' }
        ]
        onActionTriggered: function (action) {
            if (action === 'library') app.navigate('library')
            else if (action === 'folders') page.foldersRequested()
        }
    }

    // Most recent series
    HeroBanner {
        visible: page.hasShows
        Layout.fillWidth: true
        hasShelf: page.browse || page.otherCount > 0
        show: app.latestCard
    }

    component Shelf: ColumnLayout {
        id: shelf
        required property int count
        required property int columns
        required property string caption
        required property Component tile
        property int offset: 0
        readonly property int last: Math.max(0, count - columns)
        readonly property real cardWidth: (width - (columns - 1) * cardsRow.spacing) / columns
        onLastChanged: offset = Math.min(offset, last)

        Layout.fillWidth: true
        Layout.leftMargin: Window.window.sideGap
        Layout.rightMargin: Window.window.sideGap
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Text {
                Layout.fillWidth: true
                text: shelf.caption
                color: T.ink
                font.family: T.family
                font.pixelSize: 23
                font.weight: Font.Bold
                font.letterSpacing: -0.4
            }
            IconButton {
                visible: shelf.last > 0
                objectName: shelf.objectName + '-previous'
                glyph: 'chevron_left'
                hint: T.t('Назад')
                flatStyle: true
                enabled: shelf.offset > 0
                onClicked: shelf.offset = Math.max(0, shelf.offset - 1)
            }
            IconButton {
                visible: shelf.last > 0
                objectName: shelf.objectName + '-next'
                glyph: 'chevron_right'
                hint: T.t('Далее')
                flatStyle: true
                enabled: shelf.offset < shelf.last
                onClicked: shelf.offset = shelf.offset + 1
            }
        }

        Row {
            id: cardsRow
            Layout.fillWidth: true
            spacing: 18

            Repeater {
                model: shelf.visible ? Math.min(shelf.columns, shelf.count) : 0
                delegate: shelf.tile
            }
        }
    }

    Shelf {
        id: started
        objectName: 'home-started'
        visible: page.otherCount > 0
        caption: T.t('Ещё смотрите')
        count: page.otherCount
        columns: Math.max(3, Math.floor(width / 330))
        tile: ResumeCard {
            required property int index
            show: page.continueAt(started.offset + 1 + index, page.continueRevision)
            width: started.cardWidth
        }
    }

    Shelf {
        id: library
        objectName: 'home-library'
        visible: page.browse && (page.hasShows || !app.loading)
        Layout.topMargin: started.visible ? 34 : page.hasShows ? 0 : 14
        caption: T.t('Из библиотеки')
        count: app.playableLibrarySize
        columns: Math.max(4, Math.floor(width / 176))
        tile: PosterCard {
            required property int index
            objectName: 'home-poster-' + index
            show: page.libraryAt(library.offset + index, page.libraryRevision)
            width: library.cardWidth
        }
    }
}
