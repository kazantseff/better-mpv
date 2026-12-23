pragma Singleton
import QtQuick
import 'theme.js' as Style

// One reactive theme per QML engine. Bindings update without reloading pages.
QtObject {
    readonly property var colors: app.themeId === 'dark' ? Style.dark : Style.light
    readonly property url artwork: Qt.resolvedUrl(colors.art)
    readonly property color bg: colors.bg
    readonly property color side: colors.side
    readonly property color panel: colors.panel
    readonly property color panelAlt: colors.panelAlt
    readonly property color raised: colors.raised
    readonly property color raisedHover: colors.raisedHover
    readonly property color line: colors.line
    readonly property color ink: colors.ink
    readonly property color ink2: colors.ink2
    readonly property color muted: colors.muted
    readonly property color accent: colors.accent
    readonly property color accentHover: colors.accentHover
    readonly property color accentInk: colors.accentInk
    readonly property color accentBorder: colors.accentBorder
    readonly property color hover: colors.hover
    readonly property color tint: colors.tint
    readonly property color green: colors.green
    readonly property color greenBorder: colors.greenBorder
    readonly property color danger: colors.danger
    readonly property color dangerBorder: colors.dangerBorder
    readonly property color tagBg: colors.tagBg
    readonly property color track: colors.track
    readonly property color veil: colors.veil
    readonly property color film: colors.film
    readonly property color sprocket: colors.sprocket
    readonly property color faint: muted
    readonly property color selected: ink
    readonly property color selectedBorder: ink
    readonly property color info: accent
    readonly property var chart: [colors.accent].concat(colors.chart, colors.muted)

    readonly property string family: Style.family
    readonly property string display: Style.display
    readonly property string mono: Style.mono
    readonly property int radius: Style.radius
    readonly property int radiusLg: Style.radiusLg
    readonly property int radiusXl: Style.radiusXl
    readonly property color transparent: Style.transparent
    readonly property int speed: Style.speed
    readonly property int speedSlow: Style.speedSlow
    readonly property color gold: app.themeId === 'dark' ? '#ffd488' : '#825109'
    readonly property var catalog: app.translations
    function t(source) { return catalog[source] ?? source }
    function plural(n, one, few, many) {
        if (app.languageId === 'en') return Math.abs(n) === 1 ? one : many
        return Style.plural(n, one, few, many)
    }
    function time(seconds) { return Style.time(seconds) }
}
