import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Popup {
    id: root
    required property var show
    readonly property var api: app.recommendations
    property bool failed: false
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(610, parent.width - 48)
    modal: true
    focus: true
    padding: 26
    background: Rectangle { radius: T.radiusXl; color: T.bg; border.color: T.line }

    function begin() {
        api.load()
        failed = false
        note.text = (api.state.titleNotes || {})[show.id] || ''
        for (let i = 0; i < criteria.count; ++i) criteria.itemAt(i).checked = false
        open()
    }
    function finish(review) {
        failed = !api.saveTitleNote(show.id, note.text)
        if (failed) return
        if (review) {
            let parts = [show.displayTitle, show.originalTitle, show.yearText, show.kindLabel]
            let title = parts.filter((x, i) => x && parts.indexOf(x) === i).join(' · ')
            let selected = []
            for (let i = 0; i < criteria.count; ++i) {
                let item = criteria.itemAt(i)
                if (item.checked) selected.push(item.text)
            }
            let request = T.t('Подбери другие произведения, похожие на «%1».').arg(title.slice(0, 360))
            if (selected.length) request += ' ' + selected.join(', ') + '.'
            if (note.text.trim()) request += ' ' + T.t('Мне понравилось') + ' — ' + note.text.trim().replace(/\s+/g, ' ')
            root.parent.Window.window.reviewSimilar(request)
        }
        close()
    }
    component LabelText: Text {
        Layout.fillWidth: true
        font.family: T.family
        font.pixelSize: 15
        color: T.ink
        elide: Text.ElideRight
        textFormat: Text.PlainText
    }
    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            LabelText { text: T.t('Найти похожее'); font.family: T.display; font.pixelSize: 28; font.bold: true }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: root.close() }
        }
        LabelText { text: root.show.displayTitle || ''; color: T.muted; Layout.topMargin: -12 }
        LabelText { text: T.t('Что мне понравилось'); font.bold: true; Layout.topMargin: 8 }
        ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: 100
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            TextArea {
                id: note
                objectName: 'title-note'
                padding: 12
                color: T.ink
                font.family: T.family
                font.pixelSize: 15
                textFormat: TextEdit.PlainText
                placeholderText: T.t('Необязательно. Заметка сохранится для этого названия.')
                placeholderTextColor: T.muted
                wrapMode: TextEdit.Wrap
                background: Rectangle { radius: T.radius; color: T.panel; border.color: note.activeFocus ? T.accent : T.line }
            }
        }
        LabelText { text: T.t('Что учесть при подборе'); font.bold: true }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                id: criteria
                model: [T.t('Похожая атмосфера'), T.t('Похожий сюжет'), T.t('Похожие персонажи'),
                        T.t('Похожий визуальный стиль'), T.t('Тот же режиссёр'), T.t('Взрослее или мрачнее'),
                        T.t('Менее предсказуемо')]
                UiButton {
                    required property int index
                    required property string modelData
                    objectName: 'criterion-' + index
                    text: modelData
                    checkable: true
                    implicitHeight: 36
                }
            }
        }
        LabelText {
            visible: root.failed || note.length > 800
            text: note.length > 800 ? T.t('Сократите заметку до 800 символов') : T.t('Не удалось сохранить заметку')
            color: T.danger
        }
        RowLayout {
            Layout.topMargin: 8
            enabled: note.length <= 800
            UiButton { text: T.t('Сохранить заметку'); flatStyle: true; onClicked: root.finish(false) }
            Item { Layout.fillWidth: true }
            UiButton {
                objectName: 'review-similar'
                text: T.t('Проверить запрос')
                primary: true
                glyph: 'arrow_forward'
                onClicked: root.finish(true)
            }
        }
    }
}
