import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

RowLayout {
    id: bar
    readonly property bool hasMissing: app.counts.missing[app.page] > 0
    spacing: 6
    component Facet: UiButton {
        id: facet
        visible: field === 'collection' ? app.features.collections : app.features.filters
        required property string field
        required property string caption
        required property var choices
        Layout.fillWidth: true
        Layout.minimumWidth: 68
        Layout.preferredWidth: field === 'collection' ? 164 : 122
        implicitHeight: 39
        checked: !!app.filters[field]
        rightPadding: bar.width >= 950 ? 20 : 0
        UiIcon {
            visible: facet.rightPadding > 0
            anchors.right: parent.right
            anchors.rightMargin: 9
            anchors.verticalCenter: parent.verticalCenter
            size: 16
            color: facet.checked ? T.accentInk : T.muted
            glyph: picker.opened ? 'expand_less' : 'expand_more'
        }
        text: app.filters[field] || caption
        onClicked: {
            if (field === 'collection' && !choices.length) groups.open()
            else picker.open()
        }
        Popup {
            id: picker
            y: facet.height + 5; width: 244; padding: 8
            margins: 10; focus: true
            height: Math.min(360, rows.contentHeight + 16)
            background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.raisedHover }
            contentItem: ListView {
                id: rows
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: [T.t('Все')].concat(facet.choices)
                ScrollBar.vertical: ScrollBar {}
                delegate: UiButton {
                    required property int index
                    required property string modelData
                    width: rows.width; height: 40
                    enabled: facet.choices.length > 0 || facet.checked
                    text: !enabled ? T.t('Нет данных TMDB') : index === 0 ? T.t('Сбросить') : modelData
                    flatStyle: true; alignStart: true
                    checked: index > 0 && app.filters[facet.field] === modelData
                    onClicked: {
                        app.setFilter(facet.field, index ? modelData : '')
                        picker.close()
                    }
                }
            }
        }
        ToolTip.visible: hovered
        ToolTip.delay: 700
        ToolTip.text: field === 'quality' ? (app.canProbe ? T.t('По названиям файлов и папок, иначе по первой серии') : T.t('По названиям файлов и папок'))
            : field === 'genre' || field === 'year' || field === 'rating' ? T.t('По данным TMDB') : text
    }
    Facet { field: 'status'; caption: T.t('Просмотр'); choices: [T.t('Не начато'),T.t('В процессе'),T.t('Просмотрено')] }
    Facet { field: 'genre'; caption: T.t('Жанр'); choices: app.facets.genre || [] }
    Facet { field: 'year'; caption: T.t('Год'); choices: app.facets.year || [] }
    Facet { field: 'rating'; caption: T.t('Рейтинг'); choices: ['5+','6+','7+','8+','9+'] }
    Facet { field: 'quality'; spinning: app.probing; glyph: spinning ? 'autorenew' : ''; caption: T.t('Качество'); choices: ['2160p','1440p','1080p','720p','576p','480p'] }
    Facet { field: 'collection'; caption: T.t('Коллекция'); choices: Object.keys(app.collections).sort() }
    IconButton { visible: app.features.collections; glyph: 'collections_bookmark'; hint: T.t('Управление коллекциями'); onClicked: groups.open() }
    Collections { id: groups }
    IconButton {
        visible: app.features.filters || app.features.collections
        glyph: 'close'; hint: T.t('Сбросить фильтры'); flatStyle: true
        enabled: Object.keys(app.filters).length > 0
        onClicked: app.setFilter('', '')
    }
    UiButton {
        visible: bar.hasMissing
        objectName: 'clear-missing'
        text: app.page === 'movie' ? T.t('Убрать все отсутствующие фильмы') : T.t('Убрать все отсутствующие')
        implicitHeight: 39
        onClicked: removal.ask(app.missingTitles())
    }
    RemoveTitles { id: removal }
}
