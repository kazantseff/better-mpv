import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Column {
    signal foldersRequested()
    id: libraryPage
    spacing: 20
    property var selected: []
    readonly property bool searching: app.search.trim().length > 0
    readonly property bool selecting: selected.length > 0

    function includesTitle(key) {
        return selected.some(item => item.id === key)
    }
    function toggle(title) {
        selected = includesTitle(title.id) ? selected.filter(item => item.id !== title.id)
                                           : selected.concat([title])
    }
    function resetSelection() {
        actions.close()
        selected = []
    }

    FilterBar {
        id: bar
        visible: !libraryPage.searching && !libraryPage.selecting &&
                 (app.features.filters || app.features.collections || hasMissing)
        width: parent.width
    }
    RowLayout {
        id: selectionBar
        visible: libraryPage.selecting
        width: parent.width
        spacing: 12
        Text {
            Layout.fillWidth: true
            text: T.t('Выбрано: ') + libraryPage.selected.length
            color: T.ink; font.family: T.family; font.pixelSize: 16; font.weight: Font.DemiBold
        }
        UiButton {
            objectName: 'cancel-selection'
            implicitHeight: 39
            text: T.t('Отмена')
            onClicked: libraryPage.resetSelection()
        }
        UiButton {
            objectName: 'remove-selected'
            implicitHeight: 39
            text: T.t('Убрать выбранные')
            glyph: 'delete_outline'; ink: T.danger
            onClicked: removal.ask(libraryPage.selected)
        }
    }

    RemoveTitles { id: removal }
    LibraryEntry { id: editor }
    Popup {
        id: actions
        parent: Overlay.overlay
        property var target: ({})
        readonly property bool chosen: libraryPage.includesTitle(target.id)
        function remove() {
            if (target.fileless) {
                close()
                editor.begin(target.kind, target.folder, target, false, true)
            } else if (target.missing) {
                close()
                removal.ask(chosen ? libraryPage.selected : [{id: target.id, title: target.displayTitle}])
            }
        }
        padding: 6; margins: 8; focus: true
        width: contentItem.implicitWidth + 2 * padding
        background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.raisedHover }
        onOpened: (target.missing ? selectTitle : details).forceActiveFocus()
        contentItem: ColumnLayout {
            spacing: 2
            Keys.onDeletePressed: actions.remove()
            RatingStars {
                Layout.leftMargin: 8
                Layout.rightMargin: 8
                compact: true
                score: actions.target.personalRating || 0
                onPicked: value => {
                    actions.close()
                    app.rateTitle(actions.target.id, value)
                }
            }
            UiButton {
                id: details
                objectName: 'card-details'
                Layout.fillWidth: true
                flatStyle: true; alignStart: true
                text: T.t('Подробнее')
                glyph: 'info'
                onClicked: {
                    actions.close()
                    app.openShow(actions.target.id)
                }
            }
            UiButton {
                objectName: 'card-follow'
                readonly property bool following: app.following.includes(actions.target.id)
                visible: !!actions.target.id && actions.target.kind !== 'movie' &&
                         !(actions.target.tmdbRef || '').startsWith('movie:')
                Layout.fillWidth: true
                flatStyle: true; alignStart: true
                text: following ? T.t('Перестать следить') : T.t('Следить за выходом')
                glyph: following ? 'notifications_active' : 'notifications_none'
                onClicked: {
                    actions.close()
                    app.followReleases(actions.target.id, !following)
                }
            }
            UiButton {
                objectName: 'card-edit'
                visible: !!actions.target.fileless
                Layout.fillWidth: true
                flatStyle: true; alignStart: true
                text: T.t('Изменить запись')
                glyph: 'edit'
                onClicked: {
                    actions.close()
                    editor.begin(actions.target.kind, actions.target.folder, actions.target)
                }
            }
            UiButton {
                id: selectTitle
                visible: !!actions.target.missing
                objectName: 'select-missing'
                Layout.fillWidth: true
                flatStyle: true; alignStart: true
                text: actions.chosen ? T.t('Снять выделение') : T.t('Выбрать')
                glyph: actions.chosen ? 'check_box' : 'check_box_outline_blank'
                onClicked: {
                    actions.close()
                    libraryPage.toggle({id: actions.target.id, title: actions.target.displayTitle})
                }
            }
            UiButton {
                visible: !!actions.target.missing || !!actions.target.fileless
                objectName: actions.target.fileless ? 'card-remove' : 'remove-missing'
                Layout.fillWidth: true
                flatStyle: true; alignStart: true
                text: actions.chosen && libraryPage.selected.length > 1
                      ? T.t('Убрать выбранные') : T.t('Убрать из библиотеки')
                glyph: 'delete_outline'; ink: T.danger
                onClicked: actions.remove()
            }
        }
    }

    component CardActions: MouseArea {
        id: area
        required property var card
        property real highlightHeight: height
        anchors.fill: parent
        visible: !!card.id && (!libraryPage.selecting || !!card.missing)
        objectName: (card.missing ? 'missing-card-' : 'library-card-') + (card.id || '')
        readonly property bool chosen: libraryPage.includesTitle(card.id)
        acceptedButtons: libraryPage.selecting ? Qt.LeftButton | Qt.RightButton : Qt.RightButton
        cursorShape: Qt.PointingHandCursor
        onClicked: function(mouse) {
            const title = {id: card.id, title: card.displayTitle}
            if (mouse.button === Qt.LeftButton) {
                libraryPage.toggle(title)
                return
            }
            const point = mapToItem(actions.parent, mouse.x, mouse.y)
            actions.target = card
            actions.x = point.x
            actions.y = point.y
            actions.open()
        }
        Rectangle {
            id: outline
            visible: area.chosen
            width: parent.width; height: area.highlightHeight
            radius: T.radius; color: T.transparent
            border.width: 3; border.color: T.accent
        }
        Tag {
            visible: libraryPage.selecting
            anchors.right: outline.right; anchors.bottom: outline.bottom
            anchors.margins: 10
            glyph: area.chosen ? 'check_box' : 'check_box_outline_blank'
            bg: area.chosen ? T.accent : T.panel
            ink: area.chosen ? T.accentInk : T.ink
        }
    }
    GridView {
        width: parent.width
        height: Math.max(0, parent.height - (selectionBar.visible ? selectionBar.height + parent.spacing
                                           : bar.visible ? bar.height + parent.spacing : 0))
        id: root
        readonly property bool hasShows: app.librarySize > 0
        readonly property bool single: app.librarySize === 1
        readonly property int gap: 20
        readonly property int columns: Math.max(2, Math.floor((width + gap) / (184 + gap)))
        readonly property real cardWidth: (width - (columns - 1) * gap) / columns

        model: app.libraryRows
        currentIndex: single ? 0 : -1
        cellWidth: single ? width : Math.max(1, Math.floor(width / columns))
        cellHeight: single && currentItem ? Math.max(1, currentItem.height) : Math.ceil(cardWidth * 1.5) + 64 + gap
        // Buffer a few complete rows during rapid page changes.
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
            function reset() {
                libraryPage.resetSelection()
                root.positionViewAtBeginning()
            }
            function onPageChanged() { reset() }
            function onFilterSelectionChanged() { reset() }
            function onSearchChanged() { reset() }
            function onLibraryShowsChanged() {
                if (!libraryPage.selecting && !actions.visible) return
                actions.close()
                if (!libraryPage.selecting) return
                const missing = app.missingTitles()
                libraryPage.selected = missing.filter(item => libraryPage.includesTitle(item.id))
            }
        }

        delegate: single ? feature : posters
        Component {
            id: feature
            HeroBanner {
                required property var showCard
                preview: true
                height: libraryPage.searching ? Math.max(implicitHeight, root.height - root.bottomMargin) : implicitHeight
                width: root.width
                show: showCard || ({})
                CardActions { card: parent.show }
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
                    CardActions { card: parent.show; highlightHeight: parent.posterHeight }
                }
            }
        }

        readonly property bool filtered: !libraryPage.searching && Object.keys(app.filters).length > 0
        EmptyState {
            visible: !app.loading && !root.hasShows && root.filtered
            width: root.width; y: 0
            iconName: 'filter_list'
            title: T.t('Нет совпадений')
            text: app.filters.collection ? T.t('Добавляйте фильмы и сериалы через их карточки или измените фильтры.') : T.t('Измените фильтры или поисковый запрос.')
            actions: [{label:T.t('Сбросить фильтры'), glyph:'close', primary:true, action:'clear'}]
            onActionTriggered: app.setFilter('', '')
        }

        EmptyState {
            visible: !app.loading && !root.hasShows && libraryPage.searching
            width: root.width
            y: 0
            iconName: 'search'
            title: T.t('Ничего не найдено')
            text: T.t('По запросу «') + app.search.trim() + T.t('» ничего не найдено.')
            actions: [
                { label: T.t('Искать на The Pirate Bay'), glyph: 'open_in_new', primary: true, action: 'piratebay' },
                { label: T.t('Искать на RuTracker'), glyph: 'open_in_new', action: 'rutracker' },
                { label: T.t('Сбросить поиск'), glyph: 'close', action: 'clear' }
            ]
            onActionTriggered: function (action) {
                if (action === 'clear') app.clearSearch()
                else app.openTrackerSearch(action, app.search)
            }
        }

        EmptyState {
            visible: !app.loading && !root.hasShows && !root.filtered && !libraryPage.searching
            width: root.width
            y: 0
            iconName: app.page === 'anime' ? 'auto_awesome' : 'video_library'
            title: app.page === 'movie' ? T.t('Нет фильмов') : app.page === 'anime' ? T.t('Аниме пока не найдено') : (app.page === 'series' ? T.t('Сериалов пока не найдено') : T.t('Библиотека пуста'))
            text: T.t('Нажмите «+», чтобы добавить название без файла, или выберите папки с видео.')
            actions: [
                { label: T.t('Выбрать папки'), glyph: 'folder_open', primary: true, action: 'folders' },
                { label: T.t('Пересканировать'), glyph: 'refresh', action: 'rescan' },
                { label: 'The Pirate Bay', glyph: 'open_in_new', action: 'piratebay' },
                { label: 'RuTracker', glyph: 'open_in_new', action: 'rutracker' }
            ]
            onActionTriggered: function (action) {
                if (action === 'rescan') app.rescan()
                else if (action === 'folders') libraryPage.foldersRequested()
                else app.openTrackerSearch(action, '')
            }
        }
    }
}
