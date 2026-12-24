import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ListView {
    id: page

    readonly property var show: app.selectedOverview
    readonly property bool hasShow: !!show.id
    readonly property var seasons: show && show.seasons ? show.seasons : []
    readonly property bool movie: show.kind === "movie"
    property int season: -1
    property string syncedShowId: ''

    readonly property int seasonIndex: {
        for (let i = 0; i < seasons.length; i++) {
            if (Number(seasons[i].season) === Number(season)) return i
        }
        return 0
    }
    readonly property var currentSeason: seasons.length > 0 ? seasons[seasonIndex] : ({})
    readonly property var playback: app.playerIndicator
    readonly property string currentPath: playback.current ? String(playback.current.path || '') : ''

    function syncSeason(force) {
        if (!show.id) {
            syncedShowId = ''
            season = -1
            return
        }
        if (!force && syncedShowId === show.id && seasons.length && Number(currentSeason.season) === season)
            return
        syncedShowId = show.id
        if (!seasons.length) {
            season = -1
            return
        }
        let target = null
        if (show.progress && show.progress.activeSeason !== undefined)
            target = Number(show.progress.activeSeason)
        if (playback.current && playback.current.showId === show.id)
            target = Number(playback.current.season)
        let chosen = seasons[0].season
        if (target !== null) {
            for (let i = 0; i < seasons.length; i++) {
                if (Number(seasons[i].season) === target) {
                    chosen = seasons[i].season
                    break
                }
            }
        }
        season = chosen
    }

    Component.onCompleted: syncSeason(true)
    onShowChanged: Qt.callLater(syncSeason, false)

    clip: true
    reuseItems: true
    boundsBehavior: Flickable.StopAtBounds
    bottomMargin: 42
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded; width: 7 }
    spacing: 8
    model: movie ? 0 : (currentSeason.rowCount || 0)
    // Небольшой запас строк без незавершённых делегатов при быстрой смене страниц.
    cacheBuffer: 0
    displayMarginBeginning: 80
    displayMarginEnd: displayMarginBeginning

    function episodeAt(index, seasonIndex, overview) {
        return app.selectedEpisode(seasonIndex, index)
    }

    header: ColumnLayout {
        width: page.width
        // ListView привязывает первую строку к экрану, когда шапка меняет высоту.
        // Сохраняем верхнюю границу, если пользователь ещё не прокрутил список.
        property real previousHeight: 0
        onHeightChanged: {
            if (!page.moving && (page.atYBeginning || page.contentY <= -previousHeight + 1))
                Qt.callLater(page.positionViewAtBeginning)
            previousHeight = height
        }
        spacing: 10
        EmptyState {
            visible: !page.hasShow
            Layout.fillWidth: true
            Layout.topMargin: 16
            iconName: 'error_outline'
            title: T.t('Сериал не найден')
            text: T.t('Возможно, библиотека изменилась. Вернитесь к списку.')
            actions: [{ label: T.t('Назад'), glyph: 'arrow_back', primary: true, action: 'back' }]
            onActionTriggered: function (action) { if (action === 'back') app.goBack() }
        }

        HeroBanner {
            visible: page.hasShow
            Layout.fillWidth: true
            detail: true
            show: page.show
        }

        RowLayout {
            visible: page.hasShow
            Layout.fillWidth: true
            PersonalRating {
                visible: !page.show.fileless || !!page.show.watched
                score: page.show.personalRating || 0
                onPicked: value => app.rateTitle(page.show.id, value)
            }
            Item { Layout.fillWidth: true }
            UiButton {
                objectName: 'entry-edit'
                visible: !!page.show.fileless
                text: T.t('Изменить запись')
                glyph: 'edit'
                onClicked: editor.begin(page.show.kind, page.show.folder, page.show)
            }
            LibraryEntry { id: editor }
        }
        RowLayout {
            visible: page.hasShow
            Layout.fillWidth: true
            UiButton {
                visible: app.features.collections
                text: T.t('Коллекции'); glyph: 'collections_bookmark'
                onClicked: groups.open()
            }
            UiButton {
                text: 'The Pirate Bay'; glyph: 'open_in_new'
                onClicked: app.openTrackerForShow(page.show.id)
            }
            Collections { id: groups; showKey: page.show.id || '' }
            UiButton {
                visible: !!page.show.missing
                objectName: 'remove-title'
                text: T.t('Убрать из библиотеки')
                onClicked: removal.ask([{id: page.show.id, title: page.show.displayTitle}])
            }
            RemoveTitles { id: removal }
            Item { Layout.fillWidth: true }
            MarkButton {
                visible: app.features.marks && !page.show.fileless
                title: page.movie ? T.t('Прогресс') : T.t('Весь сериал'); showKey: page.show.id || ''
                done: page.show.watchedCount === page.show.episodeCount
            }
            MarkButton {
                visible: app.features.marks && !page.movie && !page.show.fileless
                title: page.currentSeason.label || T.t('Сезон'); showKey: page.show.id || ''
                season: page.season
                done: page.currentSeason.watchedCount === page.currentSeason.episodeCount
            }
        }

        Flow {
            visible: page.hasShow && !page.movie && page.seasons.length > 0
            Layout.fillWidth: true
            Layout.topMargin: 12
            Layout.bottomMargin: 2
            spacing: 10

            Repeater {
                model: page.seasons.length
                UiButton {
                    required property int index
                    readonly property var modelData: page.seasons[index] || ({})
                    text: (modelData.label || '') + '  ' + (modelData.progressText || '')
                    checked: Number(page.season) === Number(modelData.season)
                    onClicked: {
                        page.season = modelData.season
                        app.requestSeasonRatings(Number(page.season))
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 0 }
    }

    delegate: EpisodeRow {
        required property int index
        width: page.width
        ep: page.episodeAt(index, page.seasonIndex, page.show)
        showId: page.show.id || ''
        currentPath: page.currentPath
        paused: !!page.playback.paused
    }

    footer: Text {
        visible: page.hasShow && !page.movie && page.count === 0
        width: page.width
        height: visible ? 64 : 0
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        text: T.t('В этом сезоне нет серий.')
        color: T.muted
        font.family: T.family
        font.pixelSize: 15
    }
}
