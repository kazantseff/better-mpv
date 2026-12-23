import QtQuick
import QtQuick.Controls.Basic

Column {
    signal foldersRequested()
    id: libraryPage
    spacing: 20
    FilterBar { id: bar; visible: app.features.filters || app.features.collections || hasMissing; width: parent.width }
    GridView {
        width: parent.width
        height: Math.max(0, parent.height - (bar.visible ? bar.height + parent.spacing : 0))
        id: root
        readonly property bool hasShows: app.librarySize > 0
        readonly property bool single: app.librarySize === 1
        readonly property int gap: 20
        readonly property int columns: Math.max(2, Math.floor((width + gap) / (184 + gap)))
        readonly property real cardWidth: (width - (columns - 1) * gap) / columns

        model: app.libraryRows
        currentIndex: single ? 0 : -1
        cellWidth: single ? width : Math.max(1, Math.floor(width / columns))
        cellHeight: single && currentItem ? Math.max(1, currentItem.implicitHeight) : Math.ceil(cardWidth * 1.5) + 64 + gap
        // Небольшой запас строк без незавершённых делегатов при быстрой смене страниц.
        cacheBuffer: 0
        displayMarginBeginning: Math.round(cellHeight * 0.6)
        displayMarginEnd: displayMarginBeginning
        reuseItems: true
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        bottomMargin: 20
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded; width: 7 }

        Connections {
            target: app
            function onPageChanged() { root.positionViewAtBeginning() }
            function onFilterSelectionChanged() { root.positionViewAtBeginning() }
            function onSearchChanged() { root.positionViewAtBeginning() }
        }

        delegate: single ? feature : posters
        Component {
            id: feature
            HeroBanner {
                required property var showCard
                preview: true
                width: root.width
                show: showCard || ({})
            }
        }
        Component {
            id: posters
            Item {
                required property int index
                required property var showCard
                property bool pooled: false
                width: root.cellWidth
                height: root.cellHeight
                GridView.onPooled: pooled = true
                GridView.onReused: pooled = false
                PosterCard {
                    width: root.cardWidth
                    x: (parent.index % root.columns) * (width + root.gap - root.cellWidth)
                    show: parent.pooled ? ({}) : parent.showCard || ({})
                }
            }
        }

        readonly property bool filtered: Object.keys(app.filters).length > 0
        EmptyState {
            visible: !app.loading && !root.hasShows && root.filtered
            width: root.width; y: 0
            iconName: 'filter_list'
            title: app.probing ? T.t('Проверяю разрешение видео…') : T.t('Нет совпадений')
            text: app.probing ? T.t('Результаты появятся по мере проверки файлов.') : app.filters.collection ? T.t('Добавляйте фильмы и сериалы через их карточки или измените фильтры.') : T.t('Измените фильтры или поисковый запрос.')
            actions: [{label:T.t('Сбросить фильтры'), glyph:'close', primary:true, action:'clear'}]
            onActionTriggered: app.setFilter('', '')
        }

        EmptyState {
            visible: !app.loading && !root.hasShows && !root.filtered && app.search.trim().length > 0
            width: root.width
            y: 0
            iconName: 'search'
            title: T.t('Ничего не найдено')
            text: T.t('По запросу «') + app.search.trim() + T.t('» ничего не найдено.')
            actions: [
                { label: T.t('Искать на The Pirate Bay'), glyph: 'open_in_new', primary: true, action: 'tracker' },
                { label: T.t('Сбросить поиск'), glyph: 'close', action: 'clear' }
            ]
            onActionTriggered: function (action) { if (action === 'tracker') app.openTrackerSearch(app.search); else if (action === 'clear') app.clearSearch() }
        }

        EmptyState {
            visible: !app.loading && !root.hasShows && !root.filtered && app.search.trim().length === 0
            width: root.width
            y: 0
            iconName: app.page === 'anime' ? 'auto_awesome' : 'video_library'
            title: app.page === 'movie' ? T.t('Нет фильмов') : app.page === 'anime' ? T.t('Аниме пока не найдено') : (app.page === 'series' ? T.t('Сериалов пока не найдено') : T.t('Библиотека пуста'))
            text: T.t('Укажите папки с видео. Если вы уже добавили файлы в выбранные папки, пересканируйте библиотеку.')
            actions: [
                { label: T.t('Выбрать папки'), glyph: 'folder_open', primary: true, action: 'folders' },
                { label: T.t('Пересканировать'), glyph: 'refresh', action: 'rescan' },
                { label: 'The Pirate Bay', glyph: 'open_in_new', action: 'tracker' }
            ]
            onActionTriggered: function (action) {
                if (action === 'rescan') app.rescan()
                else if (action === 'tracker') app.openTrackerSearch('')
                else if (action === 'folders') libraryPage.foldersRequested()
            }
        }
    }
}
