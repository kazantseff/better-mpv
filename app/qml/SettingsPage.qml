import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: page
    property int tab: 0
    spacing: 16
    readonly property var sections: [
        [
            ['autoplay','Автопереход','Следующая серия через 8 секунд после окончания текущей.'],
            ['resume','Продолжать с места остановки','Если выключить, видео откроется с начала.'],
            ['rewind','Умное продолжение','Вернуться на несколько секунд назад при открытии видео.'],
            ['tracks','Запоминать дорожки','Выбор озвучки и субтитров для каждого сериала и фильма.'],
            ['custom','Свой стиль субтитров','При отключении возвращается оформление mpv.'],
            ['levels','Нормализация звука','Сглаживает перепады громкости. Ночной режим имеет приоритет.'],
            ['intro','Пропуск заставок','Настройка скрипта Intro Skip при следующем запуске mpv.']
        ],
        [
            ['autoScan','Автоматический поиск файлов','Проверять папки во время работы. Можно пересканировать вручную.'],
            ['movie','Поддержка фильмов','Сканировать папки фильмов и показывать их в библиотеке.'],
            ['recent','Недавно добавлено','Запоминать даты добавления файлов и показывать раздел.'],
            ['online','Загружать данные TMDB','Новые запросы описаний и постеров. Загруженные данные сохранятся.'],
            ['probe','Определять разрешение видео','При фильтрации проверять файлы без меток через ffprobe.'],
            ['record','Записывать историю и статистику','При отключении новые сеансы не записываются. Старые остаются.'],
            ['progress','Сохранять позицию в центре','Отдельно от истории. Собственные файлы прогресса mpv не меняются.']
        ],
        [
            ['continuePage','Продолжить просмотр','Если скрыть раздел, приложение откроется в библиотеке.'],
            ['history','Раздел «История»','Видимость раздела. Запись отключается во вкладке «Данные».'],
            ['stats','Раздел «Статистика»','Календарь, итоги и рейтинг по времени просмотра.'],
            ['storage','Хранилище','Размеры файлов и распределение места в библиотеке.'],
            ['filters','Фильтры','При скрытии активные условия сбрасываются.'],
            ['collections','Коллекции','Скрыть или вернуть подборки без потери их состава.'],
            ['marks','Ручные отметки','Кнопки изменения прогресса фильма, сериала, сезона и серии.'],
            ['series','Раздел «Сериалы»','Сериалы останутся во всей библиотеке.'],
            ['anime','Раздел «Аниме»','Аниме останется во всей библиотеке.'],
            ['shortcuts','Быстрые настройки плеера','Автопереход, стиль, отмотка и нормализация останутся в настройках.'],
            ['night','Кнопка «Ночной режим»','Только видимость кнопки. Горячие клавиши mpv не меняются.'],
            ['blur','Кнопка «Блюр»','Показывать управление размытием в плеере.'],
            ['sleep','Кнопка таймера сна','Скрытие кнопки не отменяет запущенный таймер.']
        ]
    ]
    Subtitles { id: editor }
    RowLayout {
        spacing: 8
        Repeater {
            model: ['Воспроизведение','Данные','Интерфейс','Оформление']
            UiButton {
                required property int index
                required property string modelData
                text: modelData; checked: page.tab === index
                onClicked: page.tab = index
            }
        }
        Item { Layout.fillWidth: true }
        UiButton { visible: page.tab === 0; glyph: 'subtitles'; text: 'Стиль субтитров'; onClicked: editor.open() }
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
                            implicitWidth: 60; implicitHeight: 34; text: modelData + ' с'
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
