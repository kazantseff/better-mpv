import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: report
    required property int year
    property var dataSet: ({})
    readonly property var locale: Qt.locale(app.languageId === 'en' ? 'en_US' : 'ru_RU')
    spacing: 22
    function refresh() { dataSet = year ? app.annualReport(year) : {} }
    Component.onCompleted: refresh()
    onYearChanged: refresh()
    Connections {
        target: app
        function onActivityChanged() { report.refresh() }
        function onContinueShowsChanged() { report.refresh() }
        function onLanguageChanged() { report.refresh() }
    }

    component Copy: Text {
        font.family: T.family
        color: T.ink
        font.pixelSize: 15
        textFormat: Text.PlainText
        elide: Text.ElideRight
    }
    component Heading: Copy {
        font.pixelSize: 22
        font.bold: true
    }
    component Caption: Copy {
        font.family: T.mono
        font.pixelSize: 14
        font.capitalization: Font.AllUppercase
        color: T.muted
    }
    EmptyState {
        visible: !report.dataSet.top
        Layout.fillWidth: true
        iconName: 'movie'
        title: T.t('Итоги года')
        text: T.t('Запустите видео из библиотеки, чтобы увидеть статистику.')
    }
    Loader {
        Layout.fillWidth: true
        active: !!report.dataSet.top
        visible: active
        sourceComponent: body
    }
    Component {
        id: body
        ColumnLayout {
            spacing: 24
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 244
                color: T.accent
                Image {
                    id: cover
                    anchors.right: parent.right
                    width: parent.width * 0.37
                    height: parent.height
                    fillMode: Image.PreserveAspectCrop
                    clip: true
                    source: T.artwork
                    Rectangle { anchors.fill: parent; color: T.film; opacity: 0.44 }
                    Text {
                        anchors.centerIn: parent
                        font.family: T.display
                        font.pixelSize: Math.min(128, parent.width * 0.34)
                        font.bold: true
                        color: T.colors.posterText
                        text: report.year
                    }
                }
                FilmEdge { anchors.right: cover.left; height: parent.height }
                ColumnLayout {
                    anchors.left: parent.left
                    anchors.leftMargin: 28
                    anchors.right: cover.left
                    anchors.rightMargin: 44
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4
                    Caption { text: T.t('Время просмотра'); color: T.accentInk }
                    Copy {
                        objectName: 'annual-total'
                        Layout.fillWidth: true
                        text: report.dataSet.total
                        font.family: T.display
                        font.bold: true
                        font.pixelSize: 66
                        fontSizeMode: Text.HorizontalFit
                        color: T.accentInk
                    }
                    RowLayout {
                        Layout.topMargin: 10
                        spacing: 12
                        Repeater {
                            model: [[T.t('Дней с просмотром'), report.dataSet.days],
                                    [T.t('Дней подряд'), report.dataSet.streak],
                                    [T.t('Фильмов и серий досмотрено'), report.dataSet.completed]]
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.alignment: Qt.AlignTop
                                spacing: 0
                                Heading { text: modelData[1]; color: T.accentInk }
                                Copy {
                                    Layout.fillWidth: true
                                    text: modelData[0]
                                    color: T.accentInk
                                    font.pixelSize: 13
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 32
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Heading { text: T.t('По месяцам') }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: report.dataSet.months
                            Item {
                                id: bar
                                required property int index
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                Layout.preferredHeight: 138
                                readonly property bool peak: index + 1 === report.dataSet.bestMonth
                                Rectangle {
                                    width: parent.width
                                    anchors.bottom: month.top
                                    anchors.bottomMargin: 8
                                    height: Math.max(2, 100 * bar.modelData.fraction)
                                    color: !bar.modelData.fraction ? T.track : bar.peak ? T.green : T.accent
                                    opacity: hover.hovered || bar.peak ? 1 : 0.76
                                    radius: 2
                                }
                                Copy {
                                    id: month
                                    objectName: 'month-' + bar.index
                                    fontSizeMode: Text.HorizontalFit
                                    minimumPixelSize: 11
                                    anchors.bottom: parent.bottom
                                    width: parent.width
                                    horizontalAlignment: Text.AlignHCenter
                                    text: report.locale.standaloneMonthName(bar.index, Locale.ShortFormat).replace('.', '').slice(0, 3)
                                    color: bar.peak ? T.green : T.muted
                                    font.pixelSize: 13
                                }
                                HoverHandler { id: hover }
                                ToolTip.visible: hover.hovered
                                ToolTip.text: modelData.time
                            }
                        }
                    }
                }
                Rectangle { Layout.fillHeight: true; width: 1; color: T.line }
                ColumnLayout {
                    Layout.preferredWidth: report.width * 0.31
                    Layout.maximumWidth: report.width * 0.31
                    spacing: 7
                    Caption { text: T.t('Самый активный месяц') }
                    Heading {
                        color: T.green
                        text: report.locale.standaloneMonthName(report.dataSet.bestMonth - 1) + '  ·  ' + report.dataSet.bestTime
                        Layout.fillWidth: true
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 15
                    }
                    Caption { text: T.t('Самый активный день'); Layout.topMargin: 12 }
                    Heading {
                        Layout.fillWidth: true
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 15
                        text: report.dataSet.peak + '  ·  ' + report.dataSet.peakTime
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: T.line }
            RowLayout {
                Heading { text: T.t('Больше всего времени') }
                Item { Layout.fillWidth: true }
                Copy { text: T.t('Всего названий') + '  ·  ' + report.dataSet.count; color: T.muted }
            }
            Row {
                Layout.fillWidth: true
                spacing: 16
                Repeater {
                    model: report.dataSet.top
                    Column {
                        required property int index
                        required property var modelData
                        width: (parent.width - 64) / 5
                        spacing: 7
                        Poster {
                            width: parent.width
                            height: width * 1.48
                            hue: index
                            path: modelData.poster
                            title: modelData.title
                            imageRadius: T.radius
                        }
                        Caption { text: '#' + (index + 1) + '   ' + modelData.duration; color: T.accent }
                        Copy { width: parent.width; text: modelData.title; font.bold: true; maximumLineCount: 2; wrapMode: Text.Wrap }
                    }
                }
            }
            RowLayout {
                visible: report.dataSet.genres.length > 0
                spacing: 18
                Caption { text: T.t('Главные жанры') }
                Heading {
                    Layout.fillWidth: true
                    text: report.dataSet.genres.join('   ·   ')
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
