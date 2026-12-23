-- Censor Blur: полноэкранный блюр для mpv на встроенном фильтре FFmpeg gblur.
--
-- b — переключить блюр, h (удерживать) — временный блюр.
-- Клавиши и поведение настраиваются в script-opts/censor_blur.conf.
-- Для раскладок EN/RU (включая Shift/CapsLock) буквенные клавиши
-- автоматически получают алиасы: b <-> и/И, h <-> р/Р и т.д.

local mp = require "mp"

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end


local options = {
    toggle_key = "b",
    hold_key = "h",
    fallback_hold_ms = 2000,
    show_osd = true,
    osd_duration_ms = 1500,
    sigma_ratio = 0.05,
    sigma_min = 8,
    sigma_max = 120,
    cover_before_blur = true,
    cover_delay_ms = 50,
    cover_timeout_ms = 2500,
}

local ok, options_mod = pcall(require, "mp.options")
if ok and options_mod and options_mod.read_options then
    options_mod.read_options(options, "censor_blur")
else
    mp.msg.warn("mp.options unavailable, using defaults")
end

local FILTER_LABEL = "censor_blur"

-- Добавляйте сюда auto, когда появится автоматический режим:
-- desired_blur = auto or toggle or hold.
local state = {
    toggle = false,
    hold = false,
}

-- Заглушка на время пересборки видеоцепочки: видео временно затемняется
-- через свойство brightness, пока mpv не будет готов показать размытый кадр.
local cover = {
    active = false,
    pending_restore = false,
    saved_brightness = nil,
    generation = 0,
}

local function desired_blur()
    return state.toggle or state.hold
end

local function trim(value)
    return (tostring(value or ""):match("^%s*(.-)%s*$")) or ""
end

-- Безопасное чтение числового свойства: mp.get_property_number при
-- отсутствующем свойстве возвращает nil, сообщение об ошибке, и просто
-- оборачивать вызов в tonumber() нельзя (второй аргумент станет строкой).
local function get_number(name, default)
    local value = mp.get_property_number(name, default)
    if type(value) == "number" then
        return value
    end
    return default
end

-- Соответствие физических клавиш US-раскладки символам русской ЙЦУКЕН
-- (нижний и верхний регистр). Нужно, потому что mpv на Windows получает
-- буквенные клавиши через ToUnicode и в русской раскладке видит "и", а не "b".
local RU_LAYOUT = {
    a = { "ф", "Ф" }, b = { "и", "И" }, c = { "с", "С" }, d = { "в", "В" },
    e = { "у", "У" }, f = { "а", "А" }, g = { "п", "П" }, h = { "р", "Р" },
    i = { "ш", "Ш" }, j = { "о", "О" }, k = { "л", "Л" }, l = { "д", "Д" },
    m = { "ь", "Ь" }, n = { "т", "Т" }, o = { "щ", "Щ" }, p = { "з", "З" },
    q = { "й", "Й" }, r = { "к", "К" }, s = { "ы", "Ы" }, t = { "е", "Е" },
    u = { "г", "Г" }, v = { "м", "М" }, w = { "ц", "Ц" }, x = { "ч", "Ч" },
    y = { "н", "Н" }, z = { "я", "Я" },
    ["["] = { "х", "Х" }, ["]"] = { "ъ", "Ъ" }, [";"] = { "ж", "Ж" },
    ["'"] = { "э", "Э" }, [","] = { "б", "Б" }, ["."] = { "ю", "Ю" },
}

