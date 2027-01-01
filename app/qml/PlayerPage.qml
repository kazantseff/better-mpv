import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var host
    readonly property bool expanded: !!host && (host.inStage || host.floating)
    readonly property Item videoSlot: video
    readonly property Item videoSkip: skipButton.visible ? skipButton : null
    readonly property bool videoBlocked: subtitleEditor.visible

    readonly property var p: app.playerPanel
    readonly property var clock: app.playerTime
    readonly property string pState: p.playerState || 'stopped'
    readonly property var cur: p.current || null
    readonly property bool playing: pState === 'playing' && cur !== null
    readonly property var best: !playing && app.features.continuePage && app.counts.continue > 0 ? app.latestCard : null
    readonly property string bestShortTitle: {
        if (!best) return ''
        let t = String(best.displayTitle || best.folder || '')
        return t.length > 24 ? t.slice(0, 23) + '…' : t
    }

    // Put embedded playback first in the same scrolling column as its settings.
    ColumnLayout {
        id: videoDock
        visible: app.embeddedVideo && page.playing
        Layout.fillWidth: true
    }

    RowLayout {
        visible: app.features.shortcuts && (!page.cur || page.cur.kind !== "movie")
        Layout.fillWidth: true
        spacing: 12
        UiButton {
            glyph: app.autoplay ? 'check_circle' : 'radio_button_unchecked'
            text: T.t('Автопереход')
            checked: app.autoplay
            onClicked: app.setAutoplay(!app.autoplay)
        }
        Text {
            Layout.fillWidth: true; font.family: T.family; color: T.muted; font.pixelSize: 14
            text: app.autoplay ? T.t('После серии — 8 секунд на отмену. Таймер сна отключает переход.') : T.t('Плеер остановится после серии.')
            wrapMode: Text.Wrap
        }
        UiButton {
            visible: app.features.tracks && !!(page.cur && page.cur.showId)
            flatStyle: true
            text: T.t('Сбросить выбор дорожек')
            onClicked: app.forgetTracks(page.cur.showId)
        }
    }

    RowLayout {
        visible: app.features.shortcuts
        Layout.fillWidth: true
        spacing: 12
        UiButton {
            glyph: 'subtitles'; text: T.t('Стиль субтитров')
            onClicked: subtitleEditor.open()
        }
        Subtitles { id: subtitleEditor; parent: page.host.contentItem }
        Text {
            visible: app.features.resume
            text: T.t('При продолжении вернуться на')
            font.family: T.family; color: T.muted; font.pixelSize: 14
            Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
        }
        Repeater {
            model: app.features.resume ? [0,5,7,10,15] : []
            UiButton {
                required property int modelData
                text: modelData ? modelData + T.t(' с') : T.t('Выкл.')
                implicitWidth: modelData ? 59 : 76; implicitHeight: 36
                checked: app.rewindSeconds === modelData
                onClicked: app.setRewind(modelData)
            }
        }
    }

    function standbyActions() {
        let actions = []
        if (best) actions.push({ label: T.t('Продолжить: ') + bestShortTitle, glyph: 'play_arrow', primary: true, action: 'play' })
        if (pState === 'idle') actions.push({ label: T.t('Закрыть mpv'), glyph: 'close', action: 'quit' })
        else if (pState === 'stopped') actions.push({ label: T.t('Запустить mpv'), glyph: 'live_tv', primary: !best, action: 'launch' })
        if (!best) actions.push({ label: T.t('Открыть библиотеку'), glyph: 'video_library', action: 'library' })
        return actions
    }

    function audioOptions() {
        let list = []
        let tracks = (page.p && page.p.audioTracks) ? page.p.audioTracks : []
        for (let i = 0; i < tracks.length; i++) {
            let t = tracks[i]
            list.push({
                value: String(t.id),
                label: String(t.langLabel || '—') + ' · ' + String(t.name || (T.t('Дорожка ') + (i + 1))),
                selected: !!t.selected
            })
        }
        return list
    }

    function subOptions() {
        let list = [{ value: 'no', label: T.t('Выкл'), selected: !(page.p && page.p.subsAnySelected) }]
        let tracks = (page.p && page.p.subTracks) ? page.p.subTracks : []
        for (let i = 0; i < tracks.length; i++) {
            let t = tracks[i]
            list.push({
                value: String(t.id),
                label: String(t.langLabel || '—') + ' · ' + String(t.name || (T.t('Субтитры ') + (i + 1))),
                selected: !!t.selected
            })
        }
        return list
    }

    function footInfo() {
        let parts = ['mpv PID ' + (page.p.pid || '—'), page.p.connected ? T.t('IPC подключён') : T.t('нет связи')]
        if (Number(page.p.playlistCount) > 1)
            parts.push(T.t('плейлист ') + (Number(page.p.playlistPos) + 1) + '/' + page.p.playlistCount)
        return parts.join(' · ')
    }

    spacing: page.host.height < 760 ? 10 : 18

    // ------------------------------------------------------------------
    // Stopped and idle states
    // ------------------------------------------------------------------
    EmptyState {
        home: false
        visible: !page.playing
        Layout.fillWidth: true
        Layout.topMargin: 12
        iconName: page.pState === 'idle' ? 'info' : 'live_tv'
        title: page.pState === 'idle' ? T.t('mpv запущен, но файл не открыт') : T.t('mpv ещё не запущен')
        text: page.pState === 'idle'
              ? T.t('Выберите видео в библиотеке или продолжите последнюю — управление появится сразу после загрузки файла.')
              : T.t('Откройте видео из библиотеки. Здесь появятся видео, перемотка и выбор дорожек.')
        artwork: page.best?.backdropUrl || ''
        poster: page.best?.posterUrl || ''
        actions: page.standbyActions()
        hint: page.pState === 'stopped' ? T.t('Если установлены скрипты BetterMPV, нажмите F9 в окне mpv, чтобы подключить плеер.') : ''
        onActionTriggered: function (action) {
            if (action === 'play' && page.best) app.playShow(page.best.id)
            else if (action === 'launch') app.launchPlayer()
            else if (action === 'quit') app.quitMpv()
            else if (action === 'library') app.navigate('library')
        }
    }

    // ------------------------------------------------------------------
    // Current playback card
    // ------------------------------------------------------------------
    Rectangle {
        parent: app.embeddedVideo ? videoDock : page
        visible: page.playing
        Layout.fillWidth: true
        color: T.panel
        radius: T.radiusXl
        border.color: T.line
        implicitHeight: nowCol.implicitHeight + 40

        ColumnLayout {
            id: nowCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.leftMargin: 20
            anchors.rightMargin: 20
            anchors.topMargin: 20
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 18

                Rectangle {
                    id: video
                    objectName: 'videoSlot'
                    visible: app.embeddedVideo
                    // Match the surrounding card along the native window's moving edge.
                    color: T.panel
                    Layout.preferredWidth: Math.min(nowCol.width - 245,
                        Math.round(nowCol.width * 0.73), Math.max(580, (page.host.height - 330) * 16 / 9))
                    Layout.preferredHeight: Math.round(Layout.preferredWidth * 9 / 16)
                    VideoGestures { anchors.fill: parent; host: page.host }
                    UiButton {
                        id: skipButton
                        objectName: 'skip-segment'
                        readonly property string nextPath: !page.p.skipActive && page.p.outro_end > 0 &&
                            page.clock.position >= page.p.outro_end ? page.p.nextPath : ''
                        property string pressedPath: ''
                        parent: page.expanded ? page.host.videoStage : video
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.rightMargin: 16
                        // Keep the target stationary when moving the mouse wakes the controls.
                        anchors.bottomMargin: page.expanded ? page.host.transportDock.height + 40 : 20
                        visible: page.playing && (page.p.skipActive || nextPath !== '') && page.cur.kind !== 'movie' &&
                                 !!page.host?.videoTarget && !page.host.tool && !page.host.tracksOpen
                        implicitHeight: 36
                        // Keep the native cutout fixed during the press. The background still changes color.
                        scale: 1
                        glyph: 'skip_next'
                        text: nextPath ? T.t('Следующая серия') : (page.p.skipText || '')
                        // A press on Skip credits must not change episodes if the outro ends before release.
                        onPressed: pressedPath = nextPath
                        onClicked: {
                            if (pressedPath !== nextPath) return
                            if (nextPath) app.playAfterOutro(nextPath)
                            else app.skipAccept()
                        }
                        // Paint beneath the rounded mask's edge where Qt and Windows
                        // round to different physical pixels at fractional display scales.
                        Rectangle {
                            parent: skipButton.background
                            anchors.fill: parent
                            anchors.margins: -2
                            z: -1
                            radius: skipButton.rounding
                            color: skipButton.background.color
                        }
                    }
                }
                Poster {
                    visible: !app.embeddedVideo && path.length > 0
                    Layout.preferredWidth: page.host.height < 760 ? 196 : 250
                    Layout.preferredHeight: page.host.height < 760 ? 102 : 128
                    Layout.alignment: Qt.AlignVCenter
                    path: page.cur ? String(page.cur.stillUrl || page.cur.backdropUrl || page.cur.posterUrl || '') : ''
                    title: page.cur ? String(page.cur.showTitle || page.cur.filename || '') : ''
                    imageRadius: 10
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    Layout.minimumWidth: 0
                    spacing: 8

                    Text {
                        textFormat: Text.PlainText
                        text: page.p.paused ? T.t('ПАУЗА') : T.t('ВОСПРОИЗВОДИТСЯ')
                        color: T.accent
                        font.family: T.mono
                        font.pixelSize: 13
                        font.weight: Font.Bold
                        font.letterSpacing: 1.4
                    }
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        text: page.cur ? String(page.cur.showTitle || page.cur.filename || T.t('Видео')) : T.t('Видео')
                        color: T.ink
                        font.family: T.display
                        font.pixelSize: 30
                        font.weight: Font.Bold
                        font.letterSpacing: -0.5
                        elide: Text.ElideRight
                        maximumLineCount: 2
                        wrapMode: Text.Wrap
                    }
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        text: page.cur ? (page.cur.subtitle || page.cur.filename || '') : ''
                        HoverHandler { id: episodeHover }
                        ToolTip.visible: truncated && episodeHover.hovered
                        ToolTip.text: text
                        ToolTip.delay: 450
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 16
                        elide: Text.ElideMiddle
                        maximumLineCount: 1
                    }
                    RowLayout {
                        Layout.topMargin: 8
                        spacing: 12
                        Tag {
                            visible: !!(page.cur && page.cur.hasRating)
                            glyph: 'star'
                            ink: T.gold
                            text: page.cur ? String(page.cur.ratingText || '') : ''
                            ToolTip.visible: ratingHover.hovered
                            ToolTip.text: page.cur ? [page.cur.ratingSource, page.cur.ratingVotes || ''].filter(Boolean).join(' · ') : ''
                            HoverHandler { id: ratingHover }
                        }
                        UiButton {
                            visible: !!(page.cur && page.cur.showId)
                            Layout.alignment: Qt.AlignTop
                            glyph: 'tv'
                            text: page.cur && page.cur.kind === 'movie' ? T.t('К фильму') : T.t('К сериалу')
                            onClicked: app.openCurrentShow()
                        }
                    }
                }
            }

            TransportBar {
                parent: page.expanded ? page.host.transportDock : nowCol
                afterOutroPath: skipButton.nextPath
                Layout.fillWidth: true
                host: page.host.floating ? page.host.floatingPlayer : page.host
                panel: page.p
                clock: page.clock
                playing: page.playing
            }
        }
    }

    // ------------------------------------------------------------------
    // Tracks
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing
        Layout.fillWidth: true
        spacing: 18

        TrackRow {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.alignment: Qt.AlignTop
            Layout.fillHeight: true
            title: T.t('Аудио')
            options: page.audioOptions()
            emptyText: T.t('Аудиодорожки не найдены')
            onPicked: function (value) { app.selectAudio(Number(value)) }
        }

        TrackRow {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.alignment: Qt.AlignTop
            title: T.t('Субтитры')
            options: page.subOptions()
            actionGlyph: page.p.subVisibility ? 'subtitles' : 'subtitles_off'
            actionHint: page.p.subVisibility ? T.t('Скрыть субтитры') : T.t('Показать субтитры')
            actionChecked: !!page.p.subVisibility
            actionEnabled: (page.p.subTracks || []).length > 0
            emptyText: T.t('Дорожек субтитров нет')
            onPicked: function (value) { app.selectSubtitle(String(value)) }
            onActionClicked: app.toggleSubtitles()
        }
    }

    // ------------------------------------------------------------------
    // Quick actions
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing && (app.features.blur || app.features.night || app.features.shortcuts || app.features.sleep ||
                                  page.p.blurOn || page.p.nightOn || page.p.levelsOn || page.p.sleepActive)
        Layout.fillWidth: true
        spacing: 16

        ActionTile {
            visible: app.features.blur || !!page.p.blurOn
            glyph: 'blur_on'
            text: page.p.blurOn ? T.t('Блюр · вкл') : T.t('Блюр')
            checked: !!page.p.blurOn
            onClicked: app.playerAction('blur')
        }
        ActionTile {
            visible: app.features.night || !!page.p.nightOn
            glyph: 'mode_night'
            text: page.p.nightOn ? T.t('Ночной режим · вкл') : T.t('Ночной режим')
            checked: !!page.p.nightOn
            enabled: !page.p.levelsOn
            ToolTip.visible: hovered
            ToolTip.text: T.t('Ночной режим и нормализация работают по отдельности')
            onClicked: app.playerAction('night')
        }
        ActionTile {
            visible: app.features.shortcuts || page.p.levelsOn
            glyph: 'graphic_eq'
            text: T.t('Нормализация')
            checked: !!page.p.levelsOn
            enabled: !page.p.nightOn && (!!page.p.levelsOn || !!(page.p.audioTracks && page.p.audioTracks.length))
            ToolTip.visible: hovered
            ToolTip.text: T.t('Выравнивает тихие и громкие фрагменты. Используйте отдельно от ночного режима.')
            onClicked: app.normalizeAudio(!page.p.levelsOn)
        }
        ActionTile {
            visible: app.features.sleep || !!page.p.sleepActive
            glyph: 'timer'
            text: page.p.sleepActive ? T.t('Сон-таймер · ') + page.p.sleepText : T.t('Сон-таймер')
            checked: !!page.p.sleepActive
            onClicked: app.playerAction('sleep')
        }
    }

    // ------------------------------------------------------------------
    // External mpv may still have an automatic countdown.
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing && !app.embeddedVideo && !!page.p.skipActive
        UiButton {
            primary: true
            glyph: 'skip_next'
            text: page.p.skipText || ''
            onClicked: app.skipAccept()
        }
        UiButton {
            text: T.t('Оставить')
            onClicked: app.skipCancel()
        }
    }

    // ------------------------------------------------------------------
    // Player footer
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing
        Layout.fillWidth: true
        Layout.topMargin: 2
        Layout.bottomMargin: 8
        spacing: 12

        UiButton {
            glyph: 'close'
            text: T.t('Закрыть mpv')
            onClicked: app.quitMpv()
        }
        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
            text: page.footInfo()
            color: T.muted
            font.family: T.family
            font.pixelSize: 13
            elide: Text.ElideLeft
            maximumLineCount: 1
        }
    }
}
