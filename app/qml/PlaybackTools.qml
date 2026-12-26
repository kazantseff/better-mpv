import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: sheet
    required property string mode
    signal dismiss()
    readonly property bool speedMode: true
    readonly property var current: app.playerPanel.current || ({})
    readonly property real rate: app.playerPanel.speed || 1
    width: Math.min(parent.width - 48, speedMode ? 440 : 530)
    height: 262
    color: T.panel
    border.color: T.line
    radius: T.radiusLg
    MouseArea { anchors.fill: parent }
    function apply(value) {
        if (value >= 0.5 && value <= 3) {
            app.setSpeed(value)
            dismiss()
        }
    }
    function populate() {
        if (!mode) return
        if (mode === 'speed') {
            custom.text = String(Number(rate.toFixed(3)))
            return
        }
    }
    onModeChanged: populate()
    onVisibleChanged: if (!visible) custom.focus = false
    Connections {
        target: app
        function onPlayerPanelChanged() {
            if (sheet.mode && !app.playerPanel.hasCurrent) sheet.dismiss()
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10
        RowLayout {
            Text {
                Layout.fillWidth: true
                text: T.t('Скорость воспроизведения')
                font.family: T.family
                font.pixelSize: 18
                font.bold: true
                color: T.ink
            }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: sheet.dismiss() }
        }
        GridLayout {
            visible: sheet.speedMode
            columns: 4
            Layout.fillWidth: true
            Repeater {
                model: [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 3]
                UiButton {
                    required property real modelData
                    Layout.fillWidth: true
                    implicitHeight: 36
                    text: modelData + '×'
                    checked: sheet.rate === modelData
                    onClicked: sheet.apply(modelData)
                }
            }
        }
        RowLayout {
            visible: sheet.speedMode
            TextField {
                id: custom
                objectName: 'custom-speed'
                Layout.fillWidth: true
                Layout.preferredHeight: 42
                readonly property real value: Number(text.replace(',', '.'))
                validator: RegularExpressionValidator { regularExpression: /[0-3]?([.,][0-9]{0,3})?/ }
                selectByMouse: true
                onActiveFocusChanged: if (activeFocus) selectAll()
                onAccepted: sheet.apply(value)
                placeholderText: '0.5 – 3×'
                Accessible.name: T.t('Введите скорость от 0,5 до 3')
                font.family: T.family
                font.pixelSize: 16
                color: T.ink
                background: Rectangle {
                    radius: T.radius
                    color: T.bg
                    border.color: custom.activeFocus ? T.accent : T.line
                }
            }
            UiButton {
                objectName: 'apply-speed'
                text: T.t('Применить скорость')
                primary: true
                enabled: custom.value >= 0.5 && custom.value <= 3
                onClicked: sheet.apply(custom.value)
            }
        }
        Text {
            visible: sheet.speedMode
            Layout.fillWidth: true
            text: T.t('Держите пробел или кнопку мыши для ускорения')
            color: T.muted
            font.family: T.family
            font.pixelSize: 13
        }
    }
}
