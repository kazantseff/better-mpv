import QtQuick
import 'theme.js' as T

// Perforated edge shared by cover art and missing posters.
Rectangle {
    id: strip
    color: T.ink
    width: 18
    clip: true
    Column {
        anchors.centerIn: parent
        spacing: 9
        Repeater {
            model: Math.ceil(strip.height / 15)
            Rectangle { width: 9; height: 6; radius: 1; color: T.bg }
        }
    }
}
