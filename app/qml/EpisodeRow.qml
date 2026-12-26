import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: root
    property var ep: ({})
    property string showId: ''
    property string currentPath: ''
    readonly property bool missing: !!ep.missing
    property bool paused: false

    function pathKey(value) { return String(value || '').replace(/\\/g, '/').toLowerCase() }
    function ratingHint() {
        if (!root.ep || !root.ep.hasRating) return ''
        let votes = Number(root.ep.ratingVotes) || 0
        let suffix = votes > 0 ? ' · ' + votes + ' ' + T.plural(votes, T.t('голос'), T.t('голоса'), T.t('голосов')) : ''
        let source = String(root.ep.ratingSource || 'TMDB')
        let label = source === 'IMDb' ? T.t('Рейтинг IMDb (OMDb)') : T.t('Рейтинг ') + source
        return label + ' · ' + String(root.ep.ratingText || '') + suffix
    }
    readonly property bool isCurrent: !missing && currentPath.length > 0 && pathKey(ep.path) === pathKey(currentPath)
    readonly property bool partial: !!ep.partial && !isCurrent
    readonly property bool finished: !!ep.finished && !isCurrent

    readonly property string stateText: isCurrent
        ? (paused ? T.t('На паузе') : T.t('Сейчас в плеере'))
        : (finished ? T.t('Просмотрено') : (partial ? String(ep.stateLabel || '') : T.t('Не начато')))
    readonly property color stateInk: isCurrent || finished ? T.green : (partial ? T.accent : T.muted)

    implicitHeight: 66
    radius: T.radius
    color: isCurrent ? T.tint : T.panel
    border.color: isCurrent ? T.accentBorder : T.raised

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 16
        anchors.rightMargin: 12
        spacing: 14

        Rectangle {
            id: thumb
            Layout.preferredWidth: 96
            Layout.preferredHeight: 54
            Layout.alignment: Qt.AlignVCenter
            radius: T.radius
            color: T.panelAlt
            clip: true

            Image {
                id: still
                anchors.fill: parent
                source: root.ep && root.ep.stillUrl ? String(root.ep.stillUrl) : ''
                fillMode: Image.PreserveAspectCrop
                asynchronous: true
                cache: true
                smooth: true
                sourceSize.width: 192
                sourceSize.height: 108
                visible: status === Image.Ready
                opacity: status === Image.Ready ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: T.speedSlow } }
            }
            UiIcon {
                visible: still.status !== Image.Ready
                anchors.centerIn: parent
                glyph: root.missing ? 'movie' : 'play_circle'
                size: 24
                color: T.faint
            }
            Rectangle {
                visible: root.isCurrent
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                height: 3
                color: T.accent
            }
        }

        Text {
            textFormat: Text.PlainText
            Layout.preferredWidth: 64
            Layout.alignment: Qt.AlignVCenter
            text: root.ep.label || ''
            elide: Text.ElideRight
            maximumLineCount: 1
            color: T.ink
            font.family: T.family
            font.pixelSize: 17
            font.weight: Font.DemiBold
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignVCenter
            spacing: 2

            Text {
                id: titleText
                readonly property bool hasTitle: !!(root.ep && root.ep.episodeTitle)
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: root.ep.concealed ? T.t('Серия скрыта') : titleText.hasTitle ? String(root.ep.episodeTitle) : String(root.ep && root.ep.filename || '')
                color: titleText.hasTitle ? T.ink : T.ink2
                font.family: T.family
                font.pixelSize: titleText.hasTitle ? 15 : 14
                font.weight: titleText.hasTitle ? Font.DemiBold : Font.Normal
                elide: titleText.hasTitle ? Text.ElideRight : Text.ElideMiddle
                maximumLineCount: 1
                HoverHandler { id: titleHover }
                ToolTip.visible: titleHover.hovered && titleText.hasTitle
                ToolTip.delay: 600
                ToolTip.text: [root.ep.label, root.ep.episodeTitle, root.ep.filename].filter(Boolean).join(' · ')
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                visible: root.partial || root.isCurrent || !!root.ep.playCount
                text: [root.ep.playCount ? T.t('Полных просмотров') + ' · ' + root.ep.playCount : '',
                       root.isCurrent ? (root.paused ? T.t('Воспроизведение приостановлено') : T.t('Воспроизводится сейчас'))
                                      : root.partial ? root.ep.progressText : ''].filter(Boolean).join('   ')
                color: T.muted
                font.family: T.family
                font.pixelSize: 12
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        IconButton {
            visible: !!(root.ep.concealed || root.ep.revealed)
            objectName: 'reveal-episode'
            glyph: root.ep.concealed ? 'visibility' : 'visibility_off'
            hint: root.ep.concealed ? T.t('Показать до перезапуска') : T.t('Скрыть спойлеры')
            onClicked: app.revealEpisode(root.ep.path)
        }
        MarkButton {
            visible: app.features.marks
            showKey: root.showId
            path: root.ep.path || ''
            title: root.ep.episodeTitle ? [root.ep.label, root.ep.episodeTitle].filter(Boolean).join(' · ') : (root.ep.label || '')
            done: !!root.ep.finished
        }
        Tag {
            id: ratingTag
            visible: !!(root.ep && root.ep.hasRating)
            Layout.alignment: Qt.AlignVCenter
            glyph: 'star'
            text: root.ep ? String(root.ep.ratingText || '') : ''
            ink: T.gold
            Accessible.name: visible
                ? ((root.ep.ratingSource === 'IMDb' ? T.t('Рейтинг IMDb ') : T.t('Рейтинг TMDB ')) + text)
                : ''
            HoverHandler { id: ratingHover }
            ToolTip.visible: ratingHover.hovered && visible
            ToolTip.delay: 450
            ToolTip.text: root.ratingHint()
        }

        Tag {
            Layout.alignment: Qt.AlignVCenter
            text: root.stateText
            ink: root.stateInk
        }
        Tag {
            visible: root.missing
            Layout.alignment: Qt.AlignVCenter
            text: T.t('Нет на диске')
        }

        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: !root.missing && (root.isCurrent || (root.partial && app.features.resume))
            glyph: 'restart_alt'
            text: T.t('Сначала')
            onClicked: app.playEpisode(root.ep.path, root.showId, true)
        }
        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: !root.missing && root.partial
            primary: true
            glyph: 'play_arrow'
            text: app.features.resume ? T.t('Продолжить') : T.t('Сначала')
            onClicked: app.playEpisode(root.ep.path, root.showId, false)
        }
        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: !root.missing && !root.isCurrent && !root.partial
            glyph: 'play_arrow'
            text: T.t('Смотреть')
            onClicked: app.playEpisode(root.ep.path, root.showId, true)
        }
    }
}
