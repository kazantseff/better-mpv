import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import 'theme.js' as T

Popup {
    id: box
    parent: Overlay.overlay
    anchors.centerIn: parent
    property string showKey: ''
    property string editing: ''
    property string deleting: ''
    readonly property var names: Object.keys(app.collections).sort()
    width: 510; height: 470; padding: 24
    focus: true; modal: true
    onOpened: reset()
    function reset() { editing = ''; deleting = ''; name.clear() }
    function submit() {
        let value = name.text.trim()
        if (!value || !app.editCollection(editing ? 'rename' : 'create', editing, value)) return
        if (!editing && showKey) app.editCollection('toggle', value, showKey)
        reset()
    }
    background: Rectangle { color: T.panel; radius: T.radiusLg; border.color: T.ink }
    Overlay.modal: Rectangle { color: T.veil }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Text {
                Layout.fillWidth: true
                text: 'Коллекции'; font.family: T.family; font.pixelSize: 25; font.bold: true; color: T.ink
            }
            IconButton { glyph: 'close'; hint: 'Закрыть'; flatStyle: true; onClicked: box.close() }
        }
        Text {
            text: box.showKey ? 'Выберите коллекции' : 'Выберите коллекцию, чтобы открыть её в библиотеке'
            color: T.muted; font.family: T.family; font.pixelSize: 15
        }
        ListView {
            id: list
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 5
            model: box.names
            ScrollBar.vertical: ScrollBar {}
            Text {
                visible: !list.count; anchors.centerIn: parent
                text: 'Создайте первую коллекцию'; color: T.muted; font.family: T.family; font.pixelSize: 17
            }
            delegate: RowLayout {
                required property string modelData
                readonly property var members: app.collections[modelData] || []
                width: list.width - 8
                UiButton {
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    alignStart: true; checked: !!box.showKey && parent.members.includes(box.showKey)
                    text: modelData + '   ·   ' + parent.members.length
                    glyph: box.showKey ? (checked ? 'check_circle' : 'radio_button_unchecked') : 'folder'
                    onClicked: {
                        if (box.showKey) app.editCollection('toggle', modelData, box.showKey)
                        else { app.setFilter('collection', modelData); box.close() }
                    }
                }
                IconButton {
                    flatStyle: true; glyph: 'edit'; hint: 'Переименовать'
                    onClicked: { box.reset(); box.editing = modelData; name.text = modelData; name.forceActiveFocus() }
                }
                IconButton {
                    flatStyle: true; glyph: 'delete'; hint: 'Удалить коллекцию'
                    onClicked: { box.reset(); box.deleting = modelData }
                }
            }
        }
        Text {
            visible: !!box.deleting || !!box.editing
            Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
            color: T.ink; font.family: T.family; font.pixelSize: 14
            text: box.deleting ? 'Удалить коллекцию «' + box.deleting + '»? Файлы останутся.' : 'Новое название'
        }
        RowLayout {
            TextField {
                id: name
                visible: !box.deleting
                Layout.fillWidth: true; Layout.preferredHeight: 44; leftPadding: 14
                font.family: T.family; font.pixelSize: 15; color: T.ink
                placeholderText: 'Название коллекции'; placeholderTextColor: T.muted
                maximumLength: 60; selectByMouse: true
                background: Rectangle { radius: T.radius; color: T.bg; border.color: name.activeFocus ? T.accent : T.raised }
                onAccepted: box.submit()
            }
            UiButton {
                visible: !!box.editing || !!box.deleting
                text: 'Отмена'; onClicked: box.reset()
            }
            UiButton {
                text: box.deleting ? 'Удалить' : box.editing ? 'Сохранить' : 'Создать'
                enabled: !!box.deleting || !!name.text.trim()
                primary: true
                onClicked: {
                    if (box.deleting) { app.editCollection('delete', box.deleting, ''); box.reset() }
                    else box.submit()
                }
            }
        }
    }
}
