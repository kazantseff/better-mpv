import QtQuick

// Keep the copy and navigation legible even on a bright still.
// Plain gradients also work with Qt Quick's software renderer.
Item {
    id: scene
    property url artwork
    property url poster
    property bool header: false
    property bool frameArt: false
    readonly property bool posterOnly: !artwork.toString() || still.status === Image.Error
    clip: true

    Image {
        id: still
        objectName: 'backdrop-image'
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: scene.frameArt ? parent.width * 2 / 3 : parent.width
        height: parent.height
        source: scene.visible ? scene.artwork : ''
        // Keep native pixels until final display. Bound large decodes in steps during resize.
        readonly property int nativeWidth: app.artworkWidth(source)
        readonly property int budget: Math.max(2048, Math.ceil(width * Screen.devicePixelRatio / 512) * 512)
        sourceSize.width: Math.min(nativeWidth || 3840, budget, 3840)
        fillMode: scene.frameArt ? Image.PreserveAspectFit : Image.PreserveAspectCrop
        horizontalAlignment: scene.frameArt ? Image.AlignRight : Image.AlignHCenter
        asynchronous: true
        opacity: status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: T.speedSlow } }
    }
    Image {
        id: portrait
        objectName: 'backdrop-poster'
        anchors.right: parent.right
        anchors.rightMargin: parent.width * 0.06
        anchors.verticalCenter: parent.verticalCenter
        width: parent.width * 0.36
        height: parent.height * 0.86
        source: scene.visible && scene.posterOnly ? scene.poster : ''
        readonly property int nativeWidth: app.artworkWidth(source)
        readonly property int budget: Math.max(1024, Math.ceil(width * Screen.devicePixelRatio / 256) * 256)
        sourceSize.width: Math.min(nativeWidth || 1600, budget, 1600)
        fillMode: Image.PreserveAspectFit
        asynchronous: true
    }
    Image {
        objectName: 'backdrop-mark'
        visible: scene.posterOnly && (!scene.poster.toString() || portrait.status === Image.Error)
        anchors.centerIn: parent
        anchors.horizontalCenterOffset: parent.width * 0.225
        width: Math.min(parent.width * 0.70, parent.height * 1.48)
        height: width * 0.8
        source: visible ? Qt.resolvedUrl('media/projector.svg') : ''
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio / 128) * 128
        asynchronous: true
    }
    // Fade only the edges of the actual picture, even on very wide windows.
    Item {
        visible: scene.frameArt && !scene.posterOnly
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: still.paintedWidth
        height: still.paintedHeight
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: T.bg }
                GradientStop { position: 0.12; color: Qt.alpha(T.bg, 0.94) }
                GradientStop { position: 0.22; color: Qt.alpha(T.bg, 0.73) }
                GradientStop { position: 0.36; color: Qt.alpha(T.bg, 0) }
            }
        }
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0; color: T.bg }
                GradientStop { position: 0.09; color: Qt.alpha(T.bg, 0) }
                GradientStop { position: 0.84; color: Qt.alpha(T.bg, 0) }
                GradientStop { position: 1; color: T.bg }
            }
        }
    }
    Rectangle {
        visible: !scene.frameArt || scene.posterOnly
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
        visible: !scene.frameArt || scene.posterOnly
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: Qt.alpha(T.bg, scene.header ? 0.94 : 1) }
            GradientStop { position: 0.15; color: Qt.alpha(T.bg, scene.header ? 0.58 : 0) }
            GradientStop { position: 0.34; color: Qt.alpha(T.bg, 0) }
            GradientStop { position: 0.61; color: Qt.alpha(T.bg, 0) }
            GradientStop { position: 0.85; color: Qt.alpha(T.bg, 0.52) }
            GradientStop { position: 1; color: T.bg }
        }
    }
}
