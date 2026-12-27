import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    property string iconName: ''
    property string title: ''
    property string text: ''
    property string hint: ''
    property var actions: []
    property bool hasShelf: false
    property url artwork
    property url poster
    signal actionTriggered(string action)

    readonly property bool illustrated: !app.search.trim() && iconName !== 'error_outline'
    readonly property var folders: visible && app.page === 'continue' ? app.libraryRoots : []
    readonly property bool showFolders: app.page === 'continue' && illustrated && folders.length > 0
    readonly property real footerHeight: showFolders ? 88 : 0
    readonly property real coverHeight: height - footerHeight
    readonly property bool home: app.page === 'continue'
    readonly property real inset: home ? Window.window.sideGap : 24
    readonly property int header: home ? Window.window.headerHeight : 0
    readonly property real copyWidth: Math.max(344, Math.min(585, width * 0.46))
    implicitHeight: Math.max(360, hasShelf ? Window.height * 0.56 :
                             Window.height - (home ? 28 : app.page === 'player' ? 300 : 240),
                             words.height + footerHeight + header + 48)

    Backdrop {
        visible: root.illustrated
        width: parent.width
        height: root.coverHeight
        header: root.home
        artwork: root.artwork
        poster: root.poster
    }

    Column {
        id: words
        readonly property int alignment: root.illustrated ? Text.AlignLeft : Text.AlignHCenter
        width: root.illustrated ? root.copyWidth - root.inset : Math.min(root.width, 660)
        x: root.illustrated ? root.inset : (root.width - width) / 2
        y: root.header + Math.max(0, (root.coverHeight - root.header - height) / 2)
        spacing: app.page === "player" && Window.height < 760 ? 12 : 20
        UiIcon {
            visible: !root.illustrated
            anchors.horizontalCenter: parent.horizontalCenter
            size: 60
            color: T.accent
            glyph: root.iconName
        }
        Text {
            width: parent.width
            textFormat: Text.PlainText
            horizontalAlignment: words.alignment
            text: root.title
            color: T.ink
            font.family: T.family
            font.pixelSize: root.illustrated ? Math.min(72, width * 0.135) : 45
            lineHeightMode: Text.FixedHeight
            lineHeight: Math.round(font.pixelSize * 1.12)
            bottomPadding: font.pixelSize * 0.08
            font.weight: Font.ExtraBold
            font.letterSpacing: -1.6
            wrapMode: Text.Wrap
        }
        Text {
            width: Math.min(parent.width, 420)
            x: root.illustrated ? 0 : (parent.width - width) / 2
            horizontalAlignment: words.alignment
            text: root.text
            textFormat: Text.PlainText
            color: T.ink2
            font.family: T.family
            font.pixelSize: 16
            lineHeight: 1.25
            wrapMode: Text.Wrap
            maximumLineCount: 5
            elide: Text.ElideRight
        }
        Flow {
            width: parent.width
            topPadding: 9
            spacing: 10
            leftPadding: root.illustrated || buttons.count !== 1 ? 0 :
                Math.max(0, (width - (buttons.itemAt(0)?.implicitWidth || 0)) / 2)
            Repeater {
                id: buttons
                model: root.actions
                UiButton {
                    required property var modelData
                    text: modelData.label
                    implicitHeight: 50
                    glyph: modelData.glyph || ''
                    primary: !!modelData.primary
                    width: Math.min(implicitWidth, parent.width)
                    enabled: (modelData.action !== 'rescan' || !app.rescanBusy) &&
                             (modelData.action !== 'retry' || !app.refreshBusy)
                    onClicked: root.actionTriggered(modelData.action)
                }
            }
        }
        Text {
            visible: root.hint !== ''
            width: parent.width
            text: root.hint
            font.family: T.family
            font.pixelSize: 13
            color: T.muted
            wrapMode: Text.Wrap
            horizontalAlignment: words.alignment
        }
    }

    Rectangle {
        visible: root.showFolders
        y: root.coverHeight + 12
        x: root.inset
        width: root.width - 2 * root.inset
        height: 1
        color: T.line
    }
    RowLayout {
        visible: root.showFolders
        anchors.bottom: parent.bottom
        x: root.inset
        width: parent.width - 2 * root.inset
        spacing: 14
        Repeater {
            model: root.folders.slice(0, root.width < 950 ? 2 : 3)
            Button {
                id: folder
                required property var modelData
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                implicitHeight: 60
                hoverEnabled: true
                Accessible.name: modelData.path
                background: Rectangle {
                    radius: T.radius
                    color: folder.hovered || folder.visualFocus ? T.hover : T.transparent
                }
                contentItem: RowLayout {
                    spacing: 8
                    UiIcon { glyph: 'folder_open'; size: 26; color: T.accent }
                    ColumnLayout {
                        spacing: 1
                        Text {
                            text: folder.modelData.kind === 'movie' ? T.t('Фильмы') : folder.modelData.kind === 'anime' ? T.t('Аниме') : T.t('Сериалы')
                            color: T.ink
                            font.family: T.family
                            font.weight: Font.DemiBold
                            font.pixelSize: 16
                        }
                        Text {
                            Layout.fillWidth: true
                            text: folder.modelData.path
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: T.muted
                            font.family: T.family
                            font.pixelSize: 13
                        }
                    }
                    Text {
                        text: folder.modelData.exists ? T.t('Найдено') : T.t('Нет папки')
                        color: folder.modelData.exists ? T.green : T.danger
                        font.family: T.family
                        font.pixelSize: 13
                    }
                    UiIcon { glyph: 'chevron_right'; color: T.muted }
                }
                onClicked: root.Window.window.openLibraryFolders()
            }
        }
    }
}
