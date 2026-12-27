import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    property var show: ({})
    property bool detail: false
    property bool preview: false

    readonly property var pr: show && show.progress ? show.progress : null
    readonly property string title: show ? String(show.displayTitle || show.folder || '') : ''
    readonly property string bgPath: show ? String(show.backdropUrl || show.posterUrl || '') : ''
    readonly property string posterPath: show ? String(show.posterUrl || '') : ''
    readonly property bool hasStill: !!(show && show.backdropUrl)
    readonly property bool compact: width < 960
    readonly property int inset: compact ? 20 : 32
    readonly property int copyWidth: Math.round(width * (compact ? 0.57 : 0.52))

    function cap(text) {
        var s = String(text || '')
        return s.length > 0 ? s.charAt(0).toUpperCase() + s.slice(1) : s
    }
    function kickerText() {
        if (!show || !show.id) return ''
        if (show.fileless) return [show.kindLabel, T.t('Без файла'),
            show.watched ? T.t('Просмотрено') : T.t('Не просмотрено')].join(' · ')
        if (preview) return [show.kindLabel, pr && pr.cardStatus].filter(Boolean).join(' · ')
        if (show.kind === 'movie') return T.t('Фильм')
        if (detail) return show.seasonCountText + ' · ' + show.episodeCountText
        if (pr && pr.activeLabel) return String(pr.activeLabel) + ' · ' + String(show.kindLabel || T.t('Сериал'))
        return String(show.kindLabel || T.t('Сериал'))
    }

    readonly property int baseHeight: detail && show && show.kind !== 'movie' ? 338 :
        Math.max(360, Math.min(preview || detail || app.counts.continue === 1 ? 570 : 410, width * 0.47))

    color: T.panel
    implicitHeight: Math.max(baseHeight, contentCol.implicitHeight + 2 * inset)
    border.color: pointer.containsMouse ? T.accent : T.line

    Item {
        anchors.right: parent.right
        width: parent.width - root.copyWidth
        height: parent.height
        clip: true
        Rectangle { anchors.fill: parent; color: T.film }
        Image {
            id: still
            anchors.fill: parent
            source: root.bgPath
            sourceSize.width: 1280
            fillMode: root.hasStill ? Image.PreserveAspectCrop : Image.PreserveAspectFit
            asynchronous: true
            visible: status === Image.Ready
        }
        Image {
            anchors.fill: parent
            source: root.visible && (!root.bgPath || still.status === Image.Error) ? T.artwork : ''
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
        }
        FilmEdge { height: parent.height }
        Rectangle {
            visible: root.hasStill && !!root.posterPath
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: root.inset
            width: Math.min(174, Math.round(parent.height * 0.36))
            height: Math.round(width * 1.5)
            color: T.bg
            Poster {
                anchors.fill: parent
                anchors.margins: 5
                path: root.posterPath
                title: root.title
            }
        }
    }

    MouseArea {
        id: pointer
        anchors.fill: parent
        enabled: root.preview
        hoverEnabled: enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: app.openShow(root.show.id)
    }

    ColumnLayout {
        id: contentCol
        x: root.inset
        anchors.verticalCenter: parent.verticalCenter
        width: Math.max(1, root.copyWidth - 2 * root.inset)
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Rectangle {
                width: 9; height: 9
                rotation: 45; color: T.accent
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: root.kickerText().toUpperCase()
                color: T.accent
                font.family: T.mono
                font.pixelSize: 13
                font.weight: Font.DemiBold
                font.letterSpacing: 1.4
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            Layout.topMargin: 10
            text: root.title
            fontSizeMode: Text.Fit
            minimumPixelSize: root.compact ? 29 : 36
            color: T.ink
            font.family: T.display
            font.pixelSize: root.compact ? 38 : Math.min(62, root.width * 0.047)
            font.capitalization: Font.AllUppercase
            font.weight: Font.Bold
            font.letterSpacing: -1.0
            lineHeightMode: Text.FixedHeight
            lineHeight: Math.round(font.pixelSize * 1.14)
            bottomPadding: 6
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
        }

        Flow {
            Layout.fillWidth: true
            Layout.topMargin: 14
            spacing: 8

            Tag {
                objectName: 'full-watches'
                visible: root.detail && !!root.show?.playCount
                text: T.t('Полных просмотров') + ' · ' + (root.show?.playCount || 0)
                ink: T.green
            }
            Tag {
                visible: root.preview && !!root.show?.personalRating
                text: T.t('Моя оценка') + ' ' + (root.show?.personalRating || 0) + '/10'
                ink: T.green
            }
            Tag {
                width: Math.min(implicitWidth, parent.width)
                visible: !!root.show?.missing
                text: T.t('Нет на диске')
            }
            Tag {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.hasRating)
                glyph: 'star'
                text: root.show ? String(root.show.ratingText || '') : ''
                ink: T.accent
            }
            Tag {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.hasYear)
                text: root.show ? String(root.show.yearText || '') : ''
                ink: T.ink
            }
            Tag {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.genresText && root.show.genresText.length > 0)
                text: root.show ? String(root.show.genresText || '') : ''
                ink: T.ink
            }
            Tag {
                width: Math.min(implicitWidth, parent.width)
                visible: !!root.show && !root.show.fileless && root.show.kind !== "movie" && (root.preview || !root.show.genresText)
                text: root.show ? String(root.show.episodeCountText || '') : ''
                ink: T.ink
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            Layout.maximumWidth: 610
            Layout.topMargin: 14
            visible: text.length > 0
            text: {
                if (!root.show) return ''
                var ov = String(root.show.overview || '')
                if (ov.length > 0) return ov
                if (app.metaFetching && !root.show.metaAvailable) return T.t('Загружаем описание и постер…')
                return ''
            }
            color: T.ink2
            font.family: T.family
            font.pixelSize: root.compact ? 14 : 15
            lineHeight: 1.28
            wrapMode: Text.Wrap
            maximumLineCount: root.detail || root.preview ? 4 : 3
            elide: Text.ElideRight
        }

        ColumnLayout {
            visible: root.pr !== null || !!root.show?.releaseLabel
            Layout.fillWidth: true
            Layout.maximumWidth: Math.min(456, root.width * 0.45)
            Layout.topMargin: 15
            spacing: 7

            RowLayout {
                visible: !!root.pr?.remainingLabel
                Layout.fillWidth: true
                spacing: 14

                ProgressLine {
                    Layout.fillWidth: true
                    fraction: root.pr ? Number(root.pr.percentBar || 0) / 100.0 : 0
                    fillColor: root.pr && root.pr.barGreen ? T.green : T.accent
                }
                Text {
                    textFormat: Text.PlainText
                    text: root.pr ? root.cap(root.pr.remainingLabel || '') : ''
                    color: root.pr && root.pr.barGreen ? T.green : T.ink
                    font.family: T.family
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                visible: text.length > 0
                text: root.pr ? String(root.pr.caption || '') : (root.show?.releaseLabel || '')
                color: T.muted
                font.family: T.family
                font.pixelSize: 13
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        Flow {
            Layout.fillWidth: true
            Layout.topMargin: 18
            spacing: 10

            UiButton {
                width: Math.min(implicitWidth, parent.width)
                visible: !root.preview && !root.show?.missing && !root.show?.fileless
                primary: true
                glyph: 'play_arrow'
                text: !app.features.resume && root.pr && root.pr.resumeKind === 'continue' ? T.t('Сначала') : root.pr ? (root.pr.primaryLabel || T.t('Смотреть')) : (root.show ? (root.show.primaryLabel || T.t('Смотреть')) : T.t('Смотреть'))
                enabled: !!(root.show && (root.pr ? root.pr.primaryPath : root.show.primaryPath))
                onClicked: app.playShow(root.show.id)
            }
            UiButton {
                width: Math.min(implicitWidth, parent.width)
                visible: !root.preview && !!(root.pr && root.pr.showNext)
                glyph: 'skip_next'
                text: root.width >= 970 && root.pr && root.pr.nextLabel ? T.t('Следующая серия · ') + root.pr.nextLabel : T.t('Следующая серия')
                onClicked: app.playShowNext(root.show.id)
            }
            UiButton {
                width: Math.min(implicitWidth, parent.width)
                visible: root.detail && (app.features.resume || !root.pr || root.pr.resumeKind !== 'continue') && !!(root.show && root.show.restartLabel && root.show.restartLabel.length > 0)
                glyph: 'restart_alt'
                text: root.show ? String(root.show.restartLabel || '') : ''
                onClicked: app.playEpisode(root.pr.activePath, root.show.id, true)
            }
            UiButton {
                width: Math.min(implicitWidth, parent.width)
                visible: !root.detail
                primary: root.preview
                glyph: root.preview ? 'arrow_forward' : 'info'
                text: T.t('Подробнее')
                onClicked: app.openShow(root.show.id)
            }
        }
    }
}
