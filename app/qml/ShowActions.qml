import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

RowLayout {
    id: actions
    required property var show
    readonly property int score: show.personalRating || 0
    readonly property bool following: app.following.includes(show.id)
    property int preview: 0
    spacing: 8

    RowLayout {
        visible: !actions.show.fileless || !!actions.show.watched
        spacing: 0
        Text {
            Layout.rightMargin: 12
            text: T.t('Моя оценка')
            color: T.ink2
            font.family: T.family
            font.pixelSize: 14
            font.weight: Font.DemiBold
        }
        Repeater {
            model: 10
            Button {
                id: star
                required property int index
                readonly property int value: index + 1
                readonly property bool filled: value <= (actions.preview || actions.score)
                objectName: 'score-' + value
                Accessible.name: T.t('Моя оценка') + ' ' + value + '/10'
                Accessible.checked: value === actions.score
                Layout.preferredWidth: 24
                Layout.preferredHeight: 40
                hoverEnabled: true
                padding: 0
                onHoveredChanged: {
                    if (hovered) actions.preview = value
                    else if (actions.preview === value) actions.preview = 0
                }
                onClicked: app.rateTitle(actions.show.id, value)
                background: Rectangle {
                    radius: T.radius
                    color: T.transparent
                    border.color: star.visualFocus ? T.accent : T.transparent
                }
                contentItem: UiIcon {
                    glyph: star.filled ? 'star' : 'star_border'
                    color: star.filled ? T.gold : T.muted
                    size: 21
                    scale: star.hovered ? 1.15 : 1
                    Behavior on scale { NumberAnimation { duration: T.speed } }
                }
            }
        }
        Text {
            Layout.leftMargin: 9
            Layout.preferredWidth: 43
            text: (actions.preview || actions.score || '–') + '/10'
            color: actions.preview || actions.score ? T.ink : T.muted
            font.family: T.mono
            font.pixelSize: 15
        }
        IconButton {
            objectName: 'clear-rating'
            visible: actions.score > 0
            implicitWidth: 32
            glyph: 'close'
            hint: T.t('Убрать оценку')
            ink: T.muted
            flatStyle: true
            onClicked: app.rateTitle(actions.show.id, 0)
        }
    }

    Item { Layout.fillWidth: true }
    UiButton {
        objectName: 'find-similar'
        flatStyle: true
        text: T.t('Найти похожее')
        glyph: 'auto_awesome'
        onClicked: similar.begin()
    }
    Similar { id: similar; show: actions.show }
    UiButton {
        id: follow
        objectName: 'follow-releases'
        visible: actions.show.kind !== 'movie' && !(actions.show.tmdbRef || '').startsWith('movie:')
        Accessible.checked: actions.following
        glyph: actions.following ? 'notifications_active' : 'notifications_none'
        readonly property string caption: actions.following ? T.t('Отслеживается') : T.t('Следить за выходом')
        text: actions.width < 1020 ? '' : caption
        Accessible.name: caption
        implicitHeight: 38
        ink: actions.following ? T.accent : T.ink
        ToolTip.visible: hovered && (actions.following || !text)
        ToolTip.text: actions.following ? T.t('Перестать следить') : caption
        background: Rectangle {
            radius: T.radius
            color: follow.hovered ? T.hover : actions.following ? T.tint : T.transparent
            border.color: follow.visualFocus ? T.accent : T.transparent
        }
        onClicked: app.followReleases(actions.show.id, !actions.following)
    }
    UiButton {
        visible: app.features.collections
        flatStyle: true
        text: actions.width < 880 ? '' : T.t('Коллекции')
        Accessible.name: T.t('Коллекции')
        ToolTip.visible: hovered && !text
        ToolTip.text: T.t('Коллекции')
        glyph: 'collections_bookmark'
        onClicked: groups.open()
    }
    IconButton {
        id: more
        objectName: 'show-more'
        glyph: 'more_horiz'
        hint: T.t('Другие действия')
        flatStyle: true
        onClicked: menu.open()
        Popup {
            id: menu
            width: 270
            x: more.width - width
            y: more.mapToItem(null, 0, 0).y + more.height + height + 12 > more.Window.height ? -height - 4 : more.height + 4
            padding: 6
            focus: true
            modal: false
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            background: Rectangle { radius: T.radiusLg; color: T.panel; border.color: T.line }
            contentItem: ColumnLayout {
                spacing: 2
                MenuAction {
                    objectName: 'fix-match'
                    visible: !actions.show.fileless
                    text: T.t('Исправить совпадение')
                    glyph: 'search'
                    onClicked: editor.begin(actions.show.kind, actions.show.folder, actions.show, true)
                }
                MenuAction {
                    objectName: 'entry-edit'
                    visible: !!actions.show.fileless
                    text: T.t('Изменить запись')
                    glyph: 'edit'
                    onClicked: editor.begin(actions.show.kind, actions.show.folder, actions.show)
                }
                MenuAction {
                    text: 'The Pirate Bay'
                    glyph: 'open_in_new'
                    onClicked: app.openTrackerForShow('piratebay', actions.show.id)
                }
                MenuAction {
                    text: 'RuTracker'
                    glyph: 'open_in_new'
                    onClicked: app.openTrackerForShow('rutracker', actions.show.id)
                }
                MenuAction {
                    objectName: 'remove-title'
                    visible: !!actions.show.missing
                    text: T.t('Убрать из библиотеки')
                    ink: T.danger
                    glyph: 'delete_outline'
                    onClicked: removal.ask([{id: actions.show.id, title: actions.show.displayTitle}])
                }
            }
        }
    }

    component MenuAction: UiButton {
        Layout.fillWidth: true
        alignStart: true
        flatStyle: true
        onClicked: menu.close()
    }
    LibraryEntry { id: editor }
    Collections { id: groups; showKey: actions.show.id || '' }
    RemoveTitles { id: removal }
}
