import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: page
    property int tab: 0
    spacing: 16
    readonly property var sections: [
        [
            ['autoplay',T.t('Автопереход'),T.t('Следующая серия через 8 секунд после окончания текущей.')],
            ['resume',T.t('Продолжать с места остановки'),T.t('Если выключить, видео откроется с начала.')],
            ['rewind',T.t('Умное продолжение'),T.t('Вернуться на несколько секунд назад при открытии видео.')],
            ['tracks',T.t('Запоминать дорожки'),T.t('Выбор озвучки и субтитров для каждого сериала и фильма.')],
            ['custom',T.t('Свой стиль субтитров'),T.t('При отключении возвращается оформление mpv.')],
            ['levels',T.t('Нормализация звука'),T.t('Сглаживает перепады громкости. Ночной режим имеет приоритет.')],
            ['intro',T.t('Пропуск заставок'),T.t('Настройка скрипта Intro Skip при следующем запуске mpv.')]
        ],
        [
            ['autoScan',T.t('Автоматический поиск файлов'),T.t('Проверять папки во время работы. Можно пересканировать вручную.')],
            ['movie',T.t('Поддержка фильмов'),T.t('Сканировать папки фильмов и показывать их в библиотеке.')],
            ['recent',T.t('Недавно добавлено'),T.t('Запоминать даты добавления файлов и показывать раздел.')],
            ['online',T.t('Загружать данные TMDB'),T.t('Новые запросы описаний и постеров. Загруженные данные сохранятся.')],
            ['probe',T.t('Определять разрешение видео'),T.t('При фильтрации проверять файлы без меток через ffprobe.')],
            ['record',T.t('Записывать историю и статистику'),T.t('При отключении новые сеансы не записываются. Старые остаются.')],
            ['progress',T.t('Сохранять позицию в центре'),T.t('Отдельно от истории. Собственные файлы прогресса mpv не меняются.')]
        ],
        [
            ['continuePage',T.t('Продолжить просмотр'),T.t('Если скрыть раздел, приложение откроется в библиотеке.')],
            ['history',T.t('Раздел «История»'),T.t('Видимость раздела. Запись отключается во вкладке «Данные».')],
            ['stats',T.t('Раздел «Статистика»'),T.t('Календарь, итоги и рейтинг по времени просмотра.')],
            ['storage',T.t('Хранилище'),T.t('Размеры файлов и распределение места в библиотеке.')],
            ['filters',T.t('Фильтры'),T.t('При скрытии активные условия сбрасываются.')],
            ['collections',T.t('Коллекции'),T.t('Скрыть или вернуть подборки без потери их состава.')],
            ['marks',T.t('Ручные отметки'),T.t('Кнопки изменения прогресса фильма, сериала, сезона и серии.')],
            ['series',T.t('Раздел «Сериалы»'),T.t('Сериалы останутся во всей библиотеке.')],
            ['anime',T.t('Раздел «Аниме»'),T.t('Аниме останется во всей библиотеке.')],
            ['shortcuts',T.t('Быстрые настройки плеера'),T.t('Автопереход, стиль, отмотка и нормализация останутся в настройках.')],
            ['night',T.t('Кнопка «Ночной режим»'),T.t('Только видимость кнопки. Горячие клавиши mpv не меняются.')],
            ['blur',T.t('Кнопка «Блюр»'),T.t('Показывать управление размытием в плеере.')],
            ['sleep',T.t('Кнопка таймера сна'),T.t('Скрытие кнопки не отменяет запущенный таймер.')]
        ]
    ]
    Subtitles { id: editor }
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        UiIcon { glyph: 'language'; color: T.accent }
        Text {
            text: T.t('Язык приложения')
            color: T.ink
            font.family: T.family
            font.pixelSize: 16
            font.weight: Font.DemiBold
            Layout.fillWidth: true
        }
        Repeater {
            model: [{ code: 'ru', name: 'Русский' }, { code: 'en', name: 'English' }]
            UiButton {
                required property var modelData
                objectName: 'language-' + modelData.code
                text: modelData.name
                checked: app.languageId === modelData.code
                implicitWidth: 112
                implicitHeight: 36
                Accessible.role: Accessible.RadioButton
                Accessible.checked: checked
                onClicked: app.setLanguage(modelData.code)
            }
        }
    }
    RowLayout {
        spacing: 8
        Repeater {
            model: [T.t('Воспроизведение'),T.t('Данные'),T.t('Интерфейс'),T.t('Оформление')]
            UiButton {
                required property int index
                required property string modelData
                text: modelData; checked: page.tab === index
                onClicked: page.tab = index
            }
        }
        Item { Layout.fillWidth: true }
        UiButton { visible: page.tab === 0; glyph: 'subtitles'; text: T.t('Стиль субтитров'); onClicked: editor.open() }
    }
    ThemePicker {
        visible: page.tab === 3
        Layout.fillWidth: true
        Layout.fillHeight: true
    }
    ListView {
        id: list
        visible: page.tab !== 3
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true
        model: page.sections[page.tab] || []
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}
        bottomMargin: 20; spacing: 3
        onModelChanged: positionViewAtBeginning()
        delegate: Button {
            id: row
            required property var modelData
            readonly property string key: modelData[0]
            readonly property bool on: key === 'autoplay' ? app.autoplay :
                key === 'rewind' ? app.rewindSeconds > 0 : !!app.features[key]
            width: list.width - 12; height: Math.max(72, contentItem.implicitHeight + 20)
            padding: 0; hoverEnabled: true
            enabled: key !== 'rewind' || app.features.resume
            opacity: enabled ? 1 : .45
            Accessible.name: modelData[1]
            Accessible.role: Accessible.CheckBox
            Accessible.checked: on
            onClicked: {
                if (key === 'autoplay') app.setAutoplay(!on)
                else if (key === 'rewind') app.setRewind(on ? 0 : 7)
                else app.setFeature(key, !on)
            }
            background: Rectangle {
                radius: T.radius; color: row.hovered ? T.hover : T.panel
                border.color: row.visualFocus ? T.accent : T.raised
            }
            contentItem: RowLayout {
                spacing: 14
                ColumnLayout {
                    Layout.leftMargin: 20; Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 4
                    Text { text: row.modelData[1]; color: T.ink; font.family: T.family; font.pixelSize: 16; font.weight: Font.DemiBold }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: row.modelData[2]; color: T.muted; font.family: T.family; font.pixelSize: 14
                    }
                }
                Row {
                    visible: row.key === 'rewind'
                    spacing: 3
                    Repeater {
                        model: row.key === 'rewind' ? [5,7,10,15] : []
                        UiButton {
                            required property int modelData
                            implicitWidth: 60; implicitHeight: 34; text: modelData + T.t(' с')
                            checked: app.rewindSeconds === modelData
                            onClicked: app.setRewind(modelData)
                        }
                    }
                }
                Rectangle {
                    Layout.rightMargin: 22
                    width: 49; height: 28; radius: 14
                    color: row.on ? T.accent : T.raisedHover
                    Rectangle {
                        width: 20; height: 20; radius: 10
                        y: 4; x: row.on ? 25 : 4
                        color: T.panel
                    }
                }
            }
        }
    }
}
