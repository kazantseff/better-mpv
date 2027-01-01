import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: win
    visible: true
    width: 1400
    height: 900
    minimumWidth: mini ? 340 : 1020
    minimumHeight: mini ? 220 : 700
    title: T.t('BetterMPV — Центр управления')
    color: T.bg
    palette.highlight: T.accent
    palette.highlightedText: T.accentInk
    palette.mid: T.muted
    palette.window: T.bg
    palette.windowText: T.ink
    palette.base: T.panel
    palette.text: T.ink
    palette.button: T.raised
    palette.buttonText: T.ink
    palette.toolTipBase: T.panelAlt
    palette.toolTipText: T.ink

    FontLoader { source: Qt.resolvedUrl('media/manrope.ttf') }
    FontLoader { source: Qt.resolvedUrl('media/oswald.ttf') }
    FontLoader { id: icons; source: Qt.resolvedUrl('media/Round.ttf') }
    readonly property string iconFamily: icons.status === FontLoader.Ready ? icons.name : ''

    property bool mini: false
    property rect savedRect
    property int savedFlags
    property bool miniMaximized
    property string tool: ''
    readonly property bool inStage: cinema || mini
    function setMini(on) {
        if (mini === on || (on && !live)) return
        tool = ''
        tracksOpen = false
        if (on) {
            if (cinema) setCinema(false)
            miniMaximized = visibility === Window.Maximized
            if (miniMaximized) showNormal()
            savedRect = Qt.rect(x, y, width, height)
            savedFlags = flags
            mini = true
            flags = savedFlags | Qt.WindowStaysOnTopHint
            width = 480
            height = 315
            x = savedRect.x + savedRect.width - width - 18
            y = savedRect.y + savedRect.height - height - 18
            showNormal()
            cinemaInput.forceActiveFocus()
        } else {
            flags = savedFlags
            mini = false
            width = savedRect.width
            height = savedRect.height
            x = savedRect.x
            y = savedRect.y
            if (miniMaximized) showMaximized()
            else showNormal()
        }
        controlsShown = true
    }

    property bool cinema: false
    property bool restoreMaximized: false
    property bool controlsShown: true
    property bool tracksOpen: false
    readonly property Item videoOverlay: floating ? pipClose : tool ? tools : tracksOpen && cinema ? trackPicker : null
    readonly property Item videoSkip: playerPage.item?.videoSkip ?? null
    readonly property Item videoBoost: boost.visible ? boost : null
    SpeedBadge { id: boost; parent: win.videoTarget }
    readonly property Item videoStage: floating ? pip.contentItem : stage
    readonly property bool live: app.page === 'player' && app.embeddedVideo
    readonly property bool floating: app.page !== 'player' && app.embeddedVideo
    onLiveChanged: if (live && !inStage) playerPage.forceActiveFocus()
    readonly property Item videoTarget: {
        if (app.playerBusy) return null
        if (floating) return pipVideo
        if (!live || folders.visible || picks.visible || !playerPage.item || playerPage.item.videoBlocked) return null
        return mini ? unobscured : cinema ? stage : playerPage.item.videoSlot
    }
    readonly property Item videoClip: floating ? pipVideo : inStage ? unobscured : playerPage
    readonly property Item transportDock: floating ? pipBar.dock : bottomBar.dock
    readonly property QtObject floatingPlayer: pip

    // The entire page moves in one native window, including mpv's child HWND.
    property bool nativeScroll: false
    readonly property QtObject playerSheet: sheet
    readonly property bool nativePage: nativeScroll && live && !inStage && !!videoTarget && !app.countdown.seconds
    Window {
        id: sheet
        transientParent: null
        flags: Qt.FramelessWindowHint
        color: win.color
        palette: win.palette
        readonly property string iconFamily: win.iconFamily
        readonly property bool spaceEnabled: win.nativePage && win.spaceEnabled
        Component.onCompleted: app.bindPlaybackKeys(sheet)
        x: 0
        y: -Math.round(playerPage.item?.contentY ?? 0)
        width: playerPage.item?.pageWidth ?? 0
        height: Math.max(playerPage.height, playerPage.item?.contentHeight ?? 0)
        HistoryButtons {}
        // The native page receives clicks outside playback tools before the main window does.
        MouseArea {
            anchors.fill: parent
            z: 710
            visible: !!win.tool
            onClicked: win.tool = ''
        }
    }

    Window {
        id: pip
        // Qt's Windows platform reads this hint before showing the window.
        // Leave focus on the library search field until the user clicks PiP.
        readonly property bool _q_showWithoutActivating: true
        title: T.t('Картинка в картинке')
        flags: Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        transientParent: null
        visible: win.visible && win.floating
        color: 'black'
        minimumWidth: 340
        minimumHeight: 220
        width: 480
        height: 315
        readonly property string iconFamily: win.iconFamily
        readonly property bool mini: true
        readonly property bool cinema: false
        readonly property bool tracksOpen: false
        readonly property string tool: ''
        readonly property bool spaceEnabled: visible && !app.playerBusy
        function setMini(on) {
            if (on || app.playerBusy) return
            app.navigate('player')
            if (win.visibility === Window.Minimized) win.showNormal()
            win.requestActivate()
        }
        Component.onCompleted: app.bindPlaybackKeys(pip)
        onVisibleChanged: if (visible) {
            x = win.x + win.width - width - 18
            y = win.y + win.height - height - 18
            // Some window systems still activate a new window after visibleChanged.
            Qt.callLater(function() { if (pip.visible) win.requestActivate() })
        } else if (win.visible && app.page === 'player') {
            win.requestActivate()
        }
        onClosing: function(event) {
            // Qt also closes hidden top-level windows while quitting the application.
            if (!visible || !win.visible) return
            event.accepted = false
            app.quitMpv()
        }
        Shortcut { sequence: 'Esc'; onActivated: pip.setMini(false) }
        PlaybackArrows { enabled: pip.spaceEnabled }
        HistoryButtons {}
        VideoGestures {
            id: pipVideo
            width: parent.width
            height: pipBar.y
            enabled: pip.spaceEnabled
        }
        IconButton {
            id: pipClose
            objectName: 'close-floating-player'
            anchors.top: parent.top
            anchors.right: parent.right
            anchors.margins: 12
            width: 32
            height: width
            rounding: width / 2
            // Keep the button aligned with the native video cutout while pressed.
            scale: 1
            enabled: pip.spaceEnabled
            glyph: 'close'
            hint: T.t('Закрыть окно и остановить воспроизведение')
            onClicked: pip.close()
        }
        StageBar { id: pipBar; enabled: pip.spaceEnabled }
    }
    component StageBar: Rectangle {
        readonly property alias dock: layout
        anchors.bottom: parent.bottom
        width: parent.width
        // Reserve the same space above the seek bar as in the windowed player.
        height: layout.implicitHeight + 18
        color: T.panel
        MouseArea { anchors.fill: parent }
        ColumnLayout {
            id: layout
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 4
            width: parent.width - 36
        }
    }
    function setCinema(on) {
        if (on && mini) setMini(false)
        if (cinema === on || (on && !live)) return
        tool = ''
        if (on) {
            restoreMaximized = visibility === Window.Maximized
            cinema = true
            showFullScreen()
            cinemaInput.forceActiveFocus()
            controlsShown = true
        } else {
            tracksOpen = false
            cinema = false
            controlsShown = true
            if (restoreMaximized) showMaximized()
            else showNormal()
        }
    }
    readonly property bool keepVideoMode: live || app.playerBusy
    onKeepVideoModeChanged: if (!keepVideoMode) {
        setCinema(false)
        setMini(false)
    }
    onTracksOpenChanged: if (tracksOpen) tool = ''
    onToolChanged: if (tool) {
        tracksOpen = false
        tools.openingOffset = Math.round(playerPage.item?.contentY ?? 0)
    }
    Connections {
        target: app
        function onPageChanged() { win.tool = '' }
    }

    readonly property int sideWidth: width < 1140 ? 70 : 86
    readonly property int sideGap: width < 1140 ? 22 : 38
    readonly property int headerHeight: height < 760 ? 68 : 84
    readonly property bool onHome: app.page === 'continue'
    readonly property var pageComponent: {
        switch (app.page) {
        case 'continue': return home
        case 'calendar': return calendarPage
        case 'backlog': return backlog
        case 'settings': return settingsPage
        case 'storage': return storage
        case 'movie':
        case 'series':
        case 'anime':
        case 'library': return library
        case 'show': return show
        case 'player': return null
        case 'history': return history
        case 'stats': return stats
        case 'status': return status
        default: return home
        }
    }

    Shortcut {
        sequence: 'Esc'
        enabled: !win.inStage && !win.tool && app.search.length > 0 && !app.playerBusy && !folders.visible && !picks.visible
        onActivated: app.clearSearch()
    }

    Shortcut {
        sequence: 'Esc'
        enabled: win.inStage || !!win.tool
        onActivated: {
            if (win.tool) win.tool = ''
            else if (win.mini) win.setMini(false)
            else if (win.tracksOpen) win.tracksOpen = false
            else win.setCinema(false)
        }
    }
    Shortcut {
        sequences: ['F11', 'F']
        enabled: win.live && !!win.videoTarget && (win.cinema || !bar.searchFocused)
        onActivated: win.setCinema(!win.cinema)
    }
    Component.onCompleted: app.bindPlaybackKeys(win)
    readonly property bool spaceEnabled: live && !!videoTarget && !tool && (inStage || !bar.searchFocused)
    PlaybackArrows {
        enabled: app.page === 'player' && app.playerPanel.hasCurrent &&
                 !app.playerBusy && !folders.visible && !picks.visible && !playerPage.item?.videoBlocked &&
                 !win.tracksOpen && !win.tool && (win.inStage || !bar.searchFocused)
    }
    component PlaybackArrows: Item {
        id: arrows
        Shortcut { sequence: 'Left'; enabled: arrows.enabled; onActivated: app.videoKey('LEFT') }
        Shortcut { sequence: 'Right'; enabled: arrows.enabled; onActivated: app.videoKey('RIGHT') }
        Shortcut { sequence: 'Up'; enabled: arrows.enabled; onActivated: app.adjustVolume(5) }
        Shortcut { sequence: 'Down'; enabled: arrows.enabled; onActivated: app.adjustVolume(-5) }
    }
    // Observe side buttons without overriding the cursor of the item underneath.
    component HistoryButtons: TapHandler {
        enabled: !app.playerBusy && !win.tool && !win.tracksOpen
        acceptedButtons: Qt.BackButton | Qt.ForwardButton
        onTapped: function(point, button) { app.visitHistory(button === Qt.ForwardButton) }
    }
    HistoryButtons {}
    function openLibraryFolders() { folders.open() }
    function reviewSimilar(text) { picks.review(text) }
    Recommendations { id: picks }
    LibraryFolders { id: folders; objectName: 'libraryFolders' }

    Sidebar {
        id: side
        enabled: !app.playerBusy
        width: win.sideWidth
        height: parent.height
    }

    Loader {
        id: pages
        enabled: !app.playerBusy
        x: side.width + (win.onHome ? 0 : win.sideGap)
        y: win.onHome ? 0 : heading.y + heading.height
        width: win.width - x - (win.onHome ? 0 : win.sideGap)
        height: parent.height - y
        sourceComponent: win.pageComponent
    }

    // Keep the same transport bar and skip button alive when they move to PiP.
    Loader {
        id: playerPage
        anchors.fill: pages
        enabled: !app.playerBusy
        visible: app.page === 'player'
        active: app.page === 'player' || app.embeddedVideo
        sourceComponent: player
    }

    Rectangle {
        visible: win.onHome
        x: side.width
        width: parent.width - x
        height: win.headerHeight
        color: T.bg
        opacity: Math.min(1, Math.max(0, (pages.item?.contentY || 0) / height))
        MouseArea { anchors.fill: parent }
    }

    TopBar {
        id: bar
        x: side.width + win.sideGap
        width: win.width - x - win.sideGap
        height: win.headerHeight
        enabled: !app.playerBusy
        onFoldersRequested: win.openLibraryFolders()
        onRecommendationsRequested: picks.openFor(app.page)
    }

    RowLayout {
        id: heading
        visible: !win.onHome && !(win.pageComponent === library && app.search.trim().length > 0)
        enabled: !app.playerBusy
        x: bar.x; y: bar.height
        width: bar.width; height: !visible ? 0 : win.height < 760 ? 50 : 64
        spacing: 14
        IconButton {
            visible: app.page === 'show'
            glyph: 'arrow_back'
            hint: T.t('Назад')
            flatStyle: true
            onClicked: app.goBack()
        }
        Text {
            visible: app.page !== 'show'
            Layout.maximumWidth: heading.width * 0.62
            textFormat: Text.PlainText
            text: app.headerTitle
            color: T.ink
            font.family: T.family
            font.pixelSize: win.height < 760 ? 23 : 28
            font.weight: Font.ExtraBold
            font.letterSpacing: -0.8
            elide: Text.ElideRight
        }
        Text {
            Layout.fillWidth: true
            textFormat: Text.PlainText
            text: app.headerSubtitle
            color: T.muted
            font.family: T.family
            font.pixelSize: 14
            elide: Text.ElideRight
        }
    }

    // Long lists scroll independently.
    component ScrollingPage: Flickable {
        id: scroller
        required property Component page
        clip: true
        contentWidth: width
        contentHeight: content.height + (win.onHome ? 28 : 42)
        flickableDirection: Flickable.VerticalFlick
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded; width: 7 }
        Loader {
            id: content
            width: scroller.width
            sourceComponent: scroller.page
        }
    }

    Rectangle {
        id: stage
        anchors.fill: parent
        z: 700
        color: 'black'
        visible: win.inStage
        Item {
            id: unobscured
            width: parent.width
            height: parent.height - (bottomBar.visible ? bottomBar.height : 0)
        }
        VideoGestures { id: cinemaInput; anchors.fill: parent }
        MouseArea {
            anchors.fill: parent
            visible: win.tracksOpen
            onClicked: win.tracksOpen = false
        }
        TrackPicker {
            id: trackPicker
            anchors.right: parent.right
            anchors.bottom: bottomBar.top
            anchors.rightMargin: 18
            anchors.bottomMargin: 8
            visible: win.tracksOpen
        }
        StageBar {
            id: bottomBar
            objectName: 'cinemaBar'
            visible: win.controlsShown || win.tracksOpen || !!win.tool
        }
    }

    MouseArea {
        z: 710
        anchors.fill: parent
        visible: !!win.tool
        onClicked: win.tool = ''
    }
    PlaybackTools {
        id: tools
        // Keep the compact menus beside the video as the settings scroll into view.
        // The tall episode list needs the full window and scrolls independently.
        readonly property bool onCard: (pictureMode || speedMode) && win.live && !win.inStage && !!win.videoTarget
        property real openingOffset: 0
        parent: onCard && win.nativePage ? sheet.contentItem : win.contentItem
        z: 720
        visible: !!win.tool
        anchors.right: parent.right
        anchors.rightMargin: !onCard ? 24 : win.nativePage ? 20 : win.width - playerPage.x - playerPage.item.pageWidth + 20
        y: {
            if (win.cinema) return win.height - bottomBar.height - 8 - height
            if (!onCard) return Math.round((win.height - height) / 2)
            const origin = win.nativePage ? 0 : playerPage.y - Math.round(playerPage.item.contentY)
            const video = win.videoTarget
            const bottom = video.mapToItem(parent, 0, video.height).y
            return Math.round(Math.max(origin + openingOffset + 8, bottom - height))
        }
        mode: win.tool
        onDismiss: win.tool = ''
    }

    BusyIndicator {
        anchors.centerIn: parent
        running: app.loading && !app.playerBusy && ['continue', 'movie', 'series', 'anime', 'library'].includes(app.page)
        visible: running
        palette.dark: T.accent
    }

    // Block input while mpv starts, loads or closes.
    Rectangle {
        anchors.fill: parent
        visible: app.playerBusy
        z: 900
        color: T.veil

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            onWheel: function (wheel) { wheel.accepted = true }
        }

        Rectangle {
            anchors.centerIn: parent
            width: 300
            height: 98
            radius: T.radiusLg
            color: T.panel
            border.width: 1
            border.color: T.raised

            RowLayout {
                anchors.centerIn: parent
                spacing: 14

                UiIcon {
                    id: spinIcon
                    glyph: 'autorenew'
                    size: 28
                    color: T.accent
                    RotationAnimator on rotation {
                        running: app.playerBusy
                        loops: Animation.Infinite
                        from: 0
                        to: 360
                        duration: 900
                    }
                }
                ColumnLayout {
                    spacing: 3
                    Text {
                        text: app.busyText || T.t('Подождите…')
                        color: T.ink
                        font.family: T.family
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: (app.busyText || '').indexOf(T.t('Закрываю')) >= 0 ? T.t('Закрытие mpv') : T.t('Подготовка видео')
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 12
                    }
                }
            }
        }
    }

    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: win.mini ? 62 : 32
        width: Math.min(610, win.width - 16); height: 82; radius: T.radiusLg
        visible: !!app.countdown.seconds
        color: T.panel
        border.color: T.accentBorder
        z: 800
        RowLayout {
            anchors.fill: parent; anchors.margins: 16
            UiIcon { glyph: 'skip_next'; color: T.green; size: 31 }
            Text {
                Layout.fillWidth: true
                color: T.ink; font.family: T.family; font.pixelSize: 17; font.bold: true
                text: T.t('Далее  ') + (app.countdown.label || '') + '   ·   ' + (app.countdown.seconds || 0) + T.t(' с')
                textFormat: Text.PlainText; elide: Text.ElideRight
            }
            UiButton { text: T.t('Отмена'); onClicked: app.countdownAction(false) }
            UiButton { text: T.t('Смотреть сейчас'); primary: true; onClicked: app.countdownAction(true) }
        }
    }

    ToastOverlay {
        id: toast
        parent: win.nativePage ? sheet.contentItem : win.contentItem
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 24 + (win.nativePage ? sheet.height + sheet.y - playerPage.height : 0)
        z: 1000
    }

    Connections {
        target: app
        function onToast(text, kind) { toast.show(text, kind) }
    }

    onClosing: function (close) {
        if (app.titleImport.busy) {
            close.accepted = false
            toast.show(T.t('Дождитесь завершения перемещения.'), 'info')
            return
        }
        // Embedded playback ends with its host. External F9 sessions stay open.
        app.shutdown()
    }

    Component { id: settingsPage; SettingsPage {} }
    Component { id: storage; StoragePage {} }
    Component { id: calendarPage; ReleaseCalendar {} }
    Component { id: backlog; BacklogPage { onDiscover: picks.openFor('') } }
    Component { id: history; HistoryPage {} }
    Component { id: stats; ScrollingPage { page: Component { Statistics {} } } }
    Component { id: home; ScrollingPage { page: Component { ContinuePage { onFoldersRequested: win.openLibraryFolders() } } } }
    Component { id: library; LibraryPage { onFoldersRequested: win.openLibraryFolders() } }
    Component { id: show; ShowPage {} }
    Component {
        id: player
        Flickable {
            id: playerScroll
            objectName: 'player-scroll'
            readonly property alias videoSlot: details.videoSlot
            readonly property alias videoSkip: details.videoSkip
            readonly property alias videoBlocked: details.videoBlocked
            clip: true
            pixelAligned: true
            contentWidth: width
            contentHeight: details.height + 42
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            ScrollBar.vertical: ScrollBar {
                id: scrollHandle
                policy: ScrollBar.AsNeeded
                width: 7
                onPressedChanged: if (pressed) glide.stop()
            }
            readonly property real pageWidth: width - (win.nativeScroll && app.embeddedVideo ? scrollHandle.width : 0)
            PlayerPage {
                id: details
                host: win
                parent: win.nativePage ? sheet.contentItem : playerScroll.contentItem
                width: playerScroll.pageWidth
            }
            // Count every notch in a burst, including several in the same frame.
            // Leave touchpad pixel deltas and scrollbar dragging to Flickable.
            WheelHandler {
                target: null
                enabled: app.embeddedVideo && !win.inStage
                acceptedDevices: PointerDevice.Mouse
                onWheel: function(event) {
                    if (event.pixelDelta.y || !event.angleDelta.y) {
                        glide.stop()
                        event.accepted = false
                        return
                    }
                    playerScroll.cancelFlick()
                    const delta = -event.angleDelta.y / 120 * Qt.styleHints.wheelScrollLines * 48
                    const current = playerScroll.contentY
                    const start = glide.running && (glide.to - current) * delta > 0 ? glide.to : current
                    const limit = Math.max(0, playerScroll.contentHeight - playerScroll.height)
                    const end = Math.max(0, Math.min(start + delta, limit))
                    if (!glide.running || end !== glide.to) {
                        glide.stop()
                        glide.to = end
                        if (end !== current) glide.start()
                    }
                    event.accepted = true
                }
            }
            NumberAnimation {
                id: glide
                target: playerScroll
                property: 'contentY'
                duration: T.speed
                easing.type: Easing.OutQuad
            }
            readonly property bool scrolling: glide.running || moving || scrollHandle.pressed
            onContentHeightChanged: glide.stop()
            onHeightChanged: glide.stop()
            onMovementStarted: glide.stop()
            readonly property string file: details.cur?.path || ''
            onFileChanged: scrollToTop()
            onVisibleChanged: if (visible) scrollToTop()
            function scrollToTop() {
                glide.stop()
                cancelFlick()
                contentY = originY
            }
        }
    }
    Component { id: status; StatusPage {} }
}
