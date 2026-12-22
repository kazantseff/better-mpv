import QtQuick
import 'theme.js' as T

Rectangle {
    id: bar
    property real fraction: 0
    property color fillColor: T.accent

    implicitHeight: 5
    radius: 3
    color: T.track

    Rectangle {
        height: parent.height
        radius: 3
        width: Math.max(0, Math.min(1, bar.fraction)) * parent.width
        color: bar.fillColor
        Behavior on width { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
    }
}
