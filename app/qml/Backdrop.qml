import QtQuick

// Keep the copy and navigation legible even on a bright still.
// Plain gradients also work with Qt Quick's software renderer.
Item {
    id: scene
    property url artwork
    property url poster
    property bool header: false
    readonly property bool posterOnly: !artwork.toString() || still.status === Image.Error
    clip: true

    Image {
        id: still
        anchors.fill: parent
        source: scene.visible ? scene.artwork : ''
        sourceSize.width: 1920
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        opacity: status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: T.speedSlow } }
    }
    Image {
        id: portrait
        anchors.right: parent.right
        anchors.rightMargin: parent.width * 0.06
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width * 0.36
        height: parent.height * 0.86
        source: scene.visible && scene.posterOnly ? scene.poster : ''
        sourceSize.width: 640
        fillMode: Image.PreserveAspectFit
        asynchronous: true
    }
    Image {
        anchors.fill: parent
        source: scene.visible && scene.posterOnly && (!scene.poster.toString() || portrait.status === Image.Error)
                ? Qt.resolvedUrl('media/skyline.png') : ''
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: T.bg }
            GradientStop { position: 0.23; color: Qt.alpha(T.bg, 0.91) }
            GradientStop { position: 0.46; color: Qt.alpha(T.bg, 0.78) }
            GradientStop { position: 0.70; color: Qt.alpha(T.bg, 0) }
        }
    }
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.alpha(T.bg, scene.header ? 0.94 : 0.2) }
            GradientStop { position: 0.15; color: Qt.alpha(T.bg, scene.header ? 0.58 : 0) }
            GradientStop { position: 0.34; color: Qt.alpha(T.bg, 0) }
            GradientStop { position: 0.61; color: Qt.alpha(T.bg, 0) }
            GradientStop { position: 0.85; color: Qt.alpha(T.bg, 0.52) }
            GradientStop { position: 1; color: T.bg }
        }
    }
}
