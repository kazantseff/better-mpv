-- Comfort: ночной режим звука, сон-таймер и опциональная авто-пауза
-- при сворачивании окна.
--
-- F6 — ночной режим (выравнивание громкости диалогов, встроенный dynaudnorm).
-- F7 — сон-таймер: циклический выбор 15 → 30 → 45 → 60 → 90 → выкл.

local mp = require "mp"

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end


local options = {
    night_mode_key = "F6",
    night_filter_label = "night_mode",
    night_filter = "lavfi=[dynaudnorm=f=500:g=15:p=0.9:m=20]",
    sleep_key = "F7",
    sleep_presets = "15,30,45,60,90",
    sleep_fade_seconds = 10,
    sleep_action = "pause",
    pause_on_minimize = false,
    show_osd = true,
    osd_duration_ms = 2500,
}

local ok, options_mod = pcall(require, "mp.options")
if ok and options_mod and options_mod.read_options then
    options_mod.read_options(options, "comfort")
else
    mp.msg.warn("mp.options unavailable, using defaults")
end

local function trim(value)
    return (tostring(value or ""):match("^%s*(.-)%s*$")) or ""
end

local function get_number(name, default)
    local value = mp.get_property_number(name, default)
    if type(value) == "number" then
        return value
    end
    return default
end

local function show_osd(text)
    if options.show_osd then
        local duration = math.max(0.1, (tonumber(options.osd_duration_ms) or 2500) / 1000)
        mp.osd_message(text, duration)
    end
end

local FILTER_LABEL = trim(options.night_filter_label)
if FILTER_LABEL == "" then
    FILTER_LABEL = "night_mode"
end

local function af_list()
    local value = mp.get_property_native("af")
    if type(value) == "table" then
        return value
    end
    return {}
end

local function has_night_filter()
    for _, filter in ipairs(af_list()) do
        if type(filter) == "table" and filter.label == FILTER_LABEL then
            return true
        end
    end
    return false
end

-- ============================================================
-- Ночной режим
-- ============================================================

local function toggle_night_mode()
    if has_night_filter() then
        local _, err = mp.command_native({ "af", "remove", "@" .. FILTER_LABEL })
        if err then
            mp.msg.error("Failed to remove night filter: " .. tostring(err))
            show_osd(tr("Ночной режим: ошибка", "Night mode: error"))
            return
        end
        show_osd(tr("Ночной режим: выкл", "Night mode: off"))
        return
    end

    local filter = trim(options.night_filter)
    if filter == "" then
        filter = "lavfi=[dynaudnorm=f=500:g=15:p=0.9:m=20]"
    end
    local _, err = mp.command_native({ "af", "add", "@" .. FILTER_LABEL .. ":" .. filter })
    if err then
        mp.msg.error("Failed to add night filter: " .. tostring(err))
        show_osd(tr("Ночной режим: ошибка", "Night mode: error"))
        return
    end
    show_osd(tr("Ночной режим: вкл", "Night mode: on"))
end

-- ============================================================
-- Сон-таймер
-- ============================================================

