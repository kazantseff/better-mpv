import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: dialog
    property var titles: []
    function ask(selection) {
        if (!selection.length) return
        titles = selection
        erase.checked = false
        open()
    }

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(570, parent.width - 48)
    padding: 24
    modal: true
    focus: true
    onOpened: cancel.forceActiveFocus()
    background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
    component Copy: Text {
        Layout.fillWidth: true
        font.family: T.family
        font.pixelSize: 15
        color: T.ink
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    contentItem: ColumnLayout {
        spacing: 16
        Copy {
            text: T.t('Убрать из библиотеки?')
            font.bold: true
            font.pixelSize: 22
        }
        Copy {
            visible: dialog.titles.length > 1
            text: T.t('Отсутствующих записей: ') + dialog.titles.length
            color: T.muted
        }
        ListView {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(200, contentHeight)
            clip: true
            spacing: 8
            model: dialog.titles
            ScrollBar.vertical: ScrollBar {}
            delegate: Copy {
                required property var modelData
                width: ListView.view.width - 16
                text: modelData.title
                font.bold: true
            }
        }
        Copy { text: T.t('Видеофайлы останутся без изменений.'); color: T.muted }
        CheckBox {
            id: erase
            objectName: 'erase-watch-data'
            text: T.t('Также удалить историю просмотра и прогресс')
            font.family: T.family
            font.pixelSize: 15
        }
        Copy {
            visible: erase.checked
            text: T.t('История и прогресс будут удалены безвозвратно.')
            color: T.danger
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 12
            UiButton {
                id: cancel
                objectName: 'cancel-removal'
                text: T.t('Отмена')
                onClicked: dialog.close()
            }
            UiButton {
                objectName: 'confirm-removal'
                text: T.t('Убрать из библиотеки')
                ink: T.danger
                enabled: !app.scanActive
                onClicked: {
                    const ids = dialog.titles.map(movie => movie.id)
                    const clearHistory = erase.checked
                    dialog.close()
                    app.removeMissingTitles(ids, clearHistory)
                }
            }
        }
    }
}
