.pragma library

// Illustration Studio: бумажная и ночная палитры для приложения и превью.
var light = {
    bg: '#f9f6ef', side: '#f9f6ef', panel: '#fffcf6', panelAlt: '#f0ede5',
    raised: '#e4dfd5', raisedHover: '#d1ccc1', line: '#c9c4bb',
    ink: '#1d1b19', ink2: '#45433e', muted: '#68645e',
    accent: '#3745a4', accentHover: '#253281', accentInk: '#ffffff',
    accentBorder: '#979fd2', hover: '#e5e6f4', tint: '#e4e6f5',
    green: '#226749', greenBorder: '#82ad94', danger: '#a93622', dangerBorder: '#d88c7a',
    tagBg: '#eeebe3', track: '#d7d3ca', veil: '#801a1917',
    film: '#1d1b19', sprocket: '#f9f6ef', art: 'media/cinema.png',
    posterInks: ['#3745a4', '#1d1b19', '#226749', '#253281'],
    posterText: '#f9f6ef',
    chart: ['#419481', '#cd684e', '#97a1de', '#a25b87', '#d2a443']
}
var dark = {
    bg: '#14151b', side: '#101116', panel: '#1d1f28', panelAlt: '#232631',
    raised: '#30333f', raisedHover: '#595e70', line: '#454956',
    ink: '#f6f1e7', ink2: '#d3d1cf', muted: '#abaebb',
    accent: '#a9b5ff', accentHover: '#c7ceff', accentInk: '#10132a',
    accentBorder: '#737fc8', hover: '#2a304b', tint: '#292f50',
    green: '#89d8af', greenBorder: '#518e73', danger: '#ff9988', dangerBorder: '#af635a',
    tagBg: '#303340', track: '#424553', veil: '#ae070810',
    film: '#090a10', sprocket: '#9299b6', art: 'media/cinema-dark.png',
    posterInks: ['#303f93', '#423d52', '#205154', '#25316b'],
    posterText: '#f6f1e7',
    chart: ['#67bfaa', '#f59378', '#7786cf', '#ce90b6', '#e3b862']
}
var family = 'Manrope'
var display = 'Oswald'
var mono = 'Consolas'
var radius = 5
var radiusLg = 6
var radiusXl = radiusLg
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
