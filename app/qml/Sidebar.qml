import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: rail
    readonly property var playback: app.playerIndicator
    color: T.bg

    component Entry: IconButton {
        id: entry
        required property string section
        readonly property bool chosen: app.navSection === section
        visible: app.features[section] !== false
        Layout.fillWidth: true
        Layout.preferredHeight: rail.height < 760 ? 42 : 50
        hint: text
        iconOnly: true
        ink: chosen ? T.accent : hovered ? T.ink : T.muted
        Accessible.selected: chosen
        onClicked: app.navigate(section)
        background: Rectangle {
            radius: T.radiusLg
            color: entry.chosen ? T.tint : entry.hovered ? T.hover : T.transparent
            border.color: entry.visualFocus ? T.accent : T.transparent
            Behavior on color { ColorAnimation { duration: T.speed } }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: (rail.width - 48) / 2
        anchors.rightMargin: anchors.leftMargin
        anchors.bottomMargin: 12
        spacing: rail.height < 760 ? 4 : 9
        Item {
            Layout.fillWidth: true
            Layout.preferredHeight: rail.Window.window.headerHeight
            ToolTip.visible: logoHover.hovered
            ToolTip.text: 'BetterMPV ' + app.version
            HoverHandler { id: logoHover }
            Canvas {
                width: 43; height: 36; scale: 0.88
                anchors.centerIn: parent
                readonly property color logoColor: T.accent
                onLogoColorChanged: requestPaint()
                onPaint: {
                    const c = getContext('2d')
                    c.reset()
                    c.fillStyle = logoColor
                    for (let i = 0; i < 2; ++i) {
                        const x = i * 10
                        c.beginPath()
                        c.moveTo(x, 33); c.lineTo(x + 9, 3)
                        c.lineTo(x + 16, 3); c.lineTo(x + 7, 33)
                        c.closePath(); c.fill()
                    }
                    c.beginPath()
                    c.moveTo(20,33); c.lineTo(29,3); c.lineTo(43,18)
                    c.closePath(); c.fill()
                }
            }
        }
        Item { Layout.preferredHeight: 12 }
        Entry { section: 'calendar'; glyph: 'event'; text: T.t('Календарь релизов') }
        Entry { section: 'history'; glyph: 'schedule'; text: T.t('История') }
        Entry { section: 'stats'; glyph: 'bar_chart'; text: T.t('Статистика') }
        Entry { section: 'player'; glyph: 'live_tv'; text: T.t('Сейчас в плеере') }
        Entry { section: 'storage'; glyph: 'pie_chart'; text: T.t('Хранилище') }
        Entry { section: 'status'; glyph: 'storage'; text: T.t('Статус и кэш') }
        Entry { section: 'settings'; glyph: 'settings'; text: T.t('Настройки') }
        Item { Layout.fillHeight: true }
        IconButton {
            Layout.fillWidth: true
            flatStyle: true
            spinning: app.refreshBusy
            glyph: app.refreshBusy ? 'autorenew' : 'refresh'
            hint: app.refreshBusy ? T.t('Обновляю…') : T.t('Обновить данные')
            enabled: !app.refreshBusy
            onClicked: app.manualRefresh()
        }
        IconButton {
            Layout.fillWidth: true
            flatStyle: true
            objectName: 'theme-toggle'
            readonly property bool dark: app.themeId === 'dark'
            glyph: dark ? 'light_mode' : 'dark_mode'
            hint: dark ? T.t('Включить светлую тему') : T.t('Включить тёмную тему')
            ink: T.accent
            onClicked: app.setTheme(dark ? 'light' : 'dark')
        }
        Rectangle { Layout.alignment: Qt.AlignHCenter; width: 30; height: 1; color: T.line }
        IconButton {
            Layout.topMargin: 4
            Layout.fillWidth: true
            flatStyle: true
            glyph: 'fiber_manual_record'
            ink: rail.playback.connected ? T.green : T.muted
            hint: {
                if (!rail.playback.running) return T.t('mpv не запущен')
                if (!rail.playback.connected) return T.t('mpv без связи')
                if (rail.playback.idle) return T.t('mpv без файла')
                return rail.playback.paused ? T.t('mpv на паузе') : T.t('mpv подключён')
            }
            onClicked: app.navigate('player')
        }
    }
}
