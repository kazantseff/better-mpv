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

        ColumnLayout {
            readonly property string reason: app.recommendations.libraryReasons[page.show.id] || ''
            visible: page.hasShow && !!reason
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 5
            Text {
                text: T.t('Почему ChatGPT рекомендовал это')
                font.family: T.family
                font.pixelSize: 14
                font.bold: true
                color: T.accent
            }
            Text {
                objectName: 'recommendation-reason'
                Layout.fillWidth: true
                text: parent.reason
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.family: T.family
                font.pixelSize: 15
                color: T.ink2
            }
        }
        ShowActions {
            visible: page.hasShow
            Layout.fillWidth: true
            show: page.show
        }
        Rectangle {
            visible: page.hasShow && !page.show.fileless
            Layout.fillWidth: true
            height: 1
            color: T.raised
        }
        RowLayout {
            visible: page.hasShow && !page.show.fileless && (!page.movie || app.features.marks)
            Layout.fillWidth: true
            spacing: 12
            Flow {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: 12
                Repeater {
                    model: page.movie ? 0 : page.seasons.length
                    Button {
                        id: tab
                        required property int index
                        readonly property var dataRow: page.seasons[index] || ({})
                        text: (dataRow.label || '') + '  ' + (dataRow.progressText || '')
                        checked: Number(page.season) === Number(dataRow.season)
                        implicitHeight: 40
                        padding: 6
                        hoverEnabled: true
                        contentItem: Row {
                            spacing: 10
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: tab.dataRow.label || ''
                                color: tab.checked || tab.hovered ? T.accent : T.ink2
                                font.family: T.family
                                font.pixelSize: 15
                                font.bold: tab.checked
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: tab.dataRow.progressText || ''
                                color: T.muted
                                font.family: T.mono
                                font.pixelSize: 14
                            }
                        }
                        background: Rectangle {
                            color: tab.hovered ? T.hover : T.transparent
                            radius: T.radius
                            border.color: tab.visualFocus ? T.accent : T.transparent
                            Rectangle {
                                visible: tab.checked
                                anchors.bottom: parent.bottom
                                width: parent.width
                                height: 2
                                color: T.accent
                            }
                        }
                        onClicked: {
                            page.season = dataRow.season
                            app.requestSeasonRatings(Number(page.season))
                        }
                    }
                }
            }
            MarkButton {
                objectName: 'watch-status'
                visible: app.features.marks
                title: T.t('Изменить статус просмотра')
                text: T.t('Статус просмотра')
                flatStyle: true
                glyph: 'playlist_add_check'
                ink: T.ink2
                showKey: page.show.id || ''
                done: page.show.watchedCount === page.show.episodeCount
                season: page.movie ? -1 : page.season
                seasonTitle: page.movie ? '' : (page.currentSeason.label || '')
                seasonDone: page.currentSeason.watchedCount === page.currentSeason.episodeCount
            }
        }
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