-- Возвращает исходную клавишу и её варианты для EN/RU и Shift/CapsLock.
local function build_key_variants(raw_key)
    local key = trim(raw_key)
    if key == "" then
        return {}
    end

    local prefix, last = key:match("^(.*%+)%s*(.+)$")
    if not prefix then
        prefix, last = "", key
    end

    local variants, seen = {}, {}
    local function add(name)
        if name ~= "" and not seen[name] then
            seen[name] = true
            variants[#variants + 1] = name
        end
    end

    add(key)

    if last:match("^[a-z]$") then
        add(prefix .. string.upper(last))
    end

    local ru = RU_LAYOUT[last]
    if ru then
        add(prefix .. ru[1])
        add(prefix .. ru[2])
    end

    return variants
end

local function get_vf_list()
    local value = mp.get_property_native("vf")
    if type(value) == "table" then
        return value
    end
    return {}
end

local function find_ours(list)
    for index, filter in ipairs(list) do
        if type(filter) == "table" and filter.label == FILTER_LABEL then
            return filter, index
        end
    end
    return nil
end

-- sigma = высота кадра * sigma_ratio. При родном d3d11va-декодировании
-- кадры сначала скачиваются в память (hwdownload), иначе gblur не может
-- получить аппаратные кадры. При copy-back/софтном декодировании кадры уже
-- в памяти, поэтому префикс hwdownload не нужен.
local function compute_graph()
    local height = get_number("height", 0) or 0
    if height <= 0 then
        local vp = mp.get_property_native("video-params")
        if type(vp) == "table" then
            height = tonumber(vp.h) or 0
        end
    end
    if height <= 0 then
        height = 576
    end

    local ratio = tonumber(options.sigma_ratio) or 0.05
    local min_sigma = tonumber(options.sigma_min) or 8
    local max_sigma = tonumber(options.sigma_max) or 120
    if ratio < 0 then
        ratio = 0
    end
    if min_sigma < 0 then
        min_sigma = 0
    end
    if max_sigma < min_sigma then
        max_sigma = min_sigma
    end

    local sigma = math.floor(height * ratio + 0.5)
    if sigma < min_sigma then
        sigma = min_sigma
    end
    if sigma > max_sigma then
        sigma = max_sigma
    end
    if sigma > 1024 then
        sigma = 1024
    end

    local graph = string.format("gblur=sigma=%d", sigma)
    local hwdec = mp.get_property("hwdec-current") or ""
    if hwdec == "d3d11va" then
        -- format=nv12 на выходе сохраняет исходный формат кадра (d3d11[nv12]),
        -- поэтому при включении mpv не пересобирает видео-выход под yuv420p.
        graph = "hwdownload,format=nv12," .. graph .. ",format=nv12"
    end
    return graph
end

local function vf_matches(filter, graph)
    return type(filter) == "table"
        and filter.name == "lavfi"
        and type(filter.params) == "table"
        and filter.params.graph == graph
end

local function vf_command(operation, value)
    local _, err = mp.command_native({ "vf", operation, value })
    if err then
        mp.msg.error("Failed to change vf: " .. tostring(err))
        return false
    end
    return true
end

local function remove_ours(filter)
    return vf_command("remove", "@" .. (filter and filter.label or FILTER_LABEL))
end

-- Возвращает ok, changed.
local function reconcile()
    local list = get_vf_list()
    local ours = find_ours(list)

    if not desired_blur() then
        if ours then
            return remove_ours(ours), true
        end
        return true, false
    end

    local graph = compute_graph()

    if ours then
        -- Уже включённый фильтр с нужными параметрами — норма.
        -- Если mpv сам отключил фильтр из-за ошибки или пользователь сделал
        -- это вручную, не зацикливаемся на пересоздании.
        if vf_matches(ours, graph) then
            return true, false
        end
        if not remove_ours(ours) then
            return false, false
        end
    end

    return vf_command("add", "@" .. FILTER_LABEL .. ":lavfi=[" .. graph .. "]"), true
end

local function show_osd(text)
    if options.show_osd then
        local duration = math.max(0.1, (tonumber(options.osd_duration_ms) or 1500) / 1000)
        mp.osd_message(text, duration)
    end
end

-- Мгновенная заглушка: затемняем видео через brightness (видео становится
-- чёрным, OSD и субтитры остаются видны), ждём кадр, затем добавляем gblur.
-- Когда mpv сообщает о завершении перезапуска воспроизведения, возвращаем
-- прежнюю яркость — под заглушкой уже размытый кадр.
local function restore_cover()
    if not cover.active then
        return
    end

    cover.generation = cover.generation + 1
    cover.active = false
    cover.pending_restore = false
    local saved = cover.saved_brightness
    cover.saved_brightness = nil
    if saved == nil then
        saved = 0
    end
    mp.set_property_number("brightness", saved)
end

local function start_cover()
    if not options.cover_before_blur then
        return false
    end

    local path = mp.get_property("path")
    if type(path) ~= "string" or path == "" then
        return false
    end
    local width = get_number("width", 0) or 0
    if width <= 0 then
        return false
    end

    if cover.active then
        restore_cover()
    end

    cover.generation = cover.generation + 1
    local generation = cover.generation
    cover.active = true
    cover.pending_restore = false
    cover.saved_brightness = get_number("brightness", 0) or 0
    mp.set_property_number("brightness", -100)

    local delay = math.max(10, tonumber(options.cover_delay_ms) or 50)
    mp.add_timeout(delay / 1000, function()
        if generation ~= cover.generation or not desired_blur() then
            return
        end

        cover.pending_restore = true
        local ok, changed = reconcile()
        if not ok then
            restore_cover()
            return
        end

        if not changed then
            -- Фильтр уже стоял; ждать события перезапуска не нужно.
            mp.add_timeout(0.05, function()
                if generation == cover.generation and cover.pending_restore then
                    restore_cover()
                end
            end)
            return
        end

        local timeout = math.max(200, tonumber(options.cover_timeout_ms) or 2500)
        mp.add_timeout(timeout / 1000, function()
            if generation == cover.generation and cover.pending_restore then
                mp.msg.warn("Blur cover timed out; restoring brightness")
                restore_cover()
            end
        end)
    end)

    return true
end

local function apply_blur_desired(was_desired)
    local now = desired_blur()
    if now and not was_desired then
        if not start_cover() then
            reconcile()
        end
    elseif not now and was_desired then
        restore_cover()
        reconcile()
    else
        reconcile()
    end
end

mp.register_event("playback-restart", function()
    if not cover.active or not cover.pending_restore then
        return
    end
    local generation = cover.generation
    mp.add_timeout(0.03, function()
        if generation == cover.generation and cover.pending_restore then
            restore_cover()
        end
    end)
end)

mp.register_event("shutdown", function()
    restore_cover()
end)

-- Когда блюр выключен, внешние изменения vf не должны оставлять наш фильтр
-- в цепочке. Пока блюр включён, observer ничего не делает: это исключает
-- бесконечные попытки пересоздать фильтр, если mpv его отключил из-за ошибки.
mp.observe_property("vf", "native", function()
    if not desired_blur() then
        reconcile()
    end
end)

local function toggle_blur()
    local was_desired = desired_blur()
    state.toggle = not state.toggle
    apply_blur_desired(was_desired)
    if desired_blur() then
        show_osd(tr("Блюр: вкл", "Blur: on"))
    else
        show_osd(tr("Блюр: выкл", "Blur: off"))
    end
end

local fallback_generation = 0

local function cancel_fallback()
    fallback_generation = fallback_generation + 1
end

local function set_hold(value)
    if state.hold == value then
        return
    end
    local was_desired = desired_blur()
    state.hold = value
    apply_blur_desired(was_desired)
end

local function start_fallback()
    cancel_fallback()
    local generation = fallback_generation
    local ms = math.max(100, tonumber(options.fallback_hold_ms) or 2000)
    set_hold(true)
    mp.add_timeout(ms / 1000, function()
        if generation == fallback_generation then
            set_hold(false)
        end
    end)
end

local function on_hold_event(event)
    local kind = type(event) == "table" and event.event or "press"

    if type(event) == "table" and event.canceled then
        cancel_fallback()
        set_hold(false)
        return
    end

    if kind == "down" then
        cancel_fallback()
        set_hold(true)
    elseif kind == "up" then
        cancel_fallback()
        set_hold(false)
    elseif kind == "press" then
        -- mpv не смог отследить отпускание клавиши: блюрим временно.
        start_fallback()
    end
    -- repeat игнорируем: удержание уже активно.
end

local function register_variants(base_name, variants, callback, flags)
    if #variants == 0 then
        mp.add_key_binding(nil, base_name, callback, flags)
        return
    end

    for index, key in ipairs(variants) do
        local binding_name = index == 1 and base_name or (base_name .. "-" .. index)
        mp.add_key_binding(key, binding_name, callback, flags)
    end
end

local toggle_variants, hold_variants = {}, {}

local function register_keys()
    toggle_variants = build_key_variants(options.toggle_key)
    hold_variants = build_key_variants(options.hold_key)

    local toggle_set = {}
    for _, key in ipairs(toggle_variants) do
        toggle_set[key] = true
    end

    local conflict = nil
    for _, key in ipairs(hold_variants) do
        if toggle_set[key] then
            conflict = key
            break
        end
    end

    if conflict then
        mp.msg.warn("hold_key conflicts with toggle_key; hold-to-blur disabled")
        hold_variants = {}
    end

    register_variants("censor-blur-toggle", toggle_variants, toggle_blur)
    register_variants("censor-blur-hold", hold_variants, on_hold_event, { complex = true })

    mp.msg.info(string.format(
        "Censor Blur loaded (gblur): toggle variants=%d, hold variants=%d",
        #toggle_variants, #hold_variants))
end

local function reset_state()
    cancel_fallback()
    local was_desired = desired_blur()
    state.toggle = false
    state.hold = false
    restore_cover()
    apply_blur_desired(was_desired)
end

mp.register_event("file-loaded", reset_state)

register_keys()
reconcile()
