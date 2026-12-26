import QtQuick

MouseArea {
    id: area
    readonly property var host: Window.window
    cursorShape: host && host.cinema && !host.controlsShown ? Qt.BlankCursor : Qt.PointingHandCursor
    acceptedButtons: Qt.LeftButton
    pressAndHoldInterval: 350
    preventStealing: pressed
    onPressed: forceActiveFocus()
    onPressAndHold: {
        single.stop()
        app.fastForward(true)
    }
    onReleased: app.fastForward(false)
    onCanceled: app.fastForward(false)
    onClicked: single.restart()
    onDoubleClicked: {
        single.stop()
        if (host.mini) host.setMini(false)
        else host.setCinema(!host.cinema)
    }
    Timer {
        id: single
        interval: Qt.styleHints.mouseDoubleClickInterval
        onTriggered: if (area.visible) app.togglePause()
    }
    Keys.onPressed: function(event) {
        const key = { [Qt.Key_Left]: 'LEFT', [Qt.Key_Right]: 'RIGHT',
                      [Qt.Key_F6]: 'F6', [Qt.Key_F7]: 'F7', [Qt.Key_F8]: 'F8',
                      [Qt.Key_Return]: 'ENTER', [Qt.Key_Escape]: 'ESC' }[event.key] || event.text
        if (key) app.videoKey(key)
    }
}
