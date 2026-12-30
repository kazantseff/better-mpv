import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Rectangle {
    id: root
    property var show: ({})
    property bool detail: false
    property bool hasShelf: false
    property bool preview: false

    readonly property var pr: show && show.progress ? show.progress : null
    readonly property string title: show ? String(show.displayTitle || show.folder || '') : ''
    readonly property bool home: !detail && !preview
    readonly property bool compact: width < 1100 || Window.height < 760
    readonly property int inset: home ? Window.window.sideGap : 16
    readonly property int header: home ? Window.window.headerHeight : 0
    readonly property bool frameArt: detail && !!show?.backdropUrl
    readonly property int copyWidth: Math.min(700, width * (frameArt ? 0.48 : compact ? 0.58 : 0.52))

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

    readonly property int baseHeight: home ? Math.round(Window.height * (hasShelf ? 0.60 : 0.86))
                                           : preview ? Math.min(540, width * 0.47)
                                           : frameArt ? Math.max(320, Math.min(width * 0.375, Window.height * 0.52)) : 320
    color: T.bg
    implicitHeight: Math.max(baseHeight, header + contentCol.implicitHeight + (compact ? 28 : 64))

    Backdrop {
        anchors.fill: parent
        artwork: root.show?.backdropUrl || ''
        poster: root.show?.posterUrl || ''
        header: root.home
        frameArt: root.frameArt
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
        y: Math.round(root.header + (root.height - root.header - height) / 2)
        width: root.copyWidth - root.inset
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            UiIcon {
                glyph: root.home ? 'play_circle' : root.show?.kind === 'movie' ? 'movie' : 'tv'
                size: 19
                color: T.accent
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: root.home ? T.t('Продолжить просмотр') : root.kickerText()
                color: T.accent
                font.family: T.family
                font.pixelSize: 14
                font.weight: Font.Bold
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            Layout.topMargin: 6
            text: root.title
            id: headline
            objectName: 'hero-title'
            readonly property int displaySize: root.home ? (root.compact ? 48 : 68) : 44
            TextMetrics {
                id: titleMeasure
                text: root.title
                font.family: T.family
                font.pixelSize: headline.displaySize
                font.weight: Font.ExtraBold
            }
            color: T.ink
            font.family: T.family
            font.pixelSize: Math.max(root.compact ? 30 : 36, Math.floor(displaySize *
                Math.min(1, width * 1.8 / Math.max(1, titleMeasure.advanceWidth))))
            font.weight: Font.ExtraBold
            font.letterSpacing: root.home ? -1.5 : -1
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
            HoverHandler { id: titleHover }
            ToolTip.visible: truncated && titleHover.hovered
            ToolTip.text: text
        }

        Flow {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 18

            component Fact: Tag {
                bg: T.transparent
                padding: 0
                textSize: root.compact ? 13 : 14
                ink: T.ink2
            }

            Fact {
                visible: root.home
                text: root.kickerText()
            }
            Fact {
                objectName: 'full-watches'
                visible: root.detail && !!root.show?.playCount
                text: T.t('Полных просмотров') + ' · ' + (root.show?.playCount || 0)
                ink: T.green
            }
            Fact {
                visible: root.preview && !!root.show?.personalRating
                text: T.t('Моя оценка') + ' ' + (root.show?.personalRating || 0) + '/10'
                ink: T.green
            }
            Fact {
                width: Math.min(implicitWidth, parent.width)
                visible: !!root.show?.missing
                text: T.t('Нет на диске')
            }
            Fact {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.hasRating)
                glyph: 'star'
                text: root.show ? String(root.show.ratingText || '') : ''
                ink: T.gold
            }
            Fact {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.hasYear)
                text: root.show ? String(root.show.yearText || '') : ''
            }
            Fact {
                width: Math.min(implicitWidth, parent.width)
                visible: !!(root.show && root.show.genresText && root.show.genresText.length > 0)
                text: root.show ? String(root.show.genresText || '') : ''
            }
            Fact {
                width: Math.min(implicitWidth, parent.width)
                visible: !!root.show && !root.show.fileless && root.show.kind !== "movie" && (root.preview || !root.show.genresText)
                text: root.show ? String(root.show.episodeCountText || '') : ''
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            Layout.maximumWidth: root.width * 0.40
            Layout.topMargin: 10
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
            font.pixelSize: root.compact ? 14 : 16
            lineHeight: 1.23
            wrapMode: Text.Wrap
            maximumLineCount: root.detail || root.preview ? 4 : root.compact ? 2 : 3
            elide: Text.ElideRight
        }

        ColumnLayout {
            visible: root.pr !== null || !!root.show?.releaseLabel
            Layout.fillWidth: true
            Layout.maximumWidth: Math.min(456, root.width * 0.45)
            Layout.topMargin: 16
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
                objectName: 'hero-play'
                implicitHeight: root.compact ? 44 : 50
                implicitWidth: Math.ceil(contentItem.implicitWidth) + 40
                width: Math.min(implicitWidth, parent.width)
                visible: !root.preview && !root.show?.missing && !root.show?.fileless
                primary: true
                glyph: 'play_arrow'
                text: !app.features.resume && root.pr && root.pr.resumeKind === 'continue' ? T.t('Сначала') : root.pr ? (root.pr.primaryLabel || T.t('Смотреть')) : (root.show ? (root.show.primaryLabel || T.t('Смотреть')) : T.t('Смотреть'))
                enabled: !!(root.show && (root.pr ? root.pr.primaryPath : root.show.primaryPath))
                onClicked: app.playShow(root.show.id)
            }
            IconButton {
                iconOnly: true
                implicitHeight: root.compact ? 44 : 50
                implicitWidth: implicitHeight
                hint: text
                visible: !root.preview && !!(root.pr && root.pr.showNext)
                glyph: 'skip_next'
                text: root.width >= 970 && root.pr && root.pr.nextLabel ? T.t('Следующая серия · ') + root.pr.nextLabel : T.t('Следующая серия')
                onClicked: app.playShowNext(root.show.id)
            }
            UiButton {
                width: Math.min(implicitWidth, parent.width)
                implicitHeight: root.compact ? 44 : 50
                visible: root.detail && (app.features.resume || !root.pr || root.pr.resumeKind !== 'continue') && !!(root.show && root.show.restartLabel && root.show.restartLabel.length > 0)
                glyph: 'restart_alt'
                text: root.show ? String(root.show.restartLabel || '') : ''
                onClicked: app.playEpisode(root.pr.activePath, root.show.id, true)
            }
            UiButton {
                width: Math.min(implicitWidth, parent.width)
                implicitHeight: root.compact ? 44 : 50
                objectName: 'hero-details'
                visible: !root.detail
                primary: root.preview
                glyph: root.preview ? 'arrow_forward' : 'info'
                text: T.t('Подробнее')
                onClicked: app.openShow(root.show.id)
            }
        }
    }
}
