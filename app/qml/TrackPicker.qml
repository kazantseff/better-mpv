import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: picker
    readonly property var panel: app.playerPanel
    width: Math.min(600, parent.width - 36)
    height: 56 + 36 * Math.min(6, Math.max(audio.tracks.length, subs.tracks.length))
    color: T.panel
    border.color: T.line
    MouseArea { anchors.fill: parent }

    component Choices: ColumnLayout {
        id: choices
        required property string heading
        required property bool subtitles
        required property var tracks
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 1
        Layout.minimumWidth: 0
        spacing: 6
        Text {
            Layout.leftMargin: 10
            text: choices.heading
            font.family: T.family
            font.weight: Font.Bold
            font.pixelSize: 14
            color: T.ink
        }
        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: choices.tracks
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Text {
                visible: !choices.tracks.length
                x: 10; y: 8
                text: T.t('Аудиодорожки не найдены')
                font.family: T.family
                font.pixelSize: 13
                color: T.muted
            }
            delegate: Button {
                id: option
                required property var modelData
                readonly property bool off: modelData.id === 'no'
                readonly property bool selected: off ? !picker.panel.subsAnySelected || !picker.panel.subVisibility
                        : !!modelData.selected && (!choices.subtitles || !!picker.panel.subVisibility)
                objectName: (choices.subtitles ? 'sub-' : 'audio-') + modelData.id
                width: ListView.view.width - 8
                height: 36
                padding: 10
                hoverEnabled: true
                text: off ? T.t('Выкл') : [modelData.langLabel, modelData.name].filter(Boolean).join(' · ')
                Accessible.name: text
                Accessible.checked: selected
                background: Rectangle {
                    radius: T.radius
                    color: option.down ? T.raised : option.hovered ? T.hover : option.selected ? T.tint : T.transparent
                    border.color: option.visualFocus ? T.accent : T.transparent
                }
                contentItem: RowLayout {
                    Text {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        text: option.text
                        color: option.selected ? T.accent : T.ink
                        font.family: T.family
                        font.pixelSize: 13
                        font.weight: option.selected ? Font.Bold : Font.Medium
                    }
                    UiIcon { glyph: 'check'; size: 17; color: T.accent; visible: option.selected }
                }
                onClicked: {
                    if (choices.subtitles) app.selectSubtitle(String(modelData.id))
                    else app.selectAudio(Number(modelData.id))
                }
            }
        }
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8
        Choices {
            id: audio
            heading: T.t('Аудио')
            subtitles: false
            tracks: picker.panel.audioTracks || []
        }
        Rectangle { Layout.fillHeight: true; width: 1; color: T.line }
        Choices {
            id: subs
            heading: T.t('Субтитры')
            subtitles: true
            tracks: [{ id: 'no' }].concat(picker.panel.subTracks || [])
        }
    }
}
