import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import 'theme.js' as T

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
    header: ColumnLayout {
        width: page.width - 12; spacing: 20
        RowLayout {
            ColumnLayout {
                Copy { text: page.report.total; font.family: T.display; font.pixelSize: 49; color: T.accent; font.weight: Font.Bold }
                Copy {
                    text: 'Видеофайлов: ' + page.report.files + (page.report.unavailable ? '   ·   Размер неизвестен: ' + page.report.unavailable : '')
                    color: T.muted
                }
            }
            Item { Layout.fillWidth: true }
            UiButton { text: 'По разделам'; checked: !page.byQuality; onClicked: page.byQuality = false }
            UiButton { text: 'По разрешению'; checked: page.byQuality; onClicked: page.byQuality = true }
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
            text: 'Разрешение по меткам в названиях файлов и папок'
        }
        Copy {
            Layout.topMargin: 12; Layout.bottomMargin: 7
            text: page.count ? 'Больше всего места' : 'Добавьте папку с видео в библиотеку'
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
                        text: item.modelData.kind === 'movie' ? 'Фильм' : item.modelData.label + '   ·   Файлов: ' + item.modelData.count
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
                    enabled: !!item.modelData.seasons.length; hint: 'Размер по сезонам'
                    onClicked: page.expanded = item.opened ? '' : item.modelData.key
                }
                IconButton { glyph: 'chevron_right'; hint: 'Открыть'; flatStyle: true; onClicked: app.openShow(item.modelData.key) }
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
