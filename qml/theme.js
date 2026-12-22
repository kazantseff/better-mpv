.pragma library

// Бумага, типографская краска и синий акцент Illustration Studio.
var bg = '#f9f6ef'
var side = bg
var panel = '#fffcf6'
var panelAlt = '#f0ede5'
var raised = '#e4dfd5'
var raisedHover = '#d1ccc1'
var line = '#c9c4bb'
var ink = '#1d1b19'
var ink2 = '#45433e'
var muted = '#68645e'
var accent = '#3745a4'
var accentHover = '#253281'
var green = '#226749'
var danger = '#a93622'
var hover = '#e5e6f4'
var faint = muted
var tagBg = '#eeebe3'
var track = '#d7d3ca'
var accentInk = '#ffffff'
var selected = ink
var selectedBorder = ink
var info = accent
var tint = '#e4e6f5'
var accentBorder = '#979fd2'
var greenTint = '#e3efe5'
var greenBorder = '#82ad94'
var dangerTint = '#f9e3da'
var dangerBorder = '#d88c7a'
var infoTint = tint
var infoBorder = accentBorder
var tintSoft = '#f0f0f8'
var veil = '#801a1917'
var chart = [accent, '#419481', '#cd684e', '#97a1de', '#a25b87', '#d2a443', muted]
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
