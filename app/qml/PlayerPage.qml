import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: page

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

    RowLayout {
        visible: app.features.shortcuts && (!page.cur || page.cur.kind !== "movie")
        Layout.fillWidth: true
        spacing: 12
        UiButton {
            glyph: app.autoplay ? 'check_circle' : 'radio_button_unchecked'
            text: 'Автопереход'
            checked: app.autoplay
            onClicked: app.setAutoplay(!app.autoplay)
        }
        Text {
            Layout.fillWidth: true; font.family: T.family; color: T.muted; font.pixelSize: 14
            text: app.autoplay ? 'После серии — 8 секунд на отмену. Таймер сна отключает переход.' : 'Плеер остановится после серии.'
            wrapMode: Text.Wrap
        }
        UiButton {
            visible: app.features.tracks && !!(page.cur && page.cur.showId)
            flatStyle: true
            text: 'Сбросить выбор дорожек'
            onClicked: app.forgetTracks(page.cur.showId)
        }
    }

    RowLayout {
        visible: app.features.shortcuts
        Layout.fillWidth: true
        spacing: 12
        UiButton {
            glyph: 'subtitles'; text: 'Стиль субтитров'
            onClicked: subtitleEditor.open()
        }
        Subtitles { id: subtitleEditor }
        Text {
            visible: app.features.resume
            text: 'При продолжении вернуться на'
            font.family: T.family; color: T.muted; font.pixelSize: 14
            Layout.fillWidth: true; horizontalAlignment: Text.AlignRight
        }
        Repeater {
            model: app.features.resume ? [0,5,7,10,15] : []
            UiButton {
                required property int modelData
                text: modelData ? modelData + ' с' : 'Выкл.'
                implicitWidth: modelData ? 59 : 76; implicitHeight: 36
                checked: app.rewindSeconds === modelData
                onClicked: app.setRewind(modelData)
            }
        }
    }

    function fmtClock(sec) { return T.time(sec) }

    function standbyActions() {
        let actions = []
        if (best) actions.push({ label: 'Продолжить: ' + bestShortTitle, glyph: 'play_arrow', primary: true, action: 'play' })
        if (pState === 'idle') actions.push({ label: 'Закрыть mpv', glyph: 'close', action: 'quit' })
        else if (pState === 'stopped') actions.push({ label: 'Запустить mpv', glyph: 'live_tv', primary: !best, action: 'launch' })
        if (!best) actions.push({ label: 'Открыть библиотеку', glyph: 'video_library', action: 'library' })
        return actions
    }

    function audioOptions() {
        let list = []
        let tracks = (page.p && page.p.audioTracks) ? page.p.audioTracks : []
        for (let i = 0; i < tracks.length; i++) {
            let t = tracks[i]
            list.push({
                value: String(t.id),
                label: String(t.langLabel || '—') + ' · ' + String(t.name || ('Дорожка ' + (i + 1))),
                selected: !!t.selected
            })
        }
        return list
    }

    function subOptions() {
        let list = [{ value: 'no', label: 'Выкл', selected: !(page.p && page.p.subsAnySelected) }]
        let tracks = (page.p && page.p.subTracks) ? page.p.subTracks : []
        for (let i = 0; i < tracks.length; i++) {
            let t = tracks[i]
            list.push({
                value: String(t.id),
                label: String(t.langLabel || '—') + ' · ' + String(t.name || ('Субтитры ' + (i + 1))),
                selected: !!t.selected
            })
        }
        return list
    }

    function footInfo() {
        let parts = ['mpv PID ' + (page.p.pid || '—'), page.p.connected ? 'IPC подключён' : 'нет связи']
        if (Number(page.p.playlistCount) > 1)
            parts.push('плейлист ' + (Number(page.p.playlistPos) + 1) + '/' + page.p.playlistCount)
        return parts.join(' · ')
    }

    function syncSliders() {
        if (seekSlider && !seekSlider.pressed) {
            let maxValue = Math.max(0, Number(page.p.duration) || 0)
            seekSlider.value = Math.max(0, Math.min(Number(page.clock.position) || 0, maxValue))
        }
        if (volumeSlider && !volumeSlider.pressed) {
            volumeSlider.value = Math.max(0, Number(page.p.volumeInt) || 0)
        }
    }

    spacing: Window.height < 760 ? 10 : 18

    Component.onCompleted: syncSliders()

    onClockChanged: syncSliders()
    onPChanged: syncSliders()
    Connections {
        target: app
        function onSlidersReset() { page.syncSliders() }
    }

    // ------------------------------------------------------------------
    // Состояния «mpv не запущен» / «idle»
    // ------------------------------------------------------------------
    EmptyState {
        visible: !page.playing
        Layout.fillWidth: true
        Layout.topMargin: 12
        iconName: page.pState === 'idle' ? 'info' : 'live_tv'
        title: page.pState === 'idle' ? 'mpv запущен, но файл не открыт' : 'mpv ещё не запущен'
        text: page.pState === 'idle'
              ? 'Выберите видео в библиотеке или продолжите последнюю — управление появится сразу после загрузки файла.'
              : 'Плеер откроется в отдельном окне, а здесь появятся перемотка, выбор дорожек, блюр, ночной режим и сон-таймер.'
        actions: page.standbyActions()
        hint: page.pState === 'stopped' ? 'Если установлены скрипты BetterMPV, нажмите F9 в окне mpv, чтобы подключить плеер.' : ''
        onActionTriggered: function (action) {
            if (action === 'play' && page.best) app.playShow(page.best.id)
            else if (action === 'launch') app.launchPlayer()
            else if (action === 'quit') app.quitMpv()
            else if (action === 'library') app.navigate('library')
        }
    }

    // ------------------------------------------------------------------
    // Карточка «Сейчас в плеере»
    // ------------------------------------------------------------------
    Rectangle {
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

                Poster {
                    visible: path.length > 0
                    Layout.preferredWidth: Window.height < 760 ? 196 : 250
                    Layout.preferredHeight: Window.height < 760 ? 102 : 128
                    Layout.alignment: Qt.AlignVCenter
                    path: page.cur ? String(page.cur.stillUrl || page.cur.backdropUrl || page.cur.posterUrl || '') : ''
                    title: page.cur ? String(page.cur.showTitle || page.cur.filename || '') : ''
                    imageRadius: 10
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 4

                    Text {
                        textFormat: Text.PlainText
                        text: page.p.paused ? 'ПАУЗА' : 'ВОСПРОИЗВОДИТСЯ'
                        color: T.accent
                        font.family: T.mono
                        font.pixelSize: 13
                        font.weight: Font.Bold
                        font.letterSpacing: 1.4
                    }
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        text: page.cur ? String(page.cur.showTitle || page.cur.filename || 'Видео') : 'Видео'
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
                }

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
                    text: page.cur && page.cur.kind === 'movie' ? 'К фильму' : 'К сериалу'
                    onClicked: app.openCurrentShow()
                }
            }

            // Таймлайн
            RowLayout {
                Layout.fillWidth: true
                spacing: 12

                Text {
                    textFormat: Text.PlainText
                    Layout.preferredWidth: Math.max(52, implicitWidth)
                    text: seekSlider.dragging ? page.fmtClock(seekSlider.value) : (page.clock.positionText || '0:00')
                    color: T.ink
                    font.family: T.family
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }

                Slider {
                    id: seekSlider
                    Layout.fillWidth: true
                    Layout.preferredHeight: 28
                    from: 0
                    to: page.p.duration > 0 ? Number(page.p.duration) : 1
                    onToChanged: page.syncSliders()
                    stepSize: 0.1
                    enabled: Number(page.p.duration) > 0
                    property bool dragging: false
                    property string dragPath: ''
                    leftPadding: 0
                    rightPadding: 0
                    topPadding: 8
                    bottomPadding: 8
                    onPressedChanged: {
                        if (pressed) {
                            dragPath = page.cur ? page.cur.path : ''
                            dragging = true
                        } else {
                            dragging = false
                            if (page.playing && page.cur.path === dragPath && !app.playerBusy && enabled)
                                app.seek(value)
                            else
                                page.syncSliders()
                        }
                    }
                    background: Rectangle {
                        x: seekSlider.leftPadding
                        y: seekSlider.topPadding + seekSlider.availableHeight / 2 - height / 2
                        width: seekSlider.availableWidth
                        height: 5
                        radius: 2.5
                        color: T.track

                        Rectangle {
                            width: Math.max(0, Math.min(1, seekSlider.visualPosition)) * parent.width
                            height: parent.height
                            radius: 2.5
                            color: T.accent
                        }
                    }
                    handle: Rectangle {
                        x: seekSlider.leftPadding + seekSlider.visualPosition * (seekSlider.availableWidth - width)
                        y: seekSlider.topPadding + seekSlider.availableHeight / 2 - height / 2
                        width: 16; height: 16; radius: 8
                        color: T.ink
                        border.width: 0
                        scale: seekSlider.pressed ? 1.15 : 1.0
                        Behavior on scale { NumberAnimation { duration: T.speed } }
                    }
                }

                Text {
                    textFormat: Text.PlainText
                    Layout.preferredWidth: Math.max(52, implicitWidth)
                    horizontalAlignment: Text.AlignRight
                    text: page.p.duration > 0 ? page.p.durationText : '—'
                    color: T.muted
                    font.family: T.family
                    font.pixelSize: 14
                }
            }

            // Транспорт и громкость
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                IconButton {
                    glyph: 'replay_10'
                    hint: 'Назад на 10 с'
                    onClicked: app.seekBy(-10)
                }
                CircleButton {
                    glyph: page.p.paused ? 'play_arrow' : 'pause'
                    hint: page.p.paused ? 'Продолжить' : 'Пауза'
                    onClicked: app.togglePause()
                }
                IconButton {
                    glyph: 'forward_10'
                    hint: 'Вперёд на 10 с'
                    onClicked: app.seekBy(10)
                }
                IconButton {
                    visible: !page.cur || page.cur.kind !== 'movie'
                    glyph: 'skip_next'
                    hint: page.p.nextLabel ? 'Следующая серия · ' + page.p.nextLabel : 'Следующая серия'
                    enabled: !!page.p.nextAvailable
                    onClicked: app.nextEpisode()
                }

                Item { Layout.fillWidth: true }

                IconButton {
                    glyph: page.p.mute ? 'volume_off' : 'volume_up'
                    hint: page.p.mute ? 'Включить звук' : 'Выключить звук'
                    flatStyle: true
                    onClicked: app.toggleMute()
                }
                Slider {
                    id: volumeSlider
                    Layout.preferredWidth: 118
                    Layout.preferredHeight: 26
                    from: 0
                    to: Math.max(100, Number(page.p.volumeInt) || 0)
                    onToChanged: page.syncSliders()
                    stepSize: 1
                    leftPadding: 0
                    rightPadding: 0
                    topPadding: 8
                    bottomPadding: 8
                    onPressedChanged: {
                        if (!pressed && page.playing && !app.playerBusy) app.setVolume(value)
                    }
                    background: Rectangle {
                        x: volumeSlider.leftPadding
                        y: volumeSlider.topPadding + volumeSlider.availableHeight / 2 - height / 2
                        width: volumeSlider.availableWidth
                        height: 5
                        radius: 2.5
                        color: T.track

                        Rectangle {
                            width: Math.max(0, Math.min(1, volumeSlider.visualPosition)) * parent.width
                            height: parent.height
                            radius: 2.5
                            color: T.accent
                        }
                    }
                    handle: Rectangle {
                        x: volumeSlider.leftPadding + volumeSlider.visualPosition * (volumeSlider.availableWidth - width)
                        y: volumeSlider.topPadding + volumeSlider.availableHeight / 2 - height / 2
                        width: 14; height: 14; radius: 7
                        color: T.ink
                    }
                }
                Text {
                    textFormat: Text.PlainText
                    Layout.preferredWidth: 44
                    horizontalAlignment: Text.AlignRight
                    text: volumeSlider.pressed ? Math.round(volumeSlider.value) + '%' : (page.p.volumeText || '0%')
                    color: T.ink
                    font.family: T.family
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
            }
        }
    }

    // ------------------------------------------------------------------
    // Дорожки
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
            title: 'Аудио'
            options: page.audioOptions()
            emptyText: 'Аудиодорожки не найдены'
            onPicked: function (value) { app.selectAudio(Number(value)) }
        }

        TrackRow {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.alignment: Qt.AlignTop
            title: 'Субтитры'
            options: page.subOptions()
            actionGlyph: page.p.subVisibility ? 'subtitles' : 'subtitles_off'
            actionHint: page.p.subVisibility ? 'Скрыть субтитры' : 'Показать субтитры'
            actionChecked: !!page.p.subVisibility
            actionEnabled: (page.p.subTracks || []).length > 0
            emptyText: 'Дорожек субтитров нет'
            onPicked: function (value) { app.selectSubtitle(String(value)) }
            onActionClicked: app.toggleSubtitles()
        }
    }

    // ------------------------------------------------------------------
    // Быстрые действия
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing && (app.features.blur || app.features.night || app.features.shortcuts || app.features.sleep ||
                                  page.p.blurOn || page.p.nightOn || page.p.levelsOn || page.p.sleepActive)
        Layout.fillWidth: true
        spacing: 16

        ActionTile {
            visible: app.features.blur || !!page.p.blurOn
            glyph: 'blur_on'
            text: page.p.blurOn ? 'Блюр · вкл' : 'Блюр'
            checked: !!page.p.blurOn
            onClicked: app.playerAction('blur')
        }
        ActionTile {
            visible: app.features.night || !!page.p.nightOn
            glyph: 'mode_night'
            text: page.p.nightOn ? 'Ночной режим · вкл' : 'Ночной режим'
            checked: !!page.p.nightOn
            enabled: !page.p.levelsOn
            ToolTip.visible: hovered
            ToolTip.text: 'Ночной режим и нормализация работают по отдельности'
            onClicked: app.playerAction('night')
        }
        ActionTile {
            visible: app.features.shortcuts || page.p.levelsOn
            glyph: 'graphic_eq'
            text: 'Нормализация'
            checked: !!page.p.levelsOn
            enabled: !page.p.nightOn && (!!page.p.levelsOn || !!(page.p.audioTracks && page.p.audioTracks.length))
            ToolTip.visible: hovered
            ToolTip.text: 'Выравнивает тихие и громкие фрагменты. Используйте отдельно от ночного режима.'
            onClicked: app.normalizeAudio(!page.p.levelsOn)
        }
        ActionTile {
            visible: app.features.sleep || !!page.p.sleepActive
            glyph: 'timer'
            text: page.p.sleepActive ? 'Сон-таймер · ' + page.p.sleepText : 'Сон-таймер'
            checked: !!page.p.sleepActive
            onClicked: app.playerAction('sleep')
        }
    }

    // ------------------------------------------------------------------
    // Intro Skip
    // ------------------------------------------------------------------
    Rectangle {
        visible: page.playing && app.features.intro && (!page.cur || page.cur.kind !== "movie")
        Layout.fillWidth: true
        implicitHeight: 56
        radius: T.radius
        color: page.p.skipActive ? T.tint : T.panel

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 12
            spacing: 10

            UiIcon {
                glyph: 'skip_next'
                size: 20
                color: page.p.skipActive ? T.accent : T.muted
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: page.p.skipActive
                      ? 'Intro Skip · ' + (page.p.skipText || 'Найден фрагмент — пропустить?')
                      : 'Intro Skip · сейчас нет активного фрагмента'
                color: page.p.skipActive ? T.ink : T.muted
                font.family: T.family
                font.pixelSize: 15
                font.weight: page.p.skipActive ? Font.DemiBold : Font.Normal
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            UiButton {
                visible: !!page.p.skipActive
                primary: true
                glyph: 'skip_next'
                text: 'Пропустить'
                onClicked: app.skipAccept()
            }
            UiButton {
                visible: !!page.p.skipActive
                text: 'Оставить'
                onClicked: app.skipCancel()
            }
        }
    }

    // ------------------------------------------------------------------
    // Низ страницы плеера
    // ------------------------------------------------------------------
    RowLayout {
        visible: page.playing
        Layout.fillWidth: true
        Layout.topMargin: 2
        Layout.bottomMargin: 8
        spacing: 12

        UiButton {
            glyph: 'close'
            text: 'Закрыть mpv'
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
