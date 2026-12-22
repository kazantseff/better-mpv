import QtQuick
import QtQuick.Layouts
import 'theme.js' as T

Rectangle {
    id: root
    property var show: ({})

    readonly property var pr: show && show.progress ? show.progress : ({})
    readonly property string title: show ? String(show.displayTitle || show.folder || '') : ''
    readonly property string artPath: show ? String(show.backdropUrl || show.posterUrl || '') : ''
    readonly property real artHeight: Math.min(236, Math.max(120, width * 0.54))

    function shortLeft() {
        let pr = root.pr
        if (!pr) return ''
        if (Number(pr.remainingSeconds || 0) > 0) {
            let mins = Math.max(1, Math.ceil(Number(pr.remainingSeconds) / 60))
            return mins + ' мин'
        }
        return String(pr.remainingLabel || '')
    }

    implicitHeight: artHeight + 88
    radius: T.radiusLg
    color: T.panel
    border.color: artMouse.containsMouse ? T.accent : T.line

    Poster {
        id: art
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        height: root.artHeight
        path: root.artPath
        title: root.title
        hue: Number(root.show.hue || 0)
        imageRadius: T.radiusLg
    }

    // Клик по изображению — продолжить просмотр.
    MouseArea {
        id: artMouse
        anchors.fill: art
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: app.playShow(root.show.id)
    }

    Rectangle {
        anchors.fill: art
        color: T.veil
        opacity: artMouse.containsMouse ? 0.5 : 0
        Behavior on opacity { NumberAnimation { duration: T.speed } }
    }
    UiIcon {
        anchors.centerIn: art
        visible: artMouse.containsMouse
        glyph: 'play_circle'
        size: 56
        color: T.accentInk
    }

    ProgressLine {
        anchors.left: art.left
        anchors.right: art.right
        anchors.bottom: art.bottom
        anchors.leftMargin: 1
        anchors.rightMargin: 1
        anchors.bottomMargin: 1
        fraction: Number(root.pr.percentBar || 0) / 100.0
        fillColor: root.pr.barGreen ? T.green : T.accent
    }

    Tag {
        anchors.right: art.right
        anchors.bottom: art.bottom
        anchors.rightMargin: 12
        anchors.bottomMargin: 14
        visible: root.show && root.show.id
        text: root.shortLeft()
        ink: T.ink
    }

    RowLayout {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: art.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 16
        anchors.rightMargin: 10
        anchors.topMargin: 9
        anchors.bottomMargin: 8
        spacing: 8

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 3

            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: root.title
                color: T.ink
                font.family: T.family
                font.pixelSize: 18
                font.weight: Font.Bold
                elide: Text.ElideRight
                maximumLineCount: 1

                TapHandler { onTapped: app.openShow(root.show.id) }
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: {
                    let parts = []
                    if (root.pr.activeLabel) parts.push(String(root.pr.activeLabel))
                    if (root.pr.caption) parts.push(String(root.pr.caption))
                    else if (root.show && root.show.kindLabel) parts.push(String(root.show.kindLabel))
                    return parts.join(' · ')
                }
                color: T.muted
                font.family: T.family
                font.pixelSize: 14
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        IconButton {
            glyph: 'info'
            hint: 'Подробнее'
            flatStyle: true
            onClicked: app.openShow(root.show.id)
        }
    }
}
