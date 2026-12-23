import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ListView {
    id: page
    readonly property var report: app.storage
    readonly property var inks: T.chart
    property bool byQuality: false
    property string expanded: ''
    readonly property var breakdown: byQuality ? report.qualities : report.groups
    model: report.rows
    reuseItems: true; clip: true; spacing: 7; bottomMargin: 24
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.vertical: ScrollBar {}
    component Copy: Text {
        font.family: T.family; color: T.ink; font.pixelSize: 15
        textFormat: Text.PlainText; elide: Text.ElideRight
    }
    Popup {
        id: removal
        objectName: 'delete-dialog'
        property var selection: ({})
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(640, parent.width - 48)
        padding: 24
        modal: true
        focus: true
        onOpened: cancel.forceActiveFocus()
        onClosed: {
            app.cancelDeletion()
            selection = ({})
        }
        background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
        contentItem: ColumnLayout {
            spacing: 16
            RowLayout {
                UiIcon { glyph: 'delete_forever'; color: T.danger; size: 28 }
                Copy { text: T.t('Удалить с устройства?'); font.bold: true; font.pixelSize: 22 }
            }
            Copy {
                Layout.fillWidth: true
                text: removal.selection.title || ''
                font.bold: true; font.pixelSize: 18; wrapMode: Text.Wrap; maximumLineCount: 3
            }
            Copy {
                text: T.t('Видеофайлов: ') + (removal.selection.files?.length || 0) + '   ·   ' + (removal.selection.amount || '')
                color: T.muted
            }
            ListView {
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(190, contentHeight)
                clip: true
                model: removal.selection.files || []
                spacing: 8
                ScrollBar.vertical: ScrollBar {}
                delegate: Copy {
                    required property string modelData
                    width: ListView.view.width - 16
                    text: modelData; font.family: T.mono; font.pixelSize: 13
                    wrapMode: Text.WrapAnywhere
                }
            }
            Copy {
                Layout.fillWidth: true
                text: removal.selection.kind === 'movie'
                    ? T.t('Фильм останется в библиотеке. Прогресс и история просмотра сохранятся.')
                    : T.t('Карточка останется в библиотеке. Прогресс и история просмотра сохранятся.')
                wrapMode: Text.Wrap
            }
            Copy {
                Layout.fillWidth: true
                text: T.t('Эти видео будут удалены навсегда, без корзины. Остальные файлы и папки останутся на диске.')
                wrapMode: Text.Wrap; color: T.danger
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                spacing: 12
                UiButton { id: cancel; text: T.t('Отмена'); objectName: 'cancel-delete'; onClicked: removal.close() }
                UiButton {
                    text: T.t('Удалить навсегда'); glyph: 'delete_forever'; ink: T.danger
                    objectName: 'confirm-delete'
                    enabled: !!removal.selection.token && !app.playerBusy && !app.rescanBusy
                    onClicked: {
                        const token = removal.selection.token
                        app.confirmDeletion(token)
                        removal.close()
                    }
                }
            }
        }
    }
    header: ColumnLayout {
        width: page.width - 12; spacing: 20
        RowLayout {
            ColumnLayout {
                Copy { text: page.report.total; font.family: T.display; font.pixelSize: 49; color: T.accent; font.weight: Font.Bold }
                Copy {
                    text: T.t('Видеофайлов: ') + page.report.files + (page.report.unavailable ? T.t('   ·   Размер неизвестен: ') + page.report.unavailable : '')
                    color: T.muted
                }
            }
            Item { Layout.fillWidth: true }
            UiButton { text: T.t('По разделам'); checked: !page.byQuality; onClicked: page.byQuality = false }
            UiButton { text: T.t('По разрешению'); checked: page.byQuality; onClicked: page.byQuality = true }
        }
        Rectangle {
            Layout.fillWidth: true; height: 34; radius: 8; color: T.panel
            Row {
                anchors.fill: parent
                Repeater {
                    model: page.breakdown
                    Rectangle {
                        required property int index
                        required property var modelData
                        width: parent.width * modelData.fraction
                        height: 34; radius: Math.min(7, width/2)
                        color: page.inks[index]; border.width: 1; border.color: T.bg
                    }
                }
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 18
            Repeater {
                model: page.breakdown
                Row {
                    required property int index
                    required property var modelData
                    spacing: 8
                    Rectangle { anchors.verticalCenter: parent.verticalCenter; width: 11; height: 11; radius: 6; color: page.inks[index] }
                    Copy { text: modelData.label; color: T.muted }
                    Copy { text: modelData.amount; font.weight: Font.DemiBold }
                }
            }
        }
        Copy {
            visible: page.byQuality; color: T.muted; font.pixelSize: 13
            text: T.t('Разрешение по меткам в названиях файлов и папок')
        }
        Copy {
            Layout.topMargin: 12; Layout.bottomMargin: 7
            text: page.count ? T.t('Больше всего места') : T.t('Добавьте папку с видео в библиотеку')
            font.pixelSize: 22; font.weight: Font.DemiBold
        }
    }
    delegate: Rectangle {
        id: item
        required property var modelData
        readonly property bool opened: page.expanded === modelData.key
        width: page.width - 12; height: contents.implicitHeight + 20
        radius: T.radius; color: T.panel; border.color: T.raised
        ColumnLayout {
            id: contents
            x: 14; y: 10; width: parent.width - 28; spacing: 10
            RowLayout {
                spacing: 16
                Poster {
                    Layout.preferredWidth: 42; Layout.preferredHeight: 63
                    path: item.modelData.poster; imageRadius: 6
                    UiIcon { visible: !parent.path; anchors.centerIn: parent; glyph: 'movie'; color: T.muted }
                }
                ColumnLayout {
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    Copy { Layout.fillWidth: true; text: item.modelData.title; font.pixelSize: 17; font.weight: Font.DemiBold }
                    Copy {
                        Layout.fillWidth: true; color: T.muted; font.pixelSize: 13
                        text: item.modelData.kind === 'movie' ? T.t('Фильм') : item.modelData.label + T.t('   ·   Файлов: ') + item.modelData.count
                    }
                }
                Rectangle {
                    Layout.preferredWidth: page.width * .19; height: 7; radius: 4; color: T.raised
                    Rectangle { width: parent.width * item.modelData.fraction; height: 7; radius: 4; color: T.accent }
                }
                Copy { Layout.preferredWidth: 98; horizontalAlignment: Text.AlignRight; text: item.modelData.amount; font.weight: Font.Bold }
                IconButton {
                    glyph: item.opened ? 'expand_less' : 'expand_more'; flatStyle: true
                    opacity: item.modelData.seasons.length ? 1 : 0
                    enabled: !!item.modelData.seasons.length; hint: T.t('Размер по сезонам')
                    onClicked: page.expanded = item.opened ? '' : item.modelData.key
                }
                IconButton {
                    objectName: 'delete-' + item.modelData.key
                    hint: T.t('Удалить с устройства · ') + item.modelData.title
                    glyph: 'delete_outline'; ink: T.danger; flatStyle: true
                    enabled: !app.rescanBusy && !app.playerBusy
                    onClicked: {
                        removal.selection = app.prepareDeletion(item.modelData.key)
                        if (removal.selection.token) removal.open()
                    }
                }
                IconButton { glyph: 'chevron_right'; hint: T.t('Открыть'); flatStyle: true; onClicked: app.openShow(item.modelData.key) }
            }
            Flow {
                Layout.fillWidth: true; Layout.leftMargin: 58; spacing: 18
                visible: item.opened
                Repeater {
                    model: item.opened ? item.modelData.seasons : []
                    Copy { required property string modelData; text: modelData; color: T.green }
                }
            }
        }
    }
}