local function parse_presets()
    local list = {}
    for item in tostring(options.sleep_presets or ""):gmatch("[^,;%s]+") do
        local minutes = tonumber(item)
        if minutes and minutes > 0 then
            list[#list + 1] = minutes
        end
    end
    if #list == 0 then
        list = { 15, 30, 45, 60, 90 }
    end
    return list
end

local SLEEP_PRESETS = parse_presets()

local sleep = {
    active = false,
    deadline = nil,
    fading = false,
    saved_volume = nil,
    generation = 0,
}

-- Публикуем состояние таймера для интерфейса uosc и центра управления.
local published_sleep = { active = nil, remaining = nil }

local function publish_sleep(force)
    local active = sleep.active == true
    local remaining = 0
    if active and sleep.deadline then
        remaining = math.max(0, math.ceil(sleep.deadline - mp.get_time()))
    end
    if force or published_sleep.active ~= active then
        published_sleep.active = active
        mp.set_property_native("user-data/better_mpv/sleep_active", active)
    end
    if force or published_sleep.remaining ~= remaining then
        published_sleep.remaining = remaining
        mp.set_property_native("user-data/better_mpv/sleep_remaining", remaining)
    end
end

local function format_minutes(minutes)
    if math.abs(minutes - math.floor(minutes + 0.5)) < 0.001 then
        return string.format(tr("%d мин", "%d min"), math.floor(minutes + 0.5))
    end
    return string.format(tr("%.1f мин", "%.1f min"), minutes)
end

local function cancel_sleep(show_message)
    sleep.generation = sleep.generation + 1
    if sleep.fading and sleep.saved_volume ~= nil then
        mp.set_property_number("volume", sleep.saved_volume)
    end
    sleep.active = false
    sleep.deadline = nil
    sleep.fading = false
    sleep.saved_volume = nil
    publish_sleep(false)
    if show_message then
        show_osd(tr("Сон-таймер: выкл", "Sleep timer: off"))
    end
end

local function arm_sleep(seconds, minutes)
    cancel_sleep(false)
    sleep.generation = sleep.generation + 1
    sleep.active = true
    sleep.deadline = mp.get_time() + seconds
    sleep.fading = false
    sleep.saved_volume = nil
    publish_sleep(true)
    local suffix = options.sleep_action == "quit" and tr(", затем выход", ", then quit") or ""
    show_osd(tr("Сон-таймер: ", "Sleep timer: ") .. format_minutes(minutes) .. suffix)
end

local function finish_sleep(generation)
    if not sleep.active or generation ~= sleep.generation then
        return
    end
    local saved = sleep.saved_volume
    sleep.active = false
    sleep.deadline = nil
    sleep.fading = false
    sleep.saved_volume = nil
    publish_sleep(true)
    if saved ~= nil then
        mp.set_property_number("volume", saved)
    end

    if tostring(options.sleep_action):lower() == "quit" then
        mp.msg.info("Sleep timer fired: quitting")
        mp.commandv("quit")
    else
        mp.set_property_bool("pause", true)
        mp.msg.info("Sleep timer fired: paused")
        show_osd(tr("Сон-таймер: пауза", "Sleep timer: paused"))
    end
end

local function cycle_sleep_timer()
    local now = mp.get_time()

    if sleep.active and sleep.deadline then
        local remaining = math.max(0, sleep.deadline - now)
        local threshold = remaining + 5
        for _, minutes in ipairs(SLEEP_PRESETS) do
            if minutes * 60 > threshold then
                arm_sleep(minutes * 60, minutes)
                return
            end
        end
        cancel_sleep(true)
        return
    end

    local first = SLEEP_PRESETS[1]
    arm_sleep(first * 60, first)
end

local function sleep_tick()
    if not sleep.active or not sleep.deadline then
        publish_sleep(false)
        return
    end

    local generation = sleep.generation
    local now = mp.get_time()
    local remaining = sleep.deadline - now

    if remaining <= 0 then
        finish_sleep(generation)
        return
    end

    local fade = tonumber(options.sleep_fade_seconds) or 10
    if fade > 0 and remaining <= fade then
        if not sleep.fading then
            sleep.fading = true
            sleep.saved_volume = get_number("volume", 100)
        end
        if sleep.saved_volume ~= nil then
            local factor = math.max(0, math.min(1, remaining / fade))
            mp.set_property_number("volume", sleep.saved_volume * factor)
        end
    end
    publish_sleep(false)
end

-- ============================================================
-- Опциональная авто-пауза при сворачивании окна
-- ============================================================

local auto_pause = {
    paused_by_us = false,
    was_playing = false,
}

local function set_auto_pause_from_minimize(minimized)
    if not options.pause_on_minimize then
        return
    end

    if minimized then
        if auto_pause.paused_by_us then
            return
        end
        local paused = mp.get_property_native("pause") == true
        if not paused then
            auto_pause.paused_by_us = true
            auto_pause.was_playing = true
            mp.set_property_bool("pause", true)
        end
    elseif auto_pause.paused_by_us then
        auto_pause.paused_by_us = false
        if auto_pause.was_playing then
            mp.set_property_bool("pause", false)
        end
        auto_pause.was_playing = false
    end
end

mp.observe_property("window-minimized", "native", function(_, value)
    set_auto_pause_from_minimize(value == true)
end)

mp.observe_property("pause", "native", function(_, value)
    -- Если пользователь сам снял паузу, не возвращаем её при разворачивании.
    if value == false and auto_pause.paused_by_us then
        auto_pause.paused_by_us = false
        auto_pause.was_playing = false
    end
end)

-- ============================================================
-- Клавиши и таймер
-- ============================================================

local night_key = trim(options.night_mode_key)
mp.add_key_binding(night_key ~= "" and night_key or nil, "comfort-night-mode", toggle_night_mode)

local sleep_key = trim(options.sleep_key)
mp.add_key_binding(sleep_key ~= "" and sleep_key or nil, "comfort-sleep-timer", cycle_sleep_timer)

publish_sleep(true)
mp.add_periodic_timer(0.25, sleep_tick)
