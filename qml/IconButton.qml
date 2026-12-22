import QtQuick
import QtQuick.Controls.Basic

UiButton {
    id: root
    property string hint: ''

    Accessible.name: hint.length > 0 ? hint : text
    implicitWidth: 42
    implicitHeight: 42

    ToolTip.visible: hovered && hint.length > 0
    ToolTip.text: hint
    ToolTip.delay: 450
}
