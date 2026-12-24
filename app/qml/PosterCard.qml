import QtQuick

Item {
    id: card
    property var show: ({})

    readonly property var pr: show && show.progress ? show.progress : null
    readonly property string title: show ? String(show.displayTitle || show.folder || '') : ''
    readonly property string artPath: show ? String(show.posterUrl || '') : ''
    readonly property real posterHeight: art.height
    readonly property bool isAnime: show ? show.kind === 'anime' : false
    readonly property bool isFinished: !!show?.watched
    readonly property string topRightText: isAnime ? T.t('Аниме') : (isFinished ? T.t('Просмотрено') : '')
    readonly property color topRightInk: isAnime ? T.ink : T.green

    implicitHeight: art.height + 64
    implicitWidth: 182

    function secondLine() {
        if (!show) return ''
        if (show.fileless) return T.t('Без файла') + ' · ' + (show.watched ? T.t('Просмотрено') : T.t('Не просмотрено'))
        if (app.page === 'recent') return show.addedText + '   ·   ' + ([show.newestLabel, show.newestTitle].filter(Boolean).join(' · ') || show.kindLabel)
        if (pr) return String(pr.cardStatus || '')
        var parts = []
        if (show.hasYear) parts.push(String(show.yearText || ''))
        if (show.episodeCountText) parts.push(String(show.episodeCountText))
        return parts.join(' · ')
    }

    Poster {
        id: art
        width: parent.width
        height: width * 1.5
        path: card.artPath
        title: card.title
        hue: Number(card.show.hue || 0)
        imageRadius: T.radiusLg

        Tag {
            id: rating
            visible: !!(card.show && card.show.hasRating)
            x: 10
            y: 10
            glyph: 'star'
            text: card.show ? String(card.show.ratingText || '') : ''
            ink: T.accent
        }
        Tag {
            visible: card.topRightText.length > 0
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.rightMargin: 10
            anchors.topMargin: rating.visible && parent.width < rating.width + width + 26 ? 42 : 10
            text: card.topRightText
            ink: card.topRightInk
        }
        Tag {
            visible: !!card.show?.personalRating
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: 10
            text: (card.show?.personalRating || 0) + '/10'
            glyph: 'person'
            ink: T.green
        }
        Tag {
            visible: !!card.show?.missing
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            anchors.margins: 10
            width: Math.min(implicitWidth, parent.width - (card.show?.personalRating ? 104 : 20))
            text: T.t('Нет на диске')
        }
        ProgressLine {
            visible: card.pr !== null
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.leftMargin: 1
            anchors.rightMargin: 1
            anchors.bottomMargin: 1
            implicitHeight: 4
            fraction: card.pr ? Number(card.pr.percentBar || 0) / 100.0 : 0
            fillColor: card.pr && card.pr.barGreen ? T.green : T.accent
        }
    }

    Text {
        textFormat: Text.PlainText
        width: parent.width
        y: art.height + 10
        text: card.title
        color: pointer.containsMouse ? T.accent : T.ink
        font.family: T.family
        font.pixelSize: 16
        font.weight: Font.Bold
        elide: Text.ElideRight
        maximumLineCount: 1
    }

    Text {
        textFormat: Text.PlainText
        width: parent.width
        y: art.height + 36
        text: card.secondLine()
        color: T.muted
        font.family: T.family
        font.pixelSize: 13
        elide: Text.ElideRight
        maximumLineCount: 1
    }

    Rectangle {
        anchors.fill: art
        color: T.transparent
        border.color: T.accent
        border.width: 3
        opacity: pointer.containsMouse ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: T.speed } }
    }
    MouseArea {
        id: pointer
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: app.openShow(card.show.id)
    }
}
