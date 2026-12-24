import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: editor
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: 680
    padding: 26
    focus: true
    modal: true
    closePolicy: Popup.CloseOnEscape
    property string key
    property string kind
    property bool removing
    property string error

    function begin(category, name, entry) {
        key = entry?.id || ''
        kind = ['movie', 'series', 'anime'].includes(category) ? category : 'movie'
        field.text = name
        watched.checked = !!entry?.watched
        rating.score = entry?.personalRating || 0
        removing = false
        error = ''
        open()
        field.forceActiveFocus()
    }

    function save() {
        error = app.saveEntry(key, kind, field.text, watched.checked, watched.checked ? rating.score : 0)
        if (!error) close()
    }

    background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            Text {
                Layout.fillWidth: true
                text: editor.key ? T.t('Изменить запись') : T.t('Добавить без файла')
                color: T.ink
                font.family: T.display
                font.pixelSize: 26
                font.bold: true
            }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: editor.close() }
        }
        RowLayout {
            enabled: !editor.removing
            Repeater {
                model: [T.t('Фильм'), T.t('Сериал'), T.t('Аниме')]
                UiButton {
                    required property int index
                    required property string modelData
                    readonly property string category: ['movie', 'series', 'anime'][index]
                    Layout.fillWidth: true
                    text: modelData
                    checked: editor.kind === category
                    onClicked: editor.kind = category
                }
            }
        }
        TextField {
            id: field
            objectName: 'entry-title'
            Layout.fillWidth: true
            Layout.preferredHeight: 48
            enabled: !editor.removing
            maximumLength: 200
            leftPadding: 14
            rightPadding: 14
            selectByMouse: true
            placeholderText: T.t('Название')
            color: T.ink
            placeholderTextColor: T.muted
            font.family: T.family
            font.pixelSize: 16
            onAccepted: if (text.trim()) editor.save()
            background: Rectangle {
                radius: T.radius
                color: T.bg
                border.color: field.activeFocus ? T.accent : T.line
            }
        }
        CheckBox {
            id: watched
            objectName: 'entry-watched'
            enabled: !editor.removing
            text: T.t('Просмотрено')
            font.family: T.family
            font.pixelSize: 15
        }
        PersonalRating {
            id: rating
            visible: watched.checked
            enabled: !editor.removing
            onPicked: value => score = value
        }
        Text {
            Layout.fillWidth: true
            text: editor.removing ? T.t('Удалить запись и личную оценку из библиотеки?') :
                  editor.error || (rating.score && !watched.checked ? T.t('При сохранении оценка будет снята.') :
                  T.t('Запись сохранится без видеофайла. Время просмотра не изменится.'))
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: editor.error || editor.removing ? T.danger : T.muted
            font.family: T.family
            font.pixelSize: 14
        }
        RowLayout {
            UiButton {
                visible: !!editor.key
                ink: T.danger
                text: editor.removing ? T.t('Подтвердить удаление') : T.t('Удалить')
                onClicked: {
                    if (!editor.removing) editor.removing = true
                    else {
                        editor.close()
                        app.removeEntry(editor.key)
                    }
                }
            }
            Item { Layout.fillWidth: true }
            UiButton { text: T.t('Отмена'); onClicked: editor.close() }
            UiButton {
                objectName: 'entry-save'
                visible: !editor.removing
                text: T.t('Сохранить')
                enabled: !!field.text.trim()
                primary: true
                onClicked: editor.save()
            }
        }
    }
}
