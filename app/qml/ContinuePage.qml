import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    signal foldersRequested()

    readonly property bool hasShows: app.counts.continue > 0
    readonly property int otherCount: Math.max(0, app.counts.continue - 1)
    property int revision: 0
    Connections {
        target: app
        function onContinueShowsChanged() { page.revision++ }
    }
    function cardAt(index, revision) { return app.continueCard(index) }
    property int offset: 0
    onOtherCountChanged: offset = Math.min(offset, Math.max(0, otherCount - 3))

    spacing: 0

    // Ошибка загрузки библиотеки
    EmptyState {
        visible: !app.loading && app.libraryError.length > 0 && !page.hasShows
        Layout.fillWidth: true
        iconName: 'error_outline'
        title: T.t('Не удалось загрузить библиотеку')
        text: app.libraryError
        hint: T.t('Проверьте пути в разделе «Папки библиотеки».')
        actions: [{ label: T.t('Повторить'), glyph: 'refresh', primary: true, action: 'retry' }]
        onActionTriggered: function (action) { if (action === 'retry') app.manualRefresh() }
    }

    // Пустое состояние
    EmptyState {
        visible: !app.loading && app.libraryError.length === 0 && !page.hasShows
        Layout.fillWidth: true
        iconName: 'history'
        title: app.counts.all > 0 ? T.t('Пока нечего продолжить') : T.t('Библиотека пуста')
        text: app.counts.all > 0
              ? T.t('Запустите видео из библиотеки или откройте файл в mpv — прогресс появится здесь автоматически.')
              : T.t('Проверьте папки с видео. Когда начнёте просмотр, здесь появится кнопка «Продолжить».')
        actions: [
            { label: T.t('Открыть библиотеку'), glyph: 'video_library', primary: app.counts.all > 0, action: 'library' },
            { label: T.t('Выбрать папки'), glyph: 'folder_open', primary: !app.counts.all, action: 'folders' }
        ]
        onActionTriggered: function (action) {
            if (action === 'library') app.navigate('library')
            else if (action === 'folders') page.foldersRequested()
        }
    }

    // Hero последнего сериала
    HeroBanner {
        visible: page.hasShows
        Layout.fillWidth: true
        show: app.latestCard
    }

    // Остальные начатые сериалы (карусель по три карточки)
    ColumnLayout {
        visible: page.otherCount > 0
        Layout.fillWidth: true
        Layout.topMargin: 24
        spacing: 14

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Text {
                Layout.fillWidth: true
                text: T.t('Ещё смотрите')
                color: T.ink
                font.family: T.display
                font.capitalization: Font.AllUppercase
                font.pixelSize: 26
                font.weight: Font.Bold
                font.letterSpacing: -0.4
            }
            IconButton {
                visible: page.otherCount > 3
                glyph: 'chevron_left'
                hint: T.t('Назад')
                flatStyle: true
                enabled: page.offset > 0
                onClicked: page.offset = Math.max(0, page.offset - 1)
            }
            IconButton {
                visible: page.otherCount > 3
                glyph: 'chevron_right'
                hint: T.t('Далее')
                flatStyle: true
                enabled: page.offset + 3 < page.otherCount
                onClicked: page.offset = page.offset + 1
            }
        }

        Row {
            id: cardsRow
            Layout.fillWidth: true
            spacing: 18

            Repeater {
                model: Math.min(3, page.otherCount)
                ResumeCard {
                    required property int index
                    show: page.cardAt(page.offset + 1 + index, page.revision)
                    // Три карточки в ряд; на широких окнах ширина ограничена сверху.
                    width: Math.max(220, (page.width - 36) / 3)
                }
            }
        }
    }
}
