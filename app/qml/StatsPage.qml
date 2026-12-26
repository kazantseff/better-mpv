import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: page
    readonly property var dataSet: app.statistics
    spacing: 22
    component Copy: Text {
        font.family: T.family; color: T.ink; font.pixelSize: 15
        textFormat: Text.PlainText
    }
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 164
        color: T.accent
        FilmEdge { height: parent.height }
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 44
            anchors.rightMargin: 24
            spacing: 16
            Repeater {
                model: [
                    [T.t('За всё время'), page.dataSet.total],
                    [T.t('В этом году'), page.dataSet.year],
                    [T.t('В этом месяце'), page.dataSet.month],
                    [T.t('Дней с просмотром'), page.dataSet.days]
                ]
                RowLayout {
                    id: metric
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    Layout.preferredWidth: index === 0 ? 130 : 100
                    Layout.minimumWidth: 0
                    spacing: 16
                    Rectangle {
                        visible: metric.index > 0
                        color: T.accentInk; opacity: 0.35
                        Layout.preferredWidth: 1; Layout.preferredHeight: 95
                    }
                    Column {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 6
                        Copy {
                            width: parent.width
                            text: metric.modelData[0]
                            font.family: T.mono; font.capitalization: Font.AllUppercase
                            color: T.bg; font.pixelSize: 13
                            fontSizeMode: Text.HorizontalFit; minimumPixelSize: 11
                        }
                        Copy {
                            width: parent.width; height: 66
                            verticalAlignment: Text.AlignVCenter
                            text: metric.modelData[1]
                            font.family: T.display; font.bold: true
                            color: T.accentInk; font.pixelSize: metric.index ? 36 : 48
                            fontSizeMode: Text.HorizontalFit; minimumPixelSize: 15
                        }
                    }
                }
            }
        }
    }
    Rectangle {
        Layout.fillWidth: true; Layout.preferredHeight: 277; radius: T.radiusLg; color: T.panel; border.color: T.line
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 23; spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Copy { text: T.t('Календарь просмотра'); font.pixelSize: 21; font.weight: Font.DemiBold }
                Item { Layout.fillWidth: true }
                Copy { text: page.dataSet.start + '  —  ' + page.dataSet.end; color: T.muted }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 7
                Column {
                    spacing: chart.rowHeight
                    Repeater {
                        model: [T.t('Пн'), T.t('Ср'), T.t('Пт'), T.t('Вс')]
                        Copy {
                            required property string modelData
                            text: modelData; color: T.muted; font.pixelSize: 13; height: chart.rowHeight
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
                Grid {
                    id: chart
                    objectName: 'viewing-calendar'
                    readonly property int rowHeight: 22
                    Layout.fillWidth: true
                    rows: 7; columns: 26; flow: Grid.TopToBottom
                    Repeater {
                        model: page.dataSet.calendar
                        Item {
                            id: cell
                            required property var modelData
                            width: chart.width / 26; height: chart.rowHeight
                            Rectangle {
                                anchors.centerIn: parent
                                width: cell.modelData.level ? 13 + cell.modelData.level * 5 : 10
                                height: width; radius: width / 2
                                color: cell.modelData.hour ? T.green : cell.modelData.level ? T.accent : T.raisedHover
                                opacity: cell.modelData.future ? 0.18 : cell.modelData.today || hover.hovered ? 1 :
                                    cell.modelData.level ? 0.56 + cell.modelData.level * 0.44 : 0.68
                                border.width: cell.modelData.today || hover.hovered ? 2 : 0
                                border.color: T.ink
                            }
                            HoverHandler { id: hover }
                            ToolTip.visible: hover.hovered && !modelData.future
                            ToolTip.text: modelData.label + '   ·   ' + modelData.time
                        }
                    }
                }
            }
            RowLayout {
                Copy { text: T.t('Досмотрено фильмов и серий   ') + page.dataSet.completed; color: T.ink2 }
                Item { Layout.fillWidth: true }
                Repeater {
                    model: [T.t('Нет просмотров'),T.t('До часа'),T.t('Час и больше')]
                    Row {
                        required property string modelData
                        required property int index
                        spacing: 7
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: 10; height: 10; radius: 5; color: [T.raisedHover,T.accent,T.green][index]
                        }
                        Copy { text: modelData; color: T.muted; font.pixelSize: 13 }
                    }
                }
            }
        }
    }
    Copy {
        text: page.dataSet.days ? T.t('Больше всего времени') : T.t('Запустите видео из библиотеки, чтобы увидеть статистику.')
        font.pixelSize: page.dataSet.days ? 21 : 16; font.weight: Font.DemiBold
    }
    Repeater {
        model: page.dataSet.top
        RowLayout {
            required property var modelData
            Layout.fillWidth: true; spacing: 18
            Copy {
                Layout.preferredWidth: page.width * 0.34; elide: Text.ElideRight
                text: modelData.title; font.pixelSize: 16
            }
            Rectangle {
                Layout.fillWidth: true; height: 8; color: T.track; radius: 4
                Rectangle {
                    width: parent.width * modelData.fraction; height: 8; radius: 4
                    color: T.accent
                }
            }
            Copy { Layout.preferredWidth: 115; horizontalAlignment: Text.AlignRight; text: modelData.duration }
        }
    }
}
