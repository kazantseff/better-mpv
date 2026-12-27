import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: root
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(940, parent.width - 64)
    height: Math.min(790, parent.height - 48)
    modal: true
    focus: true
    padding: 24
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { radius: T.radiusXl; color: T.bg; border.color: T.line }
    readonly property var api: app.recommendations
    readonly property var stateData: api.state
    readonly property bool idle: stateData.busy === ''
    readonly property bool followingUp: !!api.lastPrompt
    function openFor(page) {
        if (api.setCategory(page)) {
            prompt.clear()
            editing = false
        }
        open()
    }
    function review(text) {
        if (!api.setCategory('')) api.newConversation()
        editing = false
        prompt.text = text
        prompt.cursorPosition = 0
        open()
    }
    property bool editing: false
    property bool showRatings: false
    property bool confirming: false
    property bool welcomePending: false
    LibraryEntry { id: entry }
    onOpened: {
        api.load()
        api.refreshModels()
        if (welcomePending) welcome.open()
        else if (!editing) prompt.forceActiveFocus()
    }

    component Copy: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: T.muted
        font.family: T.family
        font.pixelSize: 14
    }
    component Field: TextField {
        Layout.fillWidth: true
        Layout.preferredHeight: 48
        leftPadding: 14
        rightPadding: 14
        color: T.ink
        font.family: T.family
        font.pixelSize: 15
        placeholderTextColor: T.muted
        background: Rectangle {
            color: T.panel
            radius: T.radius
            border.color: parent.activeFocus ? T.accent : T.line
        }
    }

    Connections {
        target: root.api
        function onWelcome() {
            root.welcomePending = true
            if (root.visible) welcome.open()
        }
        function onResultsChanged() {
            results.positionViewAtBeginning()
            if (root.api.lastPrompt) {
                prompt.clear()
                if (root.visible && !root.editing) prompt.forceActiveFocus()
            }
        }
        function onPreviewReady(data) {
            if (!root.visible || !root.editing) return
            previewText.text = data
            previewText.cursorPosition = 0
            preview.open()
        }
    }
    Popup {
        id: past
        property int requestIndex: -1
        anchors.centerIn: parent
        width: root.availableWidth
        height: root.availableHeight
        padding: 16
        modal: true
        focus: true
        function showRequest(index) {
            requestIndex = index
            pastList.model = root.stateData.requestPicks[index]
            pastList.positionViewAtBeginning()
            open()
        }
        onClosed: pastList.model = null
        background: Rectangle { color: T.bg; radius: T.radiusLg; border.color: T.line }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                IconButton { glyph: 'arrow_back'; hint: T.t('Назад'); onClicked: past.close() }
                Copy {
                    text: root.stateData.requests[past.requestIndex] || ''
                    color: T.ink
                    font.pixelSize: 18
                    font.bold: true
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
                UiButton {
                    visible: root.stateData.signed && (!root.api.category ||
                             !!root.stateData.requestPicks[past.requestIndex]?.every(p => p.kind === root.api.category))
                    enabled: root.idle
                    text: T.t('Продолжить подборку')
                    glyph: 'chat'
                    onClicked: {
                        root.api.continueRequest(past.requestIndex)
                        past.close()
                        root.editing = false
                        prompt.forceActiveFocus()
                    }
                }
            }
            ListView {
                id: pastList
                objectName: 'past-recommendations'
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 10
                ScrollBar.vertical: ScrollBar {}
                delegate: PickCard {
                    width: pastList.width - 16
                    requestIndex: past.requestIndex
                    onAddRequested: entry.beginPick(pick)
                }
            }
        }
    }
    Popup {
        id: preview
        anchors.centerIn: parent
        width: root.availableWidth
        height: root.availableHeight
        padding: 20
        modal: true
        focus: true
        onClosed: previewText.clear()
        background: Rectangle { color: T.panel; radius: T.radiusLg; border.color: T.line }
        contentItem: ColumnLayout {
            RowLayout {
                Copy { text: T.t('Данные для ChatGPT'); color: T.ink; font.bold: true; font.pixelSize: 20 }
                IconButton { glyph: 'close'; hint: T.t('Закрыть'); onClicked: preview.close() }
            }
            Copy { text: T.t('Текущий запрос и сохранённый профиль. При просмотре ничего не отправляется.') }
            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TextArea {
                    id: previewText
                    objectName: 'taste-preview'
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.PlainText
                    color: T.ink
                    font.pixelSize: 15
                    background: Rectangle { color: T.bg; radius: T.radius }
                }
            }
        }
    }
    Popup {
        id: welcome
        anchors.centerIn: parent
        width: 460
        height: 190
        padding: 22
        modal: true
        focus: true
        background: Rectangle { color: T.panel; radius: T.radiusLg; border.color: T.line }
        onClosed: root.welcomePending = false
        contentItem: ColumnLayout {
            Copy { text: T.t('Используется план ChatGPT'); color: T.ink; font.bold: true; font.pixelSize: 20 }
            Copy { text: T.t('Лимиты и кредиты можно проверить в настройках ChatGPT.') }
            UiButton { text: T.t('Понятно'); primary: true; onClicked: welcome.close() }
        }
    }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            spacing: 10
            Copy {
                text: root.editing ? T.t('Мои вкусы') : T.t('Что посмотреть?')
                font.family: T.display
                font.pixelSize: 30
                font.bold: true
                color: T.ink
            }
            ComboBox {
                id: picker
                objectName: 'recommendation-model'
                visible: root.stateData.signed && !root.editing
                enabled: root.idle && count > 0
                Layout.preferredWidth: 250
                Layout.preferredHeight: 44
                Accessible.name: T.t('Модель ChatGPT')
                model: root.stateData.modelNames
                currentIndex: root.stateData.modelIndex
                displayText: root.stateData.busy === 'models' ? T.t('Загрузка моделей…') :
                             currentIndex < 0 ? T.t('Выберите модель') : currentText
                onActivated: index => root.api.chooseModel(index)
                ToolTip.visible: hovered && currentIndex >= 0
                ToolTip.text: currentText
            }
            IconButton {
                visible: picker.visible
                enabled: root.idle
                glyph: 'refresh'
                hint: T.t('Обновить список моделей')
                onClicked: root.api.refreshModels()
            }
            UiButton {
                text: root.editing ? T.t('К подборке') : T.t('Мои вкусы')
                glyph: root.editing ? 'arrow_back' : 'tune'
                enabled: root.idle
                onClicked: {
                    root.editing = !root.editing
                    root.showRatings = !root.stateData.count && root.stateData.feedback.length > 0
                    root.confirming = false
                    notes.text = root.stateData.notes
                }
            }
            IconButton { glyph: 'close'; hint: T.t('Закрыть'); onClicked: root.close() }
        }
        RowLayout {
            visible: root.stateData.signed
            Copy {
                text: T.t('Используется план ChatGPT') + '  ·  ' + root.stateData.email
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            UiButton {
                text: T.t('Управление лимитами')
                glyph: 'open_in_new'
                primary: root.stateData.error === 'limit'
                flatStyle: !primary
                onClicked: Qt.openUrlExternally('https://chatgpt.com/settings/usage')
            }
            UiButton {
                text: root.stateData.busy === 'logout' ? T.t('Выход…') : T.t('Выйти')
                enabled: root.idle
                onClicked: root.api.logout()
            }
        }
        Copy {
            visible: text !== ''
            color: T.danger
            text: {
                switch (root.stateData.error) {
                case '': return root.idle && root.stateData.signed && !root.stateData.modelReady ?
                               T.t('Сохранённая модель недоступна. Выберите другую.') : ''
                case 'unavailable': return T.t('Модель недоступна. Обновите список моделей.')
                case 'limit': return T.t('Лимит ChatGPT исчерпан. Проверьте настройки использования.')
                case 'auth': return T.t('Войдите снова и разрешите использовать план ChatGPT.')
                case 'cancel': return T.t('Вход отменён.')
                case 'browser': return T.t('Не удалось открыть браузер.')
                case 'timeout': return T.t('Время входа истекло. Попробуйте снова.')
                case 'network': return T.t('Проверьте соединение и повторите попытку.')
                case 'storage': return T.t('Не удалось прочитать или сохранить локальный профиль.')
                case 'changed': return T.t('История запросов изменилась. Проверьте подборку и повторите запрос.')
                case 'repeated': return T.t('Все варианты уже были в подборке. Попробуйте уточнить запрос.')
                case 'category': return T.t('Нет вариантов в этой категории. Попробуйте уточнить запрос.')
                case 'no_fresh': return T.t('Новых вариантов нет. Уже добавленные и повторные рекомендации скрыты. Уточните запрос.')
                case 'setup': return T.t('Запустите setup.bat для установки зависимостей.')
                case 'invalid':
                case 'incomplete': return T.t('Ответ прерван или имеет неверный формат. Попробуйте ещё раз.')
                case 'model': return T.t('Нет доступных моделей для этого плана.')
                case 'busy': return T.t('В другом окне уже выполняется запрос.')
                case 'revoke': return T.t('Вы вышли на этом устройстве. Проверьте отключение приложения в настройках ChatGPT.')
                default: return T.t('Запрос не выполнен. Проверьте доступ к ChatGPT и повторите попытку.') +
                                (root.stateData.http ? '  HTTP ' + root.stateData.http : '')
                }
            }
        }
        ColumnLayout {
            Layout.fillHeight: true
            visible: root.editing
            spacing: 12
            Copy { text: T.t('Профиль хранится на этом компьютере. В подборках учитываются заметки, 5 последних успешных запросов и до 60 оценок.') }
            Field {
                id: notes
                maximumLength: 1000
                placeholderText: T.t('Что вам нравится и чего стоит избегать?')
                onAccepted: save.click()
            }
            RowLayout {
                UiButton {
                    objectName: 'taste-requests'
                    text: T.t('Запросы') + '  ' + root.stateData.count
                    checked: !root.showRatings
                    onClicked: root.showRatings = false
                }
                UiButton {
                    objectName: 'taste-ratings'
                    text: T.t('Оценки') + '  ' + root.stateData.feedback.length
                    checked: root.showRatings
                    onClicked: root.showRatings = true
                }
                Item { Layout.fillWidth: true }
                UiButton {
                    text: T.t('Данные для ChatGPT')
                    enabled: root.idle
                    spinning: root.stateData.busy === 'preview'
                    onClicked: root.api.preview(prompt.text, history.checked)
                }
            }
            ListView {
                id: details
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 6
                enabled: root.idle
                model: (root.showRatings ? root.stateData.feedback : root.stateData.requests).slice().reverse()
                ScrollBar.vertical: ScrollBar {}
                Copy {
                    anchors.centerIn: parent
                    visible: !details.count
                    text: root.showRatings ? T.t('Вы ещё не оценивали рекомендации.') : T.t('Сохранённых запросов пока нет.')
                }
                delegate: Rectangle {
                    id: row
                    required property var modelData
                    required property int index
                    readonly property bool rating: typeof modelData !== 'string'
                    readonly property int requestIndex: root.stateData.count - 1 - index
                    readonly property bool hasPicks: !rating && !!root.stateData.requestPicks[requestIndex]?.length
                    width: details.width - 14
                    height: controls.implicitHeight + 16
                    color: T.panel
                    radius: T.radius
                    RowLayout {
                        id: controls
                        anchors.verticalCenter: parent.verticalCenter
                        x: 14
                        width: parent.width - 24
                        Copy {
                            visible: row.rating
                            color: T.ink
                            font.pixelSize: 15
                            text: row.rating ? row.modelData.title + ' (' + row.modelData.year + ')' : ''
                        }
                        Button {
                            id: openRequest
                            objectName: 'taste-request-' + row.index
                            Layout.fillWidth: true
                            visible: !row.rating
                            enabled: row.hasPicks
                            hoverEnabled: true
                            padding: 4
                            text: row.rating ? '' : row.modelData
                            background: Rectangle {
                                radius: T.radius
                                color: openRequest.hovered || openRequest.visualFocus ? T.hover : T.transparent
                            }
                            contentItem: RowLayout {
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Copy { text: openRequest.text; color: T.ink; font.pixelSize: 15 }
                                    Copy { visible: !row.hasPicks; text: T.t('Для этого запроса рекомендации не сохранились.') }
                                }
                                UiIcon { visible: row.hasPicks; glyph: 'chevron_right'; color: T.muted }
                            }
                            onClicked: past.showRequest(row.requestIndex)
                        }
                        UiButton {
                            visible: row.rating
                            glyph: 'thumb_up'
                            text: T.t('Больше похожего')
                            checked: row.rating && row.modelData.vote === 1
                            onClicked: root.api.changeFeedback(row.modelData.key, 1)
                        }
                        UiButton {
                            visible: row.rating
                            glyph: 'thumb_down'
                            text: T.t('Не для меня')
                            checked: row.rating && row.modelData.vote === -1
                            onClicked: root.api.changeFeedback(row.modelData.key, -1)
                        }
                        IconButton {
                            objectName: 'taste-remove-' + row.index
                            glyph: 'delete_outline'
                            hint: T.t('Удалить')
                            ink: T.danger
                            onClicked: {
                                if (row.rating) root.api.changeFeedback(row.modelData.key, 0)
                                else root.api.removeRequest(row.requestIndex)
                            }
                        }
                    }
                }
            }
            RowLayout {
                enabled: root.idle
                Copy { text: T.t('Изменения запросов и оценок сохраняются сразу.') }
                UiButton {
                    text: root.confirming ? T.t('Подтвердить очистку') : T.t('Очистить профиль')
                    ink: T.danger
                    onClicked: {
                        if (root.confirming) {
                            root.api.resetTaste()
                            notes.text = root.stateData.notes
                        }
                        root.confirming = !root.confirming
                    }
                }
                UiButton {
                    id: save
                    text: T.t('Сохранить')
                    primary: true
                    onClicked: {
                        root.api.saveNotes(notes.text)
                        if (root.stateData.error !== 'storage') root.editing = false
                    }
                }
            }
        }
        ColumnLayout {
            visible: !root.editing
            Layout.fillHeight: true
            spacing: 10
            RowLayout {
                spacing: 10
                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.max(48, Math.min(108, prompt.contentHeight + 24))
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    background: Rectangle {
                        color: T.panel
                        radius: T.radius
                        border.color: prompt.activeFocus ? T.accent : T.line
                    }
                    TextArea {
                        id: prompt
                        objectName: 'recommendation-prompt'
                        padding: 12
                        rightPadding: 20
                        wrapMode: TextEdit.Wrap
                        textFormat: TextEdit.PlainText
                        font.family: T.family
                        font.pixelSize: 15
                        color: T.ink
                        placeholderTextColor: T.muted
                        placeholderText: root.followingUp ? T.t('Уточните настроение или укажите номер варианта') :
                                                           T.t('Что хочется посмотреть сегодня?')
                        enabled: root.idle || root.stateData.busy === 'models'
                        onTextChanged: if (length > 1500) remove(1500, length)
                        Keys.onReturnPressed: if (ask.enabled && ask.visible) ask.click()
                        Keys.onEnterPressed: if (ask.enabled && ask.visible) ask.click()
                        background: null
                    }
                }
                UiButton {
                    id: ask
                    visible: root.stateData.signed && root.stateData.error !== 'auth' && root.stateData.busy !== 'login'
                    text: root.stateData.busy === 'ask' ? T.t('Подбираем варианты…') :
                          root.followingUp ? T.t('Уточнить') : T.t('Подобрать')
                    primary: true
                    spinning: root.stateData.busy === 'ask'
                    glyph: spinning ? 'autorenew' : 'auto_awesome'
                    enabled: root.idle && root.stateData.modelReady && prompt.text.trim() !== ''
                    onClicked: root.api.ask(prompt.text, history.checked)
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                CheckBox {
                    id: history
                    text: T.t('Учитывать историю просмотров')
                    checked: root.stateData.includeHistory
                    onToggled: root.api.setHistory(checked)
                    enabled: root.idle
                    font.family: T.family
                }
                Text {
                    objectName: 'recommendation-category'
                    visible: !!root.api.category
                    text: root.api.category === 'movie' ? T.t('Фильмы') :
                          root.api.category === 'series' ? T.t('Сериалы') : T.t('Аниме')
                    color: T.accent
                    font.family: T.family
                    font.pixelSize: 14
                    font.bold: true
                }
                Copy {
                    text: root.api.lastPrompt
                    color: T.ink2
                    maximumLineCount: 1
                    elide: Text.ElideRight
                    Layout.minimumWidth: 0
                }
                UiButton {
                    visible: root.followingUp
                    text: T.t('Новая подборка')
                    flatStyle: true
                    glyph: 'add'
                    enabled: root.idle
                    onClicked: {
                        root.api.newConversation()
                        prompt.clear()
                        prompt.forceActiveFocus()
                    }
                }
            }
            Copy {
                text: (history.checked ? T.t('В ChatGPT отправятся запрос, профиль вкусов, до 80 названий из истории, 100 записей без файла и 150 личных оценок.') :
                                         T.t('В ChatGPT отправятся запрос и профиль вкусов.')) +
                      (root.followingUp ? ' ' + T.t('Уточнения также отправляют предыдущие варианты этой подборки.') : '')
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: T.line }
            ColumnLayout {
                visible: !root.stateData.signed || root.stateData.error === 'auth' || root.stateData.busy === 'login'
                Layout.fillHeight: true
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 510
                spacing: 15
                Item { Layout.fillHeight: true }
                UiIcon { glyph: 'auto_awesome'; color: T.accent; size: 40; Layout.alignment: Qt.AlignHCenter }
                Copy {
                    text: root.stateData.busy === 'login' ? T.t('Завершите вход в браузере') : T.t('Войдите через браузер. Запросы расходуют лимит вашего плана ChatGPT или кредиты. Переписка в ChatGPT недоступна приложению.')
                    horizontalAlignment: Text.AlignHCenter
                    Layout.alignment: Qt.AlignHCenter
                }
                ComboBox {
                    id: accounts
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: 350
                    visible: root.idle && !root.stateData.signed && root.stateData.accounts.length > 0
                    model: root.stateData.accounts.concat([T.t('Другой аккаунт ChatGPT')])
                }
                UiButton {
                    Layout.alignment: Qt.AlignHCenter
                    text: root.idle ? (root.stateData.signed ? T.t('Войти снова') : T.t('Продолжить с ChatGPT')) : T.t('Отмена')
                    primary: true
                    onClicked: root.idle ? root.api.login(accounts.currentIndex) : root.api.stopLogin()
                }
                Item { Layout.fillHeight: true }
            }
            Item {
                visible: root.stateData.signed && !results.count && ask.visible
                Layout.fillHeight: true
                Layout.fillWidth: true
                ColumnLayout {
                    anchors.centerIn: parent
                    width: Math.min(475, parent.width)
                    spacing: 10
                    UiIcon { glyph: 'auto_awesome'; color: T.accent; size: 40; Layout.alignment: Qt.AlignHCenter }
                    Copy {
                        text: ask.spinning ? T.t('Подбираем варианты…') : T.t('Рекомендации для вас')
                        color: T.ink
                        font.bold: true
                        font.pixelSize: 21
                        horizontalAlignment: Text.AlignHCenter
                    }
                    Copy { text: T.t('Опишите настроение, жанр или любимую историю. Для каждого варианта мы объясним выбор.'); horizontalAlignment: Text.AlignHCenter }
                }
            }
            ListView {
                id: results
                objectName: 'recommendation-results'
                visible: count > 0 && ask.visible
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 10
                model: root.api.results
                ScrollBar.vertical: ScrollBar {}
                delegate: PickCard {
                    width: results.width - 16
                    onAddRequested: entry.beginPick(pick)
                }
            }
        }
    }
}
