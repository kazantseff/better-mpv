import QtQuick
import 'theme.js' as T

Text {
    id: root
    property string glyph: ''
    property int size: 22

    readonly property var host: Window.window
    readonly property string iconFamily: host ? host.iconFamily || '' : ''
    font.family: iconFamily
    font.pixelSize: Math.max(8, Math.round(root.size))
    font.preferShaping: true
    text: iconFamily ? glyph : ''
    color: T.ink
    horizontalAlignment: Text.AlignHCenter
    verticalAlignment: Text.AlignVCenter
    renderType: Text.QtRendering
    activeFocusOnTab: false
}
