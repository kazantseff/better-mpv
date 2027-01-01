import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

RowLayout {
    id: bar
    required property var panel
    required property var clock
    required property bool playing
    required property string afterOutroPath
    property var host: Window.window
    readonly property bool mini: !!host && host.mini
    readonly property bool expanded: !!host && host.cinema
    readonly property var current: panel.current
    spacing: 2

    component TransportButton: IconButton {
        id: button
        property int iconSize: 20
        flatStyle: true
        implicitWidth: 34
        implicitHeight: 34
        contentItem: UiIcon {
            glyph: button.glyph
            size: button.iconSize
            color: button.hovered || button.down ? T.accent : button.ink
        }
    }
    component Rail: Slider {
        id: slider
        hoverEnabled: true
        padding: 5
        Layout.preferredHeight: 32
        background: Rectangle {
            x: slider.leftPadding
            y: Math.round((slider.height - height) / 2)
            width: slider.availableWidth
            height: 3
            radius: 1.5
            color: T.track
            Rectangle {
                width: slider.visualPosition * parent.width
                height: parent.height
                radius: parent.radius
                color: T.accent
            }
        }
        handle: Rectangle {
            x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
            y: Math.round((slider.height - height) / 2)
            width: 9; height: 9; radius: width / 2
            color: slider.visualFocus ? T.ink : T.accent
            scale: slider.pressed || slider.hovered || slider.visualFocus ? 1.3 : 1
            Behavior on scale { NumberAnimation { duration: 100 } }
        }
    }
    component Readout: Text {
        font.family: T.mono
        font.pixelSize: 13
        color: T.muted
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
    }

    function syncSliders(resetVolume = false) {
        if (seekSlider && !seekSlider.pressed) {
            let maxValue = Math.max(0, Number(bar.panel.duration) || 0)
            seekSlider.value = Math.max(0, Math.min(Number(bar.clock.position) || 0, maxValue))
        }
        if (volumeSlider && (!volumeSlider.pressed || resetVolume)) {
            // Keep the scale fixed when dragging down from a level above 100%.
            let volume = Math.max(0, Number(bar.panel.volumeInt) || 0)
            volumeSlider.to = Math.max(100, volume)
            volumeSlider.value = volume
        }
    }

    Component.onCompleted: syncSliders()

    onClockChanged: syncSliders()
    onPanelChanged: syncSliders()
    Connections {
        target: app
        function onSlidersReset() { bar.syncSliders(true) }
    }


    TransportButton {
        visible: !bar.mini
        glyph: 'replay_10'
        hint: T.t('Назад на 10 с')
        onClicked: app.seekBy(-10)
    }
    TransportButton {
        glyph: bar.panel.paused ? 'play_arrow' : 'pause'
        iconSize: 24
        ink: T.accent
        hint: bar.panel.paused ? T.t('Продолжить') : T.t('Пауза')
        onClicked: app.togglePause()
    }
    TransportButton {
        visible: !bar.mini
        glyph: 'forward_10'
        hint: T.t('Вперёд на 10 с')
        onClicked: app.seekBy(10)
    }
    TransportButton {
        objectName: 'next-episode'
        visible: !!bar.current && bar.current.kind !== 'movie'
        glyph: 'skip_next'
        hint: bar.panel.nextLabel ? T.t('Следующая серия · ') + bar.panel.nextLabel : T.t('Следующая серия')
        enabled: !!bar.panel.nextAvailable
        onClicked: {
            if (bar.afterOutroPath) app.playAfterOutro(bar.afterOutroPath)
            else app.nextEpisode()
        }
    }

    // Reserve room for hours even when the countdown drops below an hour.
    TextMetrics {
        id: timeWidth
        font: remaining.font
        text: '−' + bar.panel.durationText
    }
    Readout {
        visible: !bar.mini
        Layout.leftMargin: 8
        Layout.preferredWidth: Math.max(42, timeWidth.advanceWidth)
        color: T.ink
        text: seekSlider.dragging ? T.time(seekSlider.value) : (bar.clock.positionText || '0:00')
    }
    Rail {
        id: seekSlider
        Layout.fillWidth: true
        Accessible.name: T.t('Перемотка')
        from: 0
        to: bar.panel.duration > 0 ? Number(bar.panel.duration) : 1
        onToChanged: bar.syncSliders()
        stepSize: 0.1
        enabled: Number(bar.panel.duration) > 0
        property bool dragging: false
        property string dragPath: ''
        HoverHandler { id: seekHover }
        Readout {
            id: preview
            objectName: 'seek-preview'
            visible: seekHover.hovered && seekSlider.enabled && bar.playing &&
                     !!bar.host && !bar.host.tool && !bar.host.tracksOpen
            x: Math.round(seekHover.point.position.x - width / 2)
            // Keep the entire label on the Qt side of the video boundary. A moving
            // native window mask can reach the screen a frame before the text.
            y: -12
            height: 20
            verticalAlignment: Text.AlignVCenter
            leftPadding: 8
            rightPadding: 8
            color: T.panel
            font.bold: true
            text: {
                if (!visible) return ''
                if (seekSlider.dragging) return T.time(seekSlider.value)
                // The handle's center travels between the two padded endpoints.
                const handleWidth = seekSlider.handle.width
                const offset = seekHover.point.position.x - seekSlider.leftPadding - handleWidth / 2
                const span = Math.max(1, seekSlider.availableWidth - handleWidth)
                const fraction = Math.max(0, Math.min(1, offset / span))
                const target = seekSlider.valueAt(seekSlider.mirrored ? 1 - fraction : fraction)
                return T.time(Math.min(target, seekSlider.to))
            }
            Rectangle {
                z: -1
                anchors.fill: parent
                radius: 5
                color: T.ink
            }
        }
        onPressedChanged: {
            if (pressed) {
                dragPath = bar.current ? bar.current.path : ''
                dragging = true
            } else {
                dragging = false
                if (bar.playing && bar.current.path === dragPath && !app.playerBusy && enabled)
                    app.seek(value)
                else
                    bar.syncSliders()
            }
        }
    }
    Readout {
        id: remaining
        objectName: 'time-remaining'
        Layout.preferredWidth: Math.max(42, timeWidth.advanceWidth)
        Layout.rightMargin: 8
        text: bar.clock.duration <= 0 ? '—' : seekSlider.dragging
              ? '−' + T.time(Math.max(0, bar.clock.duration - seekSlider.value))
              : bar.clock.remainingText
    }

    TransportButton {
        glyph: bar.panel.mute ? 'volume_off' : 'volume_up'
        hint: bar.panel.mute ? T.t('Включить звук') : T.t('Выключить звук')
        onClicked: app.toggleMute()
    }
    Rail {
        id: volumeSlider
        visible: !bar.mini
        Layout.preferredWidth: bar.width < 900 ? 76 : 96
        Accessible.name: T.t('Громкость')
        from: 0
        to: 100
        stepSize: 1
        onMoved: if (bar.playing && !app.playerBusy) app.setVolume(value)
        onPressedChanged: if (!pressed) to = Math.max(100, value)
    }
    Readout {
        visible: !bar.mini
        Layout.preferredWidth: 36
        Layout.rightMargin: 6
        text: Math.round(volumeSlider.value) + '%'
    }
    TransportButton {
        objectName: 'quick-episodes'
        visible: !bar.mini && !!bar.current?.showId && bar.current.kind !== 'movie'
        glyph: 'format_list_numbered'
        hint: T.t('Выбрать серию')
        onClicked: bar.host.tool = 'episodes'
    }
    TransportButton {
        objectName: 'video-picture'
        visible: !bar.mini && !!bar.panel.pictureSupported
        ToolTip.visible: hovered && !bar.host.tool
        glyph: 'tune'
        hint: T.t('Шейдеры')
        ink: bar.panel.shader !== 'off' || bar.panel.deband ? T.accent : T.ink
        onClicked: bar.host.tool = 'picture'
    }
    UiButton {
        objectName: 'video-speed'
        visible: !bar.mini
        text: Number((bar.panel.speed || 1).toFixed(3)) + '×'
        font.pixelSize: 13
        implicitWidth: 68
        implicitHeight: 34
        flatStyle: true
        Accessible.name: T.t('Скорость воспроизведения') + ' ' + text
        onClicked: bar.host.tool = 'speed'
    }
    TransportButton {
        objectName: 'video-pip'
        visible: app.embeddedVideo
        glyph: bar.mini ? 'open_in_full' : 'picture_in_picture_alt'
        hint: bar.mini ? T.t('Вернуться в плеер') : T.t('Картинка в картинке')
        onClicked: bar.host.setMini(!bar.mini)
    }
    TransportButton {
        objectName: 'video-tracks'
        visible: bar.expanded
        glyph: 'subtitles'
        hint: T.t('Аудио и субтитры')
        ink: bar.host && bar.host.tracksOpen ? T.accent : T.ink
        onClicked: bar.host.tracksOpen = !bar.host.tracksOpen
    }
    TransportButton {
        objectName: 'video-fullscreen'
        visible: app.embeddedVideo && !bar.mini
        glyph: bar.expanded ? 'fullscreen_exit' : 'fullscreen'
        hint: bar.expanded ? T.t('Выйти из полноэкранного режима (Esc)') : T.t('На весь экран (F)')
        onClicked: bar.host.setCinema(!bar.expanded)
    }
}
