.pragma library

// Shared light and dark palettes for the application and previews.
var light = {
    bg: '#f3f6fa', side: '#f3f6fa', panel: '#ffffff', panelAlt: '#e9eff5',
    raised: '#dce5ee', raisedHover: '#c4d2df', line: '#d3dde7',
    ink: '#0d192a', ink2: '#35455a', muted: '#54667c',
    accent: '#006c79', accentHover: '#005564', accentInk: '#ffffff',
    accentBorder: '#66adb8', hover: '#deecf1', tint: '#d7eff2',
    green: '#226749', greenBorder: '#82ad94', danger: '#a93622', dangerBorder: '#d88c7a',
    tagBg: '#e5ebf2', track: '#c9d6e0', veil: '#801a1917',
    film: '#0d192a', sprocket: '#f3f6fa', art: 'media/cinema.png',
    posterInks: ['#006c79', '#0d192a', '#226749', '#005564'],
    posterText: '#f3f6fa',
    chart: ['#419481', '#cd684e', '#97a1de', '#a25b87', '#d2a443']
}
var dark = {
    bg: '#090d15', side: '#0d121d', panel: '#151c29', panelAlt: '#1b2433',
    raised: '#263244', raisedHover: '#45546a', line: '#283243',
    ink: '#f6f8ff', ink2: '#d4ddeb', muted: '#9baac0',
    accent: '#59e5da', accentHover: '#97f5ed', accentInk: '#052225',
    accentBorder: '#398e94', hover: '#1c2938', tint: '#153438',
    green: '#a2e8ad', greenBorder: '#518e73', danger: '#ff9988', dangerBorder: '#af635a',
    tagBg: '#253142', track: '#344055', veil: '#ae070810',
    film: '#090a10', sprocket: '#9299b6', art: 'media/cinema-dark.png',
    posterInks: ['#234c7c', '#713948', '#185556', '#423766'],
    posterText: '#f6f8ff',
    chart: ['#67bfaa', '#f59378', '#7786cf', '#ce90b6', '#e3b862']
}
var family = 'Manrope'
var display = 'Oswald'
var mono = 'Consolas'
var radius = 9
var radiusLg = 12
var radiusXl = 18
var transparent = '#00000000'
var gap = 12
var speed = 140
var speedSlow = 210

function two(n) {
    return (n < 10 ? '0' : '') + n
}

function time(n) {
    var total = Math.max(0, Math.floor(Number(n) || 0))
    var h = Math.floor(total / 3600)
    var m = Math.floor((total % 3600) / 60)
    var s = total % 60
    return h > 0 ? h + ':' + two(m) + ':' + two(s) : m + ':' + two(s)
}

function plural(count, one, few, many) {
    var n = Math.abs(Math.floor(Number(count) || 0))
    var n10 = n % 10
    var n100 = n % 100
    if (n10 === 1 && n100 !== 11) return one
    if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return few
    return many
}
