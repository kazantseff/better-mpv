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
    property bool backlogMode: false
    property var selectedHit: ({})
    property bool correcting: false
    property bool hasOverride: false
    property string key
    property string kind
    property bool removing
    property string error
    property string reference: ''
    property var matches: []
    property int requestId: 0
    property string searchState: ''
    property var pick: null

    function beginPick(pick) {
        const linked = !!pick.tmdbRef
        begin(pick.kind, pick.title + (linked && pick.year ? ' (' + pick.year + ')' : ''), {tmdbRef: pick.tmdbRef})
        editor.pick = pick
    }

    function dismiss() {
        debounce.stop()
        if (requestId) app.cancelSuggestions()
        requestId = 0
        searchState = ''
        matches = []
        choices.currentIndex = -1
    }

    function search() {
        dismiss()
        error = ''
        if (app.features.online && !reference && field.text.trim().length >= 2)
            debounce.restart()
    }

    function choose(index) {
        const hit = matches[index]
        if (!hit) return
        const suffix = hit.year ? ' (' + hit.year + ')' : ''
        field.text = hit.title.slice(0, field.maximumLength - suffix.length) + suffix
        selectedHit = hit
        reference = hit.ref
        dismiss()
        field.forceActiveFocus()
        field.cursorPosition = field.text.length
    }

    Timer {
        id: debounce
        interval: 350
        onTriggered: {
            editor.requestId = app.suggestTitles(editor.kind, field.text)
            editor.searchState = editor.requestId ? 'busy' : ''
        }
    }
    Connections {
        target: app
        function onTitleSuggestions(seq, rows, failure) {
            if (!editor.visible || seq !== editor.requestId) return
            editor.requestId = 0
            editor.matches = rows
            choices.currentIndex = -1
            editor.searchState = failure || (rows.length ? '' : 'empty')
        }
    }
    onClosed: dismiss()

    function begin(category, name, entry, fix = false, remove = false) {
        pick = null
        correcting = fix
        hasOverride = !!entry?.tmdbRef
        key = entry?.id || ''
        kind = ['movie', 'series', 'anime'].includes(category) ? category : 'movie'
        field.text = name
        reference = fix ? '' : entry?.tmdbRef || ''
        watched.checked = !!entry?.watched
        watches.value = entry?.playCount || 1
        rating.score = entry?.personalRating || 0
        removing = remove
        error = ''
        open()
        if (!removing) {
            field.forceActiveFocus()
            search()
        }
    }

    function save() {
        if (correcting) {
            if (reference) applyMatch(reference)
            return
        }
        error = backlogMode ? app.recommendations.addManual(kind, field.text, reference ? selectedHit : {}) :
                app.saveEntry(key, kind, field.text, watched.checked ? watches.value : 0, watched.checked ? rating.score : 0,
                              reference, pick?.key || '', pick?.why || '')
        if (!error) close()
    }

    function applyMatch(ref) {
        error = app.fixMatch(key, ref)
        if (!error) close()
    }

    background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Text {
                Layout.fillWidth: true
                text: editor.backlogMode ? T.t('Добавить на потом') : editor.correcting ? T.t('Исправить совпадение') : editor.key ? T.t('Изменить запись') : T.t('Добавить без файла')
                color: T.ink
                font.family: T.display
                font.pixelSize: 26
                font.bold: true
            }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); flatStyle: true; onClicked: editor.close() }
        }
        RowLayout {
            visible: !editor.correcting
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
                    onClicked: {
                        if (editor.kind === category) return
                        editor.kind = category
                        editor.reference = ''
                        field.forceActiveFocus()
                        editor.search()
                    }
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
            onTextEdited: {
                editor.reference = ''
                editor.search()
            }
            Keys.priority: Keys.BeforeItem
            Keys.onPressed: event => {
                if (!choices.count) return
                if (event.key === Qt.Key_Down)
                    choices.currentIndex = (choices.currentIndex + 1) % choices.count
                else if (event.key === Qt.Key_Up)
                    choices.currentIndex = choices.currentIndex <= 0 ? choices.count - 1 : choices.currentIndex - 1
                else if (event.key === Qt.Key_Tab && !event.modifiers)
                    editor.choose(Math.max(0, choices.currentIndex))
                else if (event.key === Qt.Key_Escape)
                    editor.dismiss()
                else return
                event.accepted = true
            }
            onAccepted: {
                if (choices.currentIndex >= 0) editor.choose(choices.currentIndex)
                else if (text.trim()) editor.save()
            }
            background: Rectangle {
                radius: T.radius
                color: T.bg
                border.color: field.activeFocus ? T.accent : T.line
            }
        }
        Text {
            visible: choices.count > 0
            text: T.t('Совпадения в TMDB  ·  ↑ ↓ и Enter для выбора')
            color: T.muted
            font.family: T.family
            font.pixelSize: 13
        }
        ListView {
            id: choices
            objectName: 'title-matches'
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(count, 4) * 41
            visible: count > 0
            clip: true
            model: editor.matches
            currentIndex: -1
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            delegate: ItemDelegate {
                id: option
                required property int index
                required property var modelData
                objectName: 'title-match-' + index
                width: choices.width - 10
                height: 41
                hoverEnabled: true
                focusPolicy: Qt.NoFocus
                Accessible.name: modelData.title + ' ' + modelData.year
                background: Rectangle {
                    radius: T.radius
                    color: option.ListView.isCurrentItem ? T.tint : option.hovered ? T.hover : T.panelAlt
                }
                contentItem: RowLayout {
                    spacing: 12
                    UiIcon {
                        glyph: option.modelData.media === 'movie' ? 'movie' : 'tv'
                        color: T.accent
                        size: 19
                    }
                    Text {
                        Layout.fillWidth: true
                        text: option.modelData.title + (option.modelData.original &&
                              option.modelData.original !== option.modelData.title ? '  ·  ' + option.modelData.original : '')
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: T.ink
                        font.family: T.family
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: (option.modelData.media === 'movie' ? T.t('Фильм') : T.t('Сериал')) +
                              (option.modelData.year ? '  ·  ' + option.modelData.year : '')
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 13
                    }
                }
                onClicked: editor.choose(index)
            }
        }
        Text {
            Layout.fillWidth: true
            visible: text.length > 0
            font.family: T.family
            font.pixelSize: 13
            color: editor.reference ? T.green : T.muted
            wrapMode: Text.Wrap
            text: {
                if (editor.reference) return T.t('Выбрано в TMDB') + '  ·  ' +
                    (editor.reference.startsWith('movie:') ? T.t('Фильм') : T.t('Сериал'))
                switch (editor.searchState) {
                case 'busy': return T.t('Поиск в TMDB…')
                case 'empty': return editor.correcting ? T.t('Совпадений нет. Измените запрос.') : T.t('Совпадений нет. Измените запрос или сохраните название вручную.')
                case 'token': return T.t('Для подсказок нужен токен TMDB.')
                case 'network': return editor.correcting ? T.t('TMDB недоступен') : T.t('TMDB недоступен. Название можно сохранить вручную.')
                default: return ''
                }
            }
        }
        RowLayout {
            visible: !editor.backlogMode && !editor.correcting
            enabled: !editor.removing
            spacing: 12
            CheckBox {
                id: watched
                objectName: 'entry-watched'
                text: T.t('Просмотрено')
                font.family: T.family
                font.pixelSize: 15
            }
            Text {
                visible: watched.checked
                text: T.t('Полных просмотров')
                color: T.ink2
                font.family: T.family
                font.pixelSize: 14
            }
            SpinBox {
                id: watches
                objectName: 'entry-watches'
                visible: watched.checked
                Accessible.name: T.t('Полных просмотров')
                from: 1
                to: 9999
                editable: true
            }
        }
        PersonalRating {
            id: rating
            visible: !editor.correcting && watched.checked
            enabled: !editor.removing
            onPicked: value => score = value
        }
        Text {
            Layout.fillWidth: true
            text: editor.backlogMode ? (editor.error || T.t('Выберите совпадение или введите название вручную. Год можно указать в скобках.')) :
                  editor.correcting ? (editor.error || (app.features.online ? T.t('Выберите совпадение в TMDB') : T.t('Включите загрузку TMDB в настройках.'))) :
                  editor.removing ? T.t('Удалить запись и личную оценку из библиотеки?') :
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
                visible: editor.correcting && editor.hasOverride
                text: T.t('Вернуть автопоиск')
                onClicked: editor.applyMatch('')
            }
            UiButton {
                visible: !!editor.key && !editor.correcting
                ink: T.danger
                text: editor.removing ? T.t('Подтвердить удаление') : T.t('Удалить')
                onClicked: {
                    if (!editor.removing) {
                        editor.dismiss()
                        editor.removing = true
                    }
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
                enabled: editor.correcting ? !!editor.reference : !!field.text.trim()
                primary: true
                onClicked: editor.save()
            }
        }
    }
}
