import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: root
    property bool annual: false
    spacing: 16
    RowLayout {
        spacing: 6
        UiButton {
            text: T.t('Обзор')
            flatStyle: true
            checked: !root.annual
            onClicked: root.annual = false
        }
        UiButton {
            objectName: 'year-review'
            text: T.t('Итоги года')
            flatStyle: true
            checked: root.annual
            onClicked: root.annual = true
        }
        Item { Layout.fillWidth: true }
        RowLayout {
            visible: root.annual && years.length > 0
            readonly property var years: app.recordedYears
            id: selector
            property int chosen: 0
            readonly property int index: Math.max(0, years.indexOf(chosen))
            IconButton {
                objectName: 'previous-year'
                glyph: 'chevron_left'
                hint: T.t('Предыдущий год')
                enabled: selector.index + 1 < selector.years.length
                onClicked: selector.chosen = selector.years[selector.index + 1]
            }
            Text {
                objectName: 'report-year'
                text: selector.years[selector.index] || ''
                font.family: T.mono
                font.pixelSize: 22
                color: T.ink
                Layout.leftMargin: 8
                Layout.rightMargin: 8
            }
            IconButton {
                glyph: 'chevron_right'
                hint: T.t('Следующий год')
                enabled: selector.index > 0
                onClicked: selector.chosen = selector.years[selector.index - 1]
            }
        }
    }
    Loader {
        Layout.fillWidth: true
        sourceComponent: root.annual ? recap : summary
    }
    Component { id: summary; StatsPage {} }
    Component {
        id: recap
        AnnualReport { year: selector.years[selector.index] || 0 }
    }
}
