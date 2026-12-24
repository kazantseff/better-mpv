import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: rail
    property bool compact: false
    readonly property var playback: app.playerIndicator
    color: T.side

    Rectangle {
        anchors.right: parent.right
        height: parent.height
        width: 1
        color: T.line
    }

    component Entry: Button {
        id: entry
        required property string section
        required property string glyph
        property int count: -1
        readonly property bool chosen: app.navSection === section ||
            (app.page === 'show' && !app.navSection && section === 'library')
        visible: section === 'continue' ? app.features.continuePage : app.features[section] !== false
        Layout.fillWidth: true
        Layout.preferredHeight: Math.max(32, Math.min(48, Math.floor((rail.height - 246) / 13)))
        padding: 0
        hoverEnabled: true
        Accessible.name: text + (count >= 0 ? ' (' + count + ')' : '')
        ToolTip.visible: hovered && rail.compact
        ToolTip.text: Accessible.name
        onClicked: app.navigate(section)

        background: Rectangle {
            radius: T.radius
            color: entry.down ? T.raised : entry.chosen ? T.accent : entry.hovered ? T.hover : T.transparent
            border.width: entry.visualFocus ? 2 : 0
            border.color: T.ink
            Behavior on color { ColorAnimation { duration: T.speed } }
        }
        contentItem: RowLayout {
            spacing: 7
            UiIcon {
                Layout.leftMargin: rail.compact ? 0 : 10
                size: 20
                Layout.alignment: Qt.AlignCenter
                glyph: entry.glyph
                color: entry.chosen && !entry.down ? T.accentInk : T.ink
            }
            Text {
                visible: !rail.compact
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.preferredWidth: 1
                text: entry.text
                font.family: T.family
                font.pixelSize: 13
                font.weight: entry.chosen ? Font.ExtraBold : Font.DemiBold
                color: entry.chosen && !entry.down ? T.accentInk : T.ink
                wrapMode: Text.WordWrap
                maximumLineCount: 2
                elide: Text.ElideRight
            }
            Rectangle {
                visible: !rail.compact && entry.count >= 0
                Layout.rightMargin: 9
                implicitWidth: Math.max(23, number.implicitWidth + 10)
                implicitHeight: 20
                color: entry.chosen && !entry.down ? T.bg : T.transparent
                border.color: entry.chosen ? T.transparent : T.line
                radius: 2
                Text {
                    id: number
                    anchors.centerIn: parent
                    text: entry.count
                    color: entry.chosen ? T.accent : T.muted
                    font.family: T.mono
                    font.pixelSize: 13
                    font.bold: true
                }
            }
        }
    }

    component GroupTitle: RowLayout {
        required property string label
        Layout.fillWidth: true
        Layout.preferredHeight: rail.height < 780 ? 20 : 29
        spacing: 10
        Text {
            visible: !rail.compact
            text: parent.label
            Layout.leftMargin: 10
            font.family: T.mono
            font.pixelSize: 12
            font.bold: true
            font.letterSpacing: 1.5
            color: T.muted
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: T.line }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: rail.compact ? 10 : 14
        spacing: rail.height < 780 ? 2 : 4
        Row {
            Layout.alignment: rail.compact ? Qt.AlignHCenter : Qt.AlignLeft
            Layout.leftMargin: rail.compact ? 0 : 10
            Layout.preferredHeight: rail.height < 780 ? 50 : 64
            spacing: 8
            Canvas {
                width: 43; height: 36
                anchors.verticalCenter: parent.verticalCenter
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
            Text {
                anchors.verticalCenter: parent.verticalCenter
                visible: !rail.compact
                text: 'BETTER-MPV'
                color: T.ink
                font.family: T.display
                font.pixelSize: 25
                font.bold: true
                font.letterSpacing: -0.6
            }
            Rectangle {
                visible: !rail.compact && !!app.version
                y: parent.height / 2 - 15
                width: ver.implicitWidth + 8; height: 18
                color: T.transparent; border.color: T.ink
                Text { id: ver; anchors.centerIn: parent; text: app.version; font.family: T.mono; font.pixelSize: 11; color: T.ink }
            }
        }
        GroupTitle { label: T.t('МЕДИАТЕКА') }
        Entry { section: 'continue'; glyph: 'history'; text: T.t('Продолжить просмотр'); count: app.counts.continue }
        Entry { section: 'backlog'; glyph: 'bookmark'; text: T.t('На потом'); count: app.recommendations.backlogKeys.length }
        Entry { section: 'recent'; glyph: 'new_releases'; text: T.t('Недавно добавлено') }
        Entry { section: 'movie'; glyph: 'movie'; text: T.t('Фильмы'); count: app.counts.movie }
        Entry { section: 'series'; glyph: 'tv'; text: T.t('Сериалы'); count: app.counts.series }
        Entry { section: 'anime'; glyph: 'auto_awesome'; text: T.t('Аниме'); count: app.counts.anime }
        Entry { section: 'library'; glyph: 'video_library'; text: T.t('Вся библиотека'); count: app.counts.all }
        GroupTitle { label: T.t('ПРОСМОТР'); visible: app.features.history !== false || app.features.stats !== false }
        Entry { section: 'history'; glyph: 'schedule'; text: T.t('История') }
        Entry { section: 'stats'; glyph: 'bar_chart'; text: T.t('Статистика') }
        GroupTitle { label: T.t('УПРАВЛЕНИЕ') }
        Entry { section: 'player'; glyph: 'live_tv'; text: T.t('Сейчас в плеере') }
        Entry { section: 'storage'; glyph: 'pie_chart'; text: T.t('Хранилище') }
        Entry { section: 'status'; glyph: 'storage'; text: T.t('Статус и кэш') }
        Entry { section: 'settings'; glyph: 'settings'; text: T.t('Настройки') }

        Item { Layout.fillHeight: true }
        Rectangle { Layout.fillWidth: true; height: 1; color: T.line }
        IconButton {
            Layout.topMargin: 4
            Layout.fillWidth: true
            alignStart: !rail.compact
            flatStyle: true
            glyph: 'fiber_manual_record'
            ink: rail.playback.connected ? T.green : T.muted
            hint: {
                if (!rail.playback.running) return T.t('mpv не запущен')
                if (!rail.playback.connected) return T.t('mpv без связи')
                if (rail.playback.idle) return T.t('mpv без файла')
                return rail.playback.paused ? T.t('mpv на паузе') : T.t('mpv подключён')
            }
            text: rail.compact ? '' : hint
            onClicked: app.navigate('player')
        }
    }
}
