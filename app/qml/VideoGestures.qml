import QtQuick

MouseArea {
    id: area
    readonly property var host: Window.window
    cursorShape: host && host.cinema && !host.controlsShown ? Qt.BlankCursor : Qt.PointingHandCursor
    acceptedButtons: Qt.LeftButton
    onPressed: forceActiveFocus()
    onClicked: single.restart()
    onDoubleClicked: {
        single.stop()
        host.setCinema(!host.cinema)
    }
    Timer {
        id: single
        interval: Qt.styleHints.mouseDoubleClickInterval
        onTriggered: if (area.visible) app.togglePause()
    }
    Keys.onPressed: function(event) {
        const key = { [Qt.Key_Left]: 'LEFT', [Qt.Key_Right]: 'RIGHT',
                      [Qt.Key_Up]: 'UP', [Qt.Key_Down]: 'DOWN',
                      [Qt.Key_F6]: 'F6', [Qt.Key_F7]: 'F7', [Qt.Key_F8]: 'F8',
                      [Qt.Key_Return]: 'ENTER', [Qt.Key_Escape]: 'ESC' }[event.key] || event.text
        if (key) app.videoKey(key)
    }
}
