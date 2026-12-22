import QtQuick
import QtQuick.Layouts
import 'theme.js' as T

Rectangle {
    id: root
    property var ep: ({})
    property string showId: ''
    property string currentPath: ''
    property bool paused: false

    function pathKey(value) { return String(value || '').replace(/\\/g, '/').toLowerCase() }
    readonly property bool isCurrent: currentPath.length > 0 && pathKey(ep.path) === pathKey(currentPath)
    readonly property bool partial: !!ep.partial && !isCurrent
    readonly property bool finished: !!ep.finished && !isCurrent

    readonly property string stateText: isCurrent
        ? (paused ? 'На паузе' : 'Сейчас в плеере')
        : (finished ? 'Просмотрено' : (partial ? String(ep.stateLabel || '') : 'Не начато'))
    readonly property color stateInk: isCurrent || finished ? T.green : (partial ? T.accent : T.muted)

    implicitHeight: 66
    radius: T.radius
    color: isCurrent ? T.tint : T.panel
    border.color: isCurrent ? T.accentBorder : T.raised

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 20
        anchors.rightMargin: 12
        spacing: 14

        Text {
            textFormat: Text.PlainText
            Layout.preferredWidth: 68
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
            spacing: 2

            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: root.ep.filename || ''
                color: T.ink2
                font.family: T.family
                font.pixelSize: 14
                elide: Text.ElideMiddle
                maximumLineCount: 1
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                visible: root.partial || root.isCurrent
                text: root.isCurrent ? (root.paused ? 'Воспроизведение приостановлено' : 'Воспроизводится сейчас') : String(root.ep.progressText || '')
                color: T.muted
                font.family: T.family
                font.pixelSize: 12
                elide: Text.ElideRight
                maximumLineCount: 1
            }
        }

        MarkButton {
            visible: app.features.marks
            showKey: root.showId
            path: root.ep.path || ''
            title: root.ep.label || ''
            done: !!root.ep.finished
        }
        Tag {
            Layout.alignment: Qt.AlignVCenter
            text: root.stateText
            ink: root.stateInk
        }

        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: root.isCurrent || (root.partial && app.features.resume)
            glyph: 'restart_alt'
            text: 'Сначала'
            onClicked: app.playEpisode(root.ep.path, root.showId, true)
        }
        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: root.partial
            primary: true
            glyph: 'play_arrow'
            text: app.features.resume ? 'Продолжить' : 'Сначала'
            onClicked: app.playEpisode(root.ep.path, root.showId, false)
        }
        UiButton {
            Layout.alignment: Qt.AlignVCenter
            visible: !root.isCurrent && !root.partial
            glyph: 'play_arrow'
            text: 'Смотреть'
            onClicked: app.playEpisode(root.ep.path, root.showId, true)
        }
    }
}
