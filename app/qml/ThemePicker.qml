import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import 'theme.js' as Style

ColumnLayout {
    id: picker
    spacing: 16
    Text {
        Layout.topMargin: 14
        text: T.t('Тема оформления')
        font.family: T.family
        font.pixelSize: 22
        font.bold: true
        color: T.ink
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 18
        Repeater {
            model: [
                { id: 'light', name: T.t('Светлая'), icon: 'light_mode', colors: Style.light },
                { id: 'dark', name: T.t('Тёмная'), icon: 'dark_mode', colors: Style.dark }
            ]
            delegate: Button {
                id: card
                required property var modelData
                readonly property var swatch: modelData.colors
                readonly property bool active: app.themeId === modelData.id
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                Layout.preferredHeight: Math.min(350, picker.width * 0.31)
                objectName: 'theme-' + modelData.id
                Accessible.name: modelData.name
                Accessible.role: Accessible.RadioButton
                Accessible.checked: active
                focusPolicy: Qt.StrongFocus
                hoverEnabled: true
                padding: 6
                onClicked: app.setTheme(modelData.id)
                background: Rectangle {
                    color: T.transparent
                    radius: T.radius
                    border.width: card.active ? 3 : 1
                    border.color: card.visualFocus ? T.ink : card.active || card.hovered ? T.accent : T.line
                }
                contentItem: Rectangle {
                    color: card.swatch.bg
                    Image {
                        anchors.right: parent.right
                        width: parent.width * 0.48
                        height: parent.height
                        clip: true
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        sourceSize.width: 640
                        source: picker.visible ? Qt.resolvedUrl(card.swatch.art) : ''
                    }
                    Column {
                        x: Math.round(parent.width * 0.05)
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 12
                        UiIcon { glyph: card.modelData.icon; size: 30; color: card.swatch.accent }
                        Text {
                            text: card.modelData.name
                            color: card.swatch.ink
                            font.family: T.display
                            font.pixelSize: Math.min(44, card.width * 0.082)
                            font.capitalization: Font.AllUppercase
                            font.bold: true
                        }
                        Row {
                            spacing: 5
                            Repeater {
                                model: [card.swatch.accent, card.swatch.ink, card.swatch.muted, card.swatch.line]
                                Rectangle {
                                    required property string modelData
                                    width: 25; height: 12
                                    color: modelData
                                }
                            }
                        }
                        Row {
                            spacing: 6
                            topPadding: 16
                            UiIcon {
                                glyph: card.active ? 'check_circle' : 'radio_button_unchecked'
                                color: card.active ? card.swatch.accent : card.swatch.muted
                                size: 20
                            }
                            Text {
                                text: card.active ? T.t('Выбрана') : T.t('Выбрать')
                                color: card.swatch.accent
                                font.family: T.family
                                font.pixelSize: 15
                                font.bold: true
                            }
                        }
                    }
                }
            }
        }
    }
    Item { Layout.fillHeight: true }
}
