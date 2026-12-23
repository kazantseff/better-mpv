import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Popup {
    id: editor
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: 660; padding: 22
    modal: true; focus: true
    property string face
    property string ink
    property real sync
    readonly property var fonts: ['Segoe UI','Arial','Verdana','Georgia','Consolas']
    readonly property var colors: ['#FFFFFF','#FFF1AD','#9CE8FF','#ACFFD8','#FFCABB']
    onAboutToShow: {
        let style = app.subtitleStyle
        face = style['sub-font']
        ink = style['sub-color']
        size.value = style['sub-font-size']
        outline.value = style['sub-outline-size']
        pos.value = style['sub-pos']
        sync = Number(app.playerPanel.delay || 0)
    }
    function adjust(value) {
        sync = Math.max(-30, Math.min(30, Math.round(value * 100) / 100))
        app.subtitleDelay(sync)
    }
    background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.ink }
    Overlay.modal: Rectangle { color: T.veil }
    component LabelText: Text {
        font.family: T.family; color: T.ink2; font.pixelSize: 15
    }
    component Adjust: RowLayout {
        id: row
        required property string title
        required property real low
        required property real high
        property alias value: slider.value
        LabelText { text: row.title; Layout.preferredWidth: 105 }
        Slider {
            id: slider
            Layout.fillWidth: true; from: row.low; to: row.high; stepSize: 1
            snapMode: Slider.SnapAlways; palette.highlight: T.accent; palette.window: T.raised
        }
        LabelText { text: Math.round(row.value); Layout.preferredWidth: 40; horizontalAlignment: Text.AlignRight }
    }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            LabelText { text: T.t('Субтитры'); font.pixelSize: 24; color: T.ink; font.bold: true }
            Item { Layout.fillWidth: true }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: editor.close() }
        }
        Item {
            Layout.fillWidth: true; Layout.preferredHeight: 116
            NightSky { anchors.fill: parent }
            Canvas {
                id: preview
                anchors.fill: parent
                property string face: editor.face
                property string ink: editor.ink
                property real pixels: size.value * 0.62
                property real line: outline.value
                property real placement: pos.value
                onFaceChanged: requestPaint()
                onInkChanged: requestPaint()
                onPixelsChanged: requestPaint()
                onLineChanged: requestPaint()
                onPlacementChanged: requestPaint()
                onPaint: {
                    let ctx = getContext('2d')
                    ctx.reset()
                    ctx.font = Math.max(8, pixels) + 'px "' + face + '"'
                    ctx.textAlign = 'center'
                    ctx.textBaseline = 'middle'
                    ctx.lineJoin = 'round'
                    ctx.strokeStyle = '#000000'
                    ctx.lineWidth = line * 1.25
                    ctx.fillStyle = ink
                    let y = pixels * .65 + 6 + (height - pixels * 1.3 - 12) * placement / 100
                    let sample = T.t('Видишь звёзды над озером?')
                    if (line > 0) ctx.strokeText(sample, width/2, y)
                    ctx.fillText(sample, width/2, y)
                }
            }
        }
        RowLayout {
            Repeater {
                model: editor.fonts
                UiButton {
                    required property string modelData
                    Layout.fillWidth: true; implicitHeight: 36
                    checked: editor.face === modelData; text: modelData
                    onClicked: editor.face = modelData
                }
            }
        }
        RowLayout {
            spacing: 14
            LabelText { text: T.t('Цвет'); Layout.preferredWidth: 92 }
            Repeater {
                model: editor.colors
                Button {
                    id: swatch
                    required property string modelData
                    implicitHeight: 30; implicitWidth: 30
                    Accessible.name: T.t('Цвет ') + modelData
                    background: Rectangle {
                        radius: 15; color: swatch.modelData
                        border.color: swatch.visualFocus ? T.accent : editor.ink === swatch.modelData ? T.ink : T.line
                        border.width: swatch.visualFocus ? 3 : editor.ink === swatch.modelData ? 2 : 1
                    }
                    contentItem: UiIcon { glyph: editor.ink === swatch.modelData ? 'check' : ''; color: T.ink; size: 19 }
                    onClicked: editor.ink = modelData
                }
            }
        }
        Adjust { id: size; title: T.t('Размер'); low: 18; high: 76 }
        Adjust { id: outline; title: T.t('Обводка'); low: 0; high: 8 }
        Adjust { id: pos; title: T.t('Положение'); low: 0; high: 100 }
        RowLayout {
            visible: app.playerPanel.playerState === 'playing'
            LabelText { text: T.t('Сдвиг в этом видео'); Layout.fillWidth: true }
            UiButton { text: T.t('−0,1 с'); onClicked: editor.adjust(editor.sync - 0.1) }
            LabelText {
                Layout.preferredWidth: 84; horizontalAlignment: Text.AlignHCenter
                text: (editor.sync > 0 ? '+' : '') + editor.sync.toFixed(2) + T.t(' с')
            }
            UiButton { text: T.t('+0,1 с'); onClicked: editor.adjust(editor.sync + 0.1) }
            IconButton { glyph: 'restart_alt'; hint: T.t('Сбросить сдвиг'); onClicked: editor.adjust(0) }
        }
        LabelText {
            Layout.fillWidth: true; wrapMode: Text.Wrap
            text: T.t('Стиль применяется к текстовым субтитрам. Сдвиг меняется сразу, плюс показывает текст позже.')
            color: T.muted; font.pixelSize: 13
        }
        RowLayout {
            UiButton {
                text: T.t('Вернуть стиль mpv'); flatStyle: true
                onClicked: { app.saveSubtitles('', 0, '', 0, 0); editor.close() }
            }
            Item { Layout.fillWidth: true }
            UiButton {
                text: T.t('Применить стиль'); primary: true
                onClicked: { app.saveSubtitles(editor.face, size.value, editor.ink, outline.value, pos.value); editor.close() }
            }
        }
    }
}
