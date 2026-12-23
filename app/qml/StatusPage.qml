import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ListView {
    id: page

    readonly property var st: app.statusOverview
    readonly property var lib: st.library || ({})
    readonly property var meta: st.meta || ({})
    readonly property var intro: st.intro_skip || ({})
    readonly property var info: st.app || ({})
    readonly property var providers: st.providers || []
    readonly property int entryCount: intro.entriesCount || 0
    readonly property var roots: lib.roots || []

    readonly property var stats: [
        { label: T.t('Сериалы'), value: String(lib.seriesCount !== undefined ? lib.seriesCount : 0) },
        { label: T.t('Фильмы'), value: String(lib.movieCount || 0) },
        { label: T.t('Аниме'), value: String(lib.animeCount !== undefined ? lib.animeCount : 0) },
        { label: T.t('Серии'), value: String(lib.episodeCount !== undefined ? lib.episodeCount : 0) },
        { label: T.t('В Intro Skip'), value: String(intro.entriesCount !== undefined ? intro.entriesCount : 0) }
    ]

    function toneColor(kind) {
        if (kind === 'ok') return T.green
        if (kind === 'warn') return T.accent
        if (kind === 'bad') return T.danger
        return T.muted
    }

    function checksSummary() {
        let anyChecked = false
        let allOk = true
        for (let i = 0; i < page.providers.length; i++) {
            if (page.providers[i].checked) anyChecked = true
            if (!page.providers[i].ok) allOk = false
        }
        if (!anyChecked) return T.t('API не проверен')
        let text = allOk ? T.t('Все API доступны') : T.t('Проверка завершена — есть замечания')
        if (page.st.checksCheckedText) text += ' · ' + page.st.checksCheckedText
        return text
    }

    function checksColor() {
        let anyChecked = false
        for (let i = 0; i < page.providers.length; i++) {
            if (page.providers[i].checked) anyChecked = true
        }
        if (!anyChecked) return T.muted
        return page.st.providersAllOk ? T.green : T.accent
    }

    function metaSummary() {
        let parts = []
        if (page.meta.metadataText) parts.push(String(page.meta.metadataText))
        if (page.meta.imagesText) parts.push(String(page.meta.imagesText))
        if (Number(page.meta.pending || 0) > 0) parts.push(T.t('ожидают: ') + String(page.meta.pendingText || page.meta.pending))
        return parts.join(' · ')
    }

    function appSummary() {
        let version = String(page.info.version || app.version || '')
        let engine = String(page.info.engine || 'PySide6 · Qt Quick')
        return 'v' + version + ' · ' + engine
    }

    clip: true
    reuseItems: true
    boundsBehavior: Flickable.StopAtBounds
    bottomMargin: 42
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded; width: 7 }
    model: entryCount
    // Небольшой запас строк без незавершённых делегатов при быстрой смене страниц.
    cacheBuffer: 0
    displayMarginBeginning: 64
    displayMarginEnd: displayMarginBeginning
    spacing: 14

    function entryAt(index, overview) { return app.introEntry(index) }

    header: ColumnLayout {
        width: page.width
        // ListView привязывает первую строку к экрану, когда шапка меняет высоту.
        // Сохраняем верхнюю границу, если пользователь ещё не прокрутил список.
        property real previousHeight: 0
        onHeightChanged: {
            if (!page.moving && (page.atYBeginning || page.contentY <= -previousHeight + 1))
                Qt.callLater(page.positionViewAtBeginning)
            previousHeight = height
        }
        spacing: 14
        // ================= 4 компактные карточки =================
        RowLayout {
            Layout.fillWidth: true
            spacing: 14

            Repeater {
                model: page.stats.length

                Rectangle {
                    required property int index
                    readonly property var modelData: page.stats[index] || ({})
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    implicitHeight: 105
                    border.color: T.line
                    radius: T.radiusLg
                    color: T.panel

                    Text {
                        textFormat: Text.PlainText
                        x: 18
                        y: 16
                        text: modelData.label
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Text {
                        textFormat: Text.PlainText
                        x: 18
                        y: 43
                        text: modelData.value
                        color: T.accent
                        font.family: T.display
                        font.pixelSize: 34
                        font.weight: Font.Bold
                        font.letterSpacing: -0.6
                    }
                }
            }
        }

        // ================= Действия и сводка API =================
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 2
            spacing: 12

            UiButton {
                spinning: app.checksBusy
                glyph: app.checksBusy ? 'autorenew' : 'cloud'
                text: app.checksBusy ? T.t('Проверяю…') : T.t('Проверить API')
                enabled: !app.checksBusy
                onClicked: app.checkApis()
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                text: page.checksSummary()
                color: page.checksColor()
                font.family: T.family
                font.pixelSize: 14
                font.weight: Font.DemiBold
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            UiButton {
                primary: true
                spinning: app.rescanBusy
                glyph: app.rescanBusy ? 'autorenew' : 'refresh'
                text: app.rescanBusy ? T.t('Сканирую…') : T.t('Пересканировать')
                enabled: !app.rescanBusy
                onClicked: app.rescan()
            }
        }

        // ================= Строки проверки API =================
        ColumnLayout {
            visible: page.providers.length > 0
            Layout.fillWidth: true
            spacing: 6

            Repeater {
                model: page.providers.length

                Rectangle {
                    required property int index
                    readonly property var modelData: page.providers[index] || ({})
                    Layout.fillWidth: true
                    implicitHeight: 50
                    radius: T.radius
                    color: T.panel

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 16
                        anchors.rightMargin: 12
                        spacing: 10

                        Rectangle {
                            Layout.preferredWidth: 8
                            Layout.preferredHeight: 8
                            Layout.alignment: Qt.AlignVCenter
                            radius: 4
                            color: page.toneColor(modelData.dot || '')
                        }
                        Text {
                            textFormat: Text.PlainText
                            Layout.preferredWidth: 104
                            Layout.alignment: Qt.AlignVCenter
                            text: modelData.name || ''
                            color: T.ink
                            font.family: T.family
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }
                        Text {
                            textFormat: Text.PlainText
                            Layout.fillWidth: true
                            Layout.alignment: Qt.AlignVCenter
                            text: modelData.detailText || ''
                            color: T.muted
                            font.family: T.family
                            font.pixelSize: 13
                            elide: Text.ElideRight
                            maximumLineCount: 1
                        }
                        Text {
                            textFormat: Text.PlainText
                            visible: (modelData.latencyText || '').length > 0
                            Layout.alignment: Qt.AlignVCenter
                            text: modelData.latencyText || ''
                            color: T.muted
                            font.family: T.family
                            font.pixelSize: 13
                        }
                        Tag {
                            Layout.alignment: Qt.AlignVCenter
                            Layout.maximumWidth: Math.min(240, page.width * 0.28)
                            text: modelData.label || ''
                            ink: page.toneColor(modelData.badgeClass || modelData.dot || '')
                        }
                    }
                }
            }
        }

        // ================= Кэш Intro Skip =================
        Text {
            textFormat: Text.PlainText
            Layout.fillWidth: true
            Layout.topMargin: 4
            text: T.t('Кэш Intro Skip')
            color: T.ink
            font.family: T.family
            font.pixelSize: 22
            font.weight: Font.Bold
            font.letterSpacing: -0.4
        }

        // Шапка таблицы
        Rectangle {
            visible: page.entryCount > 0
            Layout.fillWidth: true
            implicitHeight: 38
            radius: T.radius
            color: T.raised

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                spacing: 14

                Text { Layout.preferredWidth: 100; Layout.alignment: Qt.AlignVCenter; text: T.t('ИСТОЧНИК'); color: T.ink2; font.family: T.mono; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.1 }
                Text { Layout.preferredWidth: 76; Layout.alignment: Qt.AlignVCenter; text: T.t('ЭПИЗОД'); color: T.ink2; font.family: T.mono; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.1 }
                Text { Layout.preferredWidth: 104; Layout.alignment: Qt.AlignVCenter; text: T.t('СТАТУС'); color: T.ink2; font.family: T.mono; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.1 }
                Text { Layout.fillWidth: true; Layout.alignment: Qt.AlignVCenter; text: T.t('ИНТЕРВАЛЫ'); color: T.ink2; font.family: T.mono; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.1 }
                Text { Layout.preferredWidth: 96; Layout.alignment: Qt.AlignVCenter; horizontalAlignment: Text.AlignRight; text: T.t('ОБНОВЛЕНО'); color: T.ink2; font.family: T.mono; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 1.1 }
            }
        }
        Item { Layout.preferredHeight: 0 }
    }

    delegate: Rectangle {
        required property int index
        readonly property var modelData: page.entryAt(index, page.st)
        width: page.width
        implicitHeight: 43
        radius: T.radius
        color: T.panel

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 16
            spacing: 14

            Text {
                textFormat: Text.PlainText
                Layout.preferredWidth: 100
                Layout.alignment: Qt.AlignVCenter
                text: modelData.source || ''
                color: modelData.sourceIsAniSkip ? T.accent : T.info
                font.family: T.family
                font.pixelSize: 13
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Text {
                textFormat: Text.PlainText
                Layout.preferredWidth: 76
                Layout.alignment: Qt.AlignVCenter
                text: modelData.label || ''
                color: T.ink
                font.family: T.family
                font.pixelSize: 15
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Text {
                textFormat: Text.PlainText
                Layout.preferredWidth: 104
                Layout.alignment: Qt.AlignVCenter
                text: modelData.statusLabel || ''
                color: modelData.found ? T.green : T.muted
                font.family: T.family
                font.pixelSize: 13
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                text: modelData.intervalsText || '—'
                color: modelData.found ? T.ink2 : T.faint
                font.family: T.family
                font.pixelSize: 14
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            Text {
                textFormat: Text.PlainText
                Layout.preferredWidth: 96
                Layout.alignment: Qt.AlignVCenter
                horizontalAlignment: Text.AlignRight
                text: modelData.updatedText || '—'
                color: T.muted
                font.family: T.family
                font.pixelSize: 13
                elide: Text.ElideRight
            }
        }
    }

    footer: ColumnLayout {
        width: page.width
        spacing: 14
        Item { visible: page.entryCount > 0; Layout.preferredHeight: 0 }
        // Пустой кэш
        Rectangle {
            visible: page.entryCount === 0
            Layout.fillWidth: true
            implicitHeight: 72
            radius: T.radius
            color: T.panel

            Text {
                textFormat: Text.PlainText
                anchors.centerIn: parent
                width: parent.width - 40
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: T.t('Кэш пуст. Intro Skip заполнит его при первом просмотре серии с известным ID.')
                color: T.muted
                font.family: T.family
                font.pixelSize: 14
            }
        }

        // Кнопки очистки кэшей
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            UiButton {
                glyph: 'delete_outline'
                text: app.cacheBusy === 'intro_skip' ? T.t('Очищаю…') : T.t('Очистить Intro Skip')
                enabled: !app.cacheBusy && (!!page.intro.exists || Number(page.intro.entriesCount || 0) > 0)
                onClicked: app.clearCache('intro_skip')
            }
            UiButton {
                glyph: 'delete_outline'
                text: app.cacheBusy === 'posters' ? T.t('Очищаю…') : T.t('Очистить постеры')
                enabled: !app.cacheBusy && (Number(page.meta.metadataEntries || 0) > 0 || Number(page.meta.imageFiles || 0) > 0)
                onClicked: app.clearCache('posters')
            }
            Item { Layout.fillWidth: true }
            Text {
                textFormat: Text.PlainText
                Layout.alignment: Qt.AlignVCenter
                text: (page.intro.modeLabel || '').replace('auto', T.t('Автоматически')).replace('prompt', T.t('По запросу'))
                color: T.muted
                font.family: T.family
                font.pixelSize: 13
                elide: Text.ElideRight
            }
        }

        // ================= Хранилище и метаданные =================
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 4
            Text {
                Layout.fillWidth: true
                text: T.t('Хранилище и метаданные')
                color: T.ink
                font.family: T.family
                font.pixelSize: 22
                font.weight: Font.Bold
                font.letterSpacing: -0.4
            }
            UiButton {
                text: T.t('Изменить папки')
                glyph: 'folder_open'
                onClicked: page.Window.window.openLibraryFolders()
            }
        }

        Rectangle {
            Layout.fillWidth: true
            radius: T.radiusLg
            color: T.panel
            implicitHeight: infoCol.implicitHeight + 32

            ColumnLayout {
                id: infoCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                anchors.topMargin: 16
                spacing: 9

                // Папки библиотеки
                Repeater {
                    model: page.roots.length

                    RowLayout {
                        required property int index
                        readonly property var modelData: page.roots[index] || ({})
                        Layout.fillWidth: true
                        spacing: 8

                        UiIcon { glyph: 'folder'; size: 17; color: T.muted; Layout.alignment: Qt.AlignVCenter }
                        Text {
                            textFormat: Text.PlainText
                            Layout.fillWidth: true
                            Layout.alignment: Qt.AlignVCenter
                            text: modelData.path || ''
                            color: T.ink2
                            font.family: T.family
                            font.pixelSize: 14
                            elide: Text.ElideMiddle
                        }
                        Tag {
                            Layout.alignment: Qt.AlignVCenter
                            text: modelData.exists ? T.t('найдено') : T.t('нет папки')
                            ink: modelData.exists ? T.green : T.danger
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignVCenter
                        text: (page.lib.progressText || '').replace(T.t('источник: none'), T.t('история пуста')).replace('watch_progress', T.t('история просмотра')).replace('legacy', T.t('старая история'))
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                    Text {
                        textFormat: Text.PlainText
                        Layout.alignment: Qt.AlignVCenter
                        text: page.lib.scannedText || ''
                        color: T.faint
                        font.family: T.family
                        font.pixelSize: 12
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: T.raised }

                // TMDB
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    UiIcon { glyph: 'image'; size: 17; color: T.muted; Layout.alignment: Qt.AlignVCenter }
                    Text { Layout.alignment: Qt.AlignVCenter; text: 'TMDB'; color: T.ink; font.family: T.family; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.preferredWidth: 52 }
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignVCenter
                        text: page.metaSummary()
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                    Tag {
                        Layout.alignment: Qt.AlignVCenter
                        text: page.meta.tokenPresent ? T.t('токен найден') : T.t('нет токена')
                        ink: page.meta.tokenPresent ? T.green : T.accent
                    }
                }
                Text {
                    textFormat: Text.PlainText
                    Layout.fillWidth: true
                    text: page.meta.cacheDir || ''
                    color: T.faint
                    font.family: T.family
                    font.pixelSize: 12
                    elide: Text.ElideMiddle
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: T.raised }

                // Приложение
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    UiIcon { glyph: 'desktop_windows'; size: 17; color: T.muted; Layout.alignment: Qt.AlignVCenter }
                    Text {
                        textFormat: Text.PlainText
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignVCenter
                        text: page.appSummary()
                        color: T.ink2
                        font.family: T.family
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                    }
                    Text {
                        textFormat: Text.PlainText
                        Layout.alignment: Qt.AlignVCenter
                        text: (page.info.uptimeText || '') + ' · PID ' + String(page.info.pid || '')
                        color: T.muted
                        font.family: T.family
                        font.pixelSize: 13
                    }
                    Tag {
                        Layout.alignment: Qt.AlignVCenter
                        text: page.st.player ? ((page.st.player.label || T.t('mpv не запущен')).replace('idle', T.t('без файла'))) : T.t('mpv не запущен')
                        ink: page.st.player && page.st.player.ok ? T.green : T.muted
                    }
                }
                Text {
                    textFormat: Text.PlainText
                    Layout.fillWidth: true
                    text: T.t('Конфигурация mpv: ') + (page.info.configDir || '') + T.t('\nСостояние: ') + (page.info.stateDir || '')
                    color: T.faint
                    font.family: T.family
                    font.pixelSize: 12
                    lineHeight: 1.25
                    wrapMode: Text.WrapAnywhere
                }
            }
        }

        // ================= Примечание =================
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 2
            Layout.bottomMargin: 4
            spacing: 9

            UiIcon { glyph: 'info'; size: 18; color: T.info; Layout.alignment: Qt.AlignTop }
            Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: page.st.note || ''
                color: T.muted
                font.family: T.family
                font.pixelSize: 13
                lineHeight: 1.3
                wrapMode: Text.WrapAnywhere
            }
        }
    }
}
