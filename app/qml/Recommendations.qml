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
    property bool editing: false
    property bool confirming: false
    property bool welcomePending: false
    LibraryEntry { id: entry }
    onOpened: {
        api.load()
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
        function onResultsChanged() { results.positionViewAtBeginning() }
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
            UiButton {
                text: root.editing ? T.t('К подборке') : T.t('Мои вкусы')
                glyph: root.editing ? 'arrow_back' : 'tune'
                enabled: root.idle
                onClicked: {
                    root.editing = !root.editing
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
                case '': return ''
                case 'limit': return T.t('Лимит ChatGPT исчерпан. Проверьте настройки использования.')
                case 'auth': return T.t('Войдите снова и разрешите использовать план ChatGPT.')
                case 'cancel': return T.t('Вход отменён.')
                case 'browser': return T.t('Не удалось открыть браузер.')
                case 'timeout': return T.t('Время входа истекло. Попробуйте снова.')
                case 'network': return T.t('Проверьте соединение и повторите попытку.')
                case 'storage': return T.t('Не удалось прочитать или сохранить локальный профиль.')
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
            spacing: 18
            Copy { text: T.t('Профиль хранится на этом компьютере. В подборках учитываются заметки, 5 последних успешных запросов и до 60 оценок.') }
            Field {
                id: notes
                maximumLength: 1000
                placeholderText: T.t('Что вам нравится и чего стоит избегать?')
                onAccepted: save.click()
            }
            RowLayout {
                Copy {
                    text: T.t('Запросов') + '  ' + root.stateData.count + '     ·     ' +
                          T.t('Оценок') + '  ' + Object.keys(root.stateData.votes).length
                }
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
            Item { Layout.fillHeight: true }
        }
        ColumnLayout {
            visible: !root.editing
            Layout.fillHeight: true
            spacing: 10
            RowLayout {
                spacing: 10
                Field {
                    id: prompt
                    objectName: 'recommendation-prompt'
                    maximumLength: 1500
                    placeholderText: T.t('Что хочется посмотреть сегодня?')
                    enabled: root.idle
                    onAccepted: if (ask.enabled && ask.visible) ask.click()
                }
                UiButton {
                    id: ask
                    visible: root.stateData.signed && root.stateData.error !== 'auth' && root.stateData.busy !== 'login'
                    text: root.stateData.busy === 'ask' ? T.t('Подбираем варианты…') : T.t('Подобрать')
                    primary: true
                    spinning: root.stateData.busy === 'ask'
                    glyph: spinning ? 'autorenew' : 'auto_awesome'
                    enabled: root.idle && prompt.text.trim() !== ''
                    onClicked: root.api.ask(prompt.text, history.checked)
                }
            }
            CheckBox {
                id: history
                text: T.t('Учитывать историю просмотров')
                checked: root.stateData.includeHistory
                onToggled: root.api.setHistory(checked)
                enabled: root.idle
                font.family: T.family
            }
            Copy { text: history.checked ? T.t('В ChatGPT отправятся запрос, профиль вкусов, до 80 названий из истории, 100 записей без файла и 150 личных оценок.') : T.t('В ChatGPT отправятся только запрос и профиль вкусов.') }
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
                        text: ask.spinning ? T.t('Подбираем варианты…') : T.t('Пять рекомендаций для вас')
                        color: T.ink
                        font.bold: true
                        font.pixelSize: 21
                        horizontalAlignment: Text.AlignHCenter
                    }
                    Copy { text: T.t('Опишите настроение, жанр или любимый фильм. Здесь появятся фильмы, сериалы и аниме с объяснением выбора.'); horizontalAlignment: Text.AlignHCenter }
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
                delegate: Rectangle {
                    id: card
                    required property var modelData
                    required property int index
                    width: results.width - 16
                    height: Math.max(168, info.implicitHeight) + 32
                    radius: T.radiusLg
                    color: T.panel
                    border.color: T.line
                    Poster {
                        x: 16
                        y: 16
                        width: 112
                        height: 168
                        hue: card.index
                        path: card.modelData.poster
                        title: card.modelData.title
                        imageRadius: T.radius
                    }
                    ColumnLayout {
                        id: info
                        x: 146
                        y: 16
                        width: parent.width - x - 16
                        spacing: 6
                        Copy {
                            text: card.modelData.title
                            color: T.ink
                            font.bold: true
                            font.pixelSize: 20
                        }
                        Copy {
                            text: (card.modelData.kind === 'movie' ? T.t('Фильм') :
                                   card.modelData.kind === 'anime' ? T.t('Аниме') : T.t('Сериал')) +
                                  '  ·  ' + card.modelData.year + '     ' + card.modelData.rating
                            font.weight: Font.Bold
                        }
                        Copy { text: card.modelData.synopsis; color: T.ink2 }
                        Copy { text: card.modelData.why; color: T.ink; font.weight: Font.DemiBold }
                        RowLayout {
                            UiButton {
                                glyph: 'thumb_up'
                                text: T.t('Больше похожего')
                                checked: root.stateData.votes[card.modelData.key] === 1
                                onClicked: root.api.rate(card.index, 1)
                            }
                            UiButton {
                                glyph: 'thumb_down'
                                text: T.t('Не для меня')
                                checked: root.stateData.votes[card.modelData.key] === -1
                                onClicked: root.api.rate(card.index, -1)
                            }
                            Item { Layout.fillWidth: true }
                            UiButton {
                                objectName: 'entry-pick-' + card.index
                                glyph: 'add'
                                text: T.t('В библиотеку')
                                onClicked: entry.begin(card.modelData.kind, card.modelData.title)
                            }
                            UiButton {
                                visible: !!card.modelData.url
                                text: 'TMDB'
                                glyph: 'open_in_new'
                                flatStyle: true
                                onClicked: Qt.openUrlExternally(card.modelData.url)
                            }
                        }
                    }
                }
            }
        }
    }
}
