import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    property var show: ({})

    readonly property var pr: show && show.progress ? show.progress : ({})
    readonly property string title: show ? String(show.displayTitle || show.folder || '') : ''
    readonly property string artPath: show ? String(show.backdropUrl || show.posterUrl || '') : ''
    readonly property real artHeight: Math.min(236, Math.max(120, width * 0.49))

    function shortLeft() {
        let pr = root.pr
        if (!pr) return ''
        if (Number(pr.remainingSeconds || 0) > 0) {
            let mins = Math.max(1, Math.ceil(Number(pr.remainingSeconds) / 60))
            return mins + T.t(' мин')
        }
        return String(pr.remainingLabel || '')
    }

    implicitHeight: artHeight + 68
    radius: T.radiusLg
    color: T.transparent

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
        frameColor: T.bg
    }

    // Click the image to resume.
    MouseArea {
        id: artMouse
        objectName: 'resume-image'
        anchors.fill: art
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: app.playShow(root.show.id)
    }

    Rectangle {
        anchors.fill: art
        radius: art.imageRadius
        color: T.veil
        opacity: artMouse.containsMouse ? 0.5 : 0
        Behavior on opacity { NumberAnimation { duration: T.speed } }
    }
    UiIcon {
        anchors.centerIn: art
        visible: artMouse.containsMouse
        glyph: 'play_circle'
        size: 56
        color: 'white'
    }

    ProgressLine {
        anchors.left: art.left
        anchors.right: art.right
        anchors.bottom: art.bottom
        anchors.leftMargin: 12
        anchors.rightMargin: 12
        anchors.bottomMargin: 10
        fraction: Number(root.pr.percentBar || 0) / 100.0
        fillColor: root.pr.barGreen ? T.green : T.accent
    }

    Tag {
        anchors.right: art.right
        anchors.bottom: art.bottom
        anchors.rightMargin: 12
        anchors.bottomMargin: 22
        visible: !!root.show?.id && !!text
        text: root.shortLeft()
        bg: Qt.alpha(T.film, 0.85)
        ink: 'white'
    }

    RowLayout {
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: art.bottom
        anchors.bottom: parent.bottom
        anchors.leftMargin: 0
        anchors.rightMargin: 0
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
            hint: T.t('Подробнее')
            flatStyle: true
            onClicked: app.openShow(root.show.id)
        }
    }
}
