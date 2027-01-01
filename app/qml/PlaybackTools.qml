import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: sheet
    required property string mode
    signal dismiss()
    readonly property bool speedMode: mode === 'speed'
    readonly property bool pictureMode: mode === 'picture'
    readonly property var current: app.playerPanel.current || ({})
    readonly property real rate: app.playerPanel.speed || 1
    width: Math.min(parent.width - 48, speedMode ? 440 : 530)
    height: pictureMode ? layout.implicitHeight + 32 :
            speedMode ? 262 : Math.min(parent.height - 110, 82 + 48 * Math.max(1, episodes.count))
    color: T.panel
    border.color: T.line
    radius: T.radiusLg
    MouseArea {
        anchors.fill: parent
        // Catch wheel events the list declines at its ends or over the panel margins.
        onWheel: function(wheel) { wheel.accepted = sheet.mode === 'episodes' }
    }
    function apply(value) {
        if (value >= 0.5 && value <= 3) {
            app.setSpeed(value)
            dismiss()
        }
    }
    function populate() {
        if (!mode || mode === 'picture') return
        if (mode === 'speed') {
            custom.text = String(Number(rate.toFixed(3)))
            return
        }
        const rows = app.playbackEpisodes()
        episodes.model = rows
        const norm = path => String(path).split('\\').join('/').toLowerCase()
        let index = rows.findIndex(row => norm(row.path) === norm(current.path))
        episodes.currentIndex = index
        if (index >= 0) Qt.callLater(() => episodes.positionViewAtIndex(index, ListView.Center))
    }
    onModeChanged: populate()
    onVisibleChanged: if (!visible) custom.focus = false
    Connections {
        target: app
        function onOptionsChanged() { if (sheet.mode === 'episodes') sheet.populate() }
        function onContinueShowsChanged() { if (sheet.mode === 'episodes') sheet.populate() }
        function onPlayerPanelChanged() {
            if (sheet.mode && (!app.playerPanel.hasCurrent || (sheet.pictureMode && !app.playerPanel.pictureSupported)))
                sheet.dismiss()
        }
    }
    ColumnLayout {
        id: layout
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10
        RowLayout {
            Text {
                Layout.fillWidth: true
                text: sheet.pictureMode ? T.t('Изображение') :
                      sheet.speedMode ? T.t('Скорость воспроизведения') : T.t('Выбрать серию')
                font.family: T.family
                font.pixelSize: 18
                font.bold: true
                color: T.ink
            }
            IconButton {
                objectName: 'close-playback-tools'
                glyph: 'close'
                hint: T.t('Закрыть')
                flatStyle: true
                onClicked: sheet.dismiss()
            }
        }
        ColumnLayout {
            visible: sheet.pictureMode
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: [
                    {key: 'off', label: T.t('Оригинал')},
                    {key: 'soft', label: T.t('Мягко · Anime4K Restore Soft L')},
                    {key: 'sharp', label: T.t('Чётко · Anime4K Restore L')},
                    {key: 'artcnn', label: T.t('Увеличение · ArtCNN C4F32')}
                ]
                UiButton {
                    required property var modelData
                    objectName: 'shader-' + modelData.key
                    Layout.fillWidth: true
                    alignStart: true
                    flatStyle: true
                    checked: app.playerPanel.shader === modelData.key
                    glyph: checked ? 'check_circle' : 'radio_button_unchecked'
                    text: modelData.label
                    onClicked: app.setShader(modelData.key)
                }
            }
            Text {
                objectName: 'artcnn-status'
                Layout.fillWidth: true
                Layout.leftMargin: 12
                text: app.playerPanel.artcnnScale
                      ? T.t('Масштаб подходит для ArtCNN.')
                      : T.t('ArtCNN ждёт увеличения более чем в 1,3 раза по обеим осям. Попробуйте полный экран.')
                font.family: T.family
                font.pixelSize: 13
                wrapMode: Text.Wrap
                color: T.muted
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.topMargin: 6
                implicitHeight: 1
                color: T.line
            }
            UiButton {
                objectName: 'picture-deband'
                Layout.fillWidth: true
                alignStart: true
                flatStyle: true
                checked: !!app.playerPanel.deband
                glyph: checked ? 'check_box' : 'check_box_outline_blank'
                text: T.t('Дебандинг · плавные переходы цвета')
                onClicked: app.toggleDeband()
            }
        }
        GridLayout {
            visible: sheet.speedMode
            columns: 4
            Layout.fillWidth: true
            Repeater {
                model: [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 3]
                UiButton {
                    required property real modelData
                    Layout.fillWidth: true
                    implicitHeight: 36
                    text: modelData + '×'
                    checked: sheet.rate === modelData
                    onClicked: sheet.apply(modelData)
                }
            }
        }
        RowLayout {
            visible: sheet.speedMode
            TextField {
                id: custom
                objectName: 'custom-speed'
                Layout.fillWidth: true
                Layout.preferredHeight: 42
                readonly property real value: Number(text.replace(',', '.'))
                validator: RegularExpressionValidator { regularExpression: /[0-3]?([.,][0-9]{0,3})?/ }
                selectByMouse: true
                onActiveFocusChanged: if (activeFocus) selectAll()
                onAccepted: sheet.apply(value)
                placeholderText: '0.5 – 3×'
                Accessible.name: T.t('Введите скорость от 0,5 до 3')
                font.family: T.family
                font.pixelSize: 16
                color: T.ink
                background: Rectangle {
                    radius: T.radius
                    color: T.bg
                    border.color: custom.activeFocus ? T.accent : T.line
                }
            }
            UiButton {
                objectName: 'apply-speed'
                text: T.t('Применить скорость')
                primary: true
                enabled: custom.value >= 0.5 && custom.value <= 3
                onClicked: sheet.apply(custom.value)
            }
        }
        Text {
            visible: sheet.speedMode
            Layout.fillWidth: true
            text: T.t('Держите пробел или кнопку мыши для ускорения')
            color: T.muted
            font.family: T.family
            font.pixelSize: 13
        }
        ListView {
            id: episodes
            objectName: 'quick-episode-list'
            visible: sheet.mode === 'episodes'
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            delegate: UiButton {
                required property int index
                required property var modelData
                objectName: 'quick-episode-' + index
                width: episodes.width - 10
                height: 46
                alignStart: true
                flatStyle: true
                checked: ListView.isCurrentItem
                enabled: !modelData.missing
                glyph: checked ? 'play_arrow' : modelData.finished ? 'check' : 'movie'
                text: [modelData.label, modelData.episodeTitle || modelData.filename,
                       modelData.missing ? T.t('Нет на диске') : ''].filter(Boolean).join(' · ')
                onClicked: {
                    if (!checked) app.playEpisode(modelData.path, sheet.current.showId, modelData.finished)
                    sheet.dismiss()
                }
            }
        }
    }
}
