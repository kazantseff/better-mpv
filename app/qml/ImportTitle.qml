import QtCore
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs as Dialogs
import QtQuick.Layouts

IconButton {
    id: root
    objectName: 'title-import'
    signal foldersRequested()
    flatStyle: true
    enabled: !app.titleImport.busy
    spinning: app.titleImport.busy
    glyph: spinning ? 'autorenew' : 'drive_file_move'
    hint: spinning ? T.t('Перемещаю папку…') : T.t('Переместить папку в библиотеку')
    onClicked: {
        const category = ['movie', 'series', 'anime'].includes(app.page) ? app.page : ''
        const rows = app.configuredFolders().filter(row => !category || row.kind === category)
        if (!rows.length) {
            root.foldersRequested()
        } else if (category && rows.length === 1) {
            choose(rows[0])
        } else {
            destinations.model = rows
            chooser.open()
        }
    }

    function choose(row) {
        chooser.close()
        picker.destination = row.path
        picker.kind = row.kind
        picker.open()
    }

    Dialogs.FolderDialog {
        id: picker
        objectName: 'import-picker'
        property string destination
        property string kind
        currentFolder: StandardPaths.writableLocation(StandardPaths.DownloadLocation)
        title: T.t('Переместить выбранную папку в %1').arg(destination)
        acceptLabel: T.t('Переместить')
        onAccepted: app.titleImport.start(selectedFolder, destination, kind)
    }

    Popup {
        id: chooser
        anchors.centerIn: Overlay.overlay
        width: Math.min(640, Overlay.overlay.width - 64)
        padding: 22
        modal: true
        focus: true
        Overlay.modal: Rectangle { color: T.veil }
        background: Rectangle { color: T.panel; radius: T.radiusLg; border.color: T.line }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Text {
                    Layout.fillWidth: true
                    text: T.t('Куда переместить папку?')
                    color: T.ink
                    font.family: T.family
                    font.pixelSize: 22
                    font.weight: Font.Bold
                }
                IconButton {
                    glyph: 'close'
                    flatStyle: true
                    hint: T.t('Отмена')
                    onClicked: chooser.close()
                }
            }
            ListView {
                id: destinations
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(5, count) * 70
                clip: true
                spacing: 6
                ScrollBar.vertical: ScrollBar {}
                delegate: Button {
                    id: option
                    required property var modelData
                    width: destinations.width - 10
                    height: 64
                    horizontalPadding: 16
                    hoverEnabled: true
                    onClicked: root.choose(modelData)
                    background: Rectangle {
                        color: option.hovered ? T.hover : T.panelAlt
                        radius: T.radius
                        border.color: option.visualFocus ? T.accent : T.transparent
                    }
                    contentItem: ColumnLayout {
                        spacing: 2
                        Text {
                            text: option.modelData.kind === 'movie' ? T.t('Фильмы')
                                : option.modelData.kind === 'anime' ? T.t('Аниме') : T.t('Сериалы')
                            color: T.ink
                            font.family: T.family
                            font.pixelSize: 15
                            font.weight: Font.Bold
                        }
                        Text {
                            Layout.fillWidth: true
                            text: option.modelData.path
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: T.ink2
                            font.family: T.family
                            font.pixelSize: 14
                        }
                    }
                }
            }
        }
    }
}
