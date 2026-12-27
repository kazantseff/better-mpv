import QtQuick

Rectangle {
    id: box
    property string path: ''
    property string title: ''
    property bool showTitle: true
    property int hue: 0
    readonly property bool typographic: showTitle && title.length > 0 && width > 96 && photo.status !== Image.Ready
    readonly property color printInk: T.colors.posterInks[hue % T.colors.posterInks.length]
    property real imageRadius: 0
    property color frameColor: T.transparent

    radius: imageRadius
    clip: true
    color: typographic ? printInk : T.panelAlt

    // A small print pattern keeps unmatched titles legible without loading extra images.
    Item {
        anchors.fill: parent
        visible: box.typographic
        opacity: 0.22
        rotation: (box.hue % 2 ? 1 : -1) * (12 + box.hue % 22)
        Repeater {
            model: box.typographic ? 5 : 0
            Rectangle {
                required property int index
                width: parent.width * 1.6
                x: -parent.width * 0.3
                height: parent.height * (0.012 + index * 0.012)
                y: parent.height * (0.74 + index * 0.09)
                color: T.colors.posterText
            }
        }
        Rectangle {
            width: parent.width * 0.88; height: width
            radius: width / 2
            x: parent.width * ((box.hue % 11) / 10 - 0.42)
            y: -height * 0.55
            border.width: Math.max(2, width * 0.09)
            border.color: T.colors.posterText
            color: T.transparent
        }
    }

    Text {
        visible: box.showTitle && photo.status !== Image.Ready && box.title.length > 0
        width: Math.max(0, parent.width - 28)
        anchors.centerIn: parent
        color: box.typographic ? T.colors.posterText : T.ink
        font.capitalization: Font.AllUppercase
        font.bold: true
        font.family: T.display
        font.pixelSize: Math.min(34, Math.max(15, width / 6.4))
        textFormat: Text.PlainText
        text: box.title
        maximumLineCount: box.width > box.height ? 2 : 3
        wrapMode: Text.Wrap
        elide: Text.ElideRight
        horizontalAlignment: Text.AlignHCenter
    }
    Image {
        id: photo
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        smooth: true
        horizontalAlignment: box.width > box.height ? Image.AlignRight : Image.AlignHCenter
        source: (box.path && box.path.length > 0) ? box.path : ''
        // Decode at the display density. Size buckets reduce
        // repeated loads during window resizing.
        readonly property real scaleFactor: Math.min(2, Screen.devicePixelRatio)
        sourceSize.width: Math.max(128, Math.ceil(box.width * scaleFactor / 64) * 64)
        sourceSize.height: Math.max(96, Math.ceil(box.height * scaleFactor / 64) * 64)
        visible: status === Image.Ready
    }
    // A clipped outside border rounds both images and fallback art without a shader.
    Rectangle {
        visible: box.imageRadius > 0 && box.frameColor.a > 0
        z: 1
        anchors.fill: parent
        anchors.margins: -box.imageRadius
        radius: 2 * box.imageRadius
        border.width: box.imageRadius
        border.color: box.frameColor
        color: T.transparent
    }
}
