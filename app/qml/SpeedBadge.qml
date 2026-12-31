import QtQuick

Item {
    readonly property int rounding: height / 2
    visible: !!parent && app.boostRate > 0
    anchors.horizontalCenter: parent ? parent.horizontalCenter : undefined
    y: 16
    width: 68
    height: 28
    z: 1
    // Cover the rounded native cutout even at fractional display scales.
    Rectangle {
        anchors.fill: parent
        anchors.margins: -2
        radius: parent.rounding + 2
        color: T.panel
    }
    Row {
        anchors.centerIn: parent
        spacing: 4
        UiIcon { glyph: 'fast_forward'; size: 19; color: T.accent }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: app.boostRate + '×'
            font.family: T.family
            font.pixelSize: 14
            font.bold: true
            color: T.ink
        }
    }
}
