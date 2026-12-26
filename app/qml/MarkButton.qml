import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

UiButton {
    id: button
    required property string title
    required property string showKey
    required property bool done
    property string path: ''
    property int season: -1
    property string seasonTitle: ''
    property bool seasonDone: false
    property bool bySeason: false
    text: path ? '' : title
    glyph: done ? 'check_circle' : 'radio_button_unchecked'
    flatStyle: !!path
    ink: done ? T.green : T.ink2
    Accessible.name: T.t('Изменить прогресс · ') + title
    ToolTip.visible: hovered
    ToolTip.text: Accessible.name
    onClicked: {
        bySeason = !!seasonTitle
        dialog.open()
    }
    Popup {
        id: dialog
        parent: Overlay.overlay; anchors.centerIn: parent; focus: true; modal: true
        width: 500; padding: 24
        background: Rectangle { color: T.panel; radius: T.radiusLg; border.color: T.raisedHover }
        contentItem: ColumnLayout {
            spacing: 18
            RowLayout {
                Text {
                    Layout.fillWidth: true; textFormat: Text.PlainText; elide: Text.ElideRight
                    text: button.title; color: T.ink; font.family: T.family; font.pixelSize: 22; font.bold: true
                }
                IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: dialog.close() }
            }
            RowLayout {
                visible: !!button.seasonTitle
                UiButton {
                    Layout.fillWidth: true
                    text: button.seasonTitle
                    checked: button.bySeason
                    onClicked: button.bySeason = true
                }
                UiButton {
                    Layout.fillWidth: true
                    text: T.t('Весь сериал')
                    checked: !button.bySeason
                    onClicked: button.bySeason = false
                }
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: T.t('Сохранённая позиция будет сброшена. История и время просмотра сохранятся.')
                color: T.muted; font.family: T.family; font.pixelSize: 15
            }
            RowLayout {
                Repeater {
                    model: [T.t('Не просмотрено'),T.t('Просмотрено')]
                    UiButton {
                        required property string modelData
                        required property int index
                        Layout.fillWidth: true; primary: !!index !== (button.bySeason ? button.seasonDone : button.done)
                        text: modelData
                        onClicked: {
                            dialog.close()
                            app.markProgress(button.showKey, button.path, button.bySeason ? button.season : -1, !!index)
                        }
                    }
                }
            }
        }
    }
}
