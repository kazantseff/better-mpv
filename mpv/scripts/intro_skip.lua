-- Offer openings, recaps and credits in BetterMPV. Standalone mpv can also count down.
--
-- Request timestamps through intro_skip_helper.py.
-- Series use TheIntroDB with a TMDB ID.
-- Anime use AniSkip with a MAL ID from Kitsu and localized titles from TMDB.
-- During the countdown, Enter skips immediately and Esc or N keeps playing.
-- Leave skipping to SmartSkip when offline or no timestamps match.

local mp = require "mp"

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end

local utils = require "mp.utils"

local options = {
    enabled = true,
    python_exe = "python",
    helper_path = "~~/intro_skip/intro_skip_helper.py",
    mappings_file = "~~/intro_skip/mappings.json",
    token_file = "~~/intro_skip/.env",
    cache_file = "~~state/intro_skip_cache.json",
    skip_categories = "opening,recap,ending",
    mode = "auto",
    countdown_ms = 2000,
    show_osd = true,
    osd_duration_ms = 1500,
}

local ok, options_mod = pcall(require, "mp.options")
if ok and options_mod and options_mod.read_options then
    options_mod.read_options(options, "intro_skip")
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

local function expand_path(path)
    local ok_cmd, result = pcall(mp.command_native, { "expand-path", path })
    if ok_cmd and type(result) == "string" and result ~= "" then
        return result
    end
    return path
end

local HELPERS = {
    python = trim(options.python_exe),
    helper = expand_path(trim(options.helper_path) ~= "" and trim(options.helper_path) or "~~/intro_skip/intro_skip_helper.py"),
    mappings = expand_path(trim(options.mappings_file) ~= "" and trim(options.mappings_file) or "~~/intro_skip/mappings.json"),
    token = expand_path(trim(options.token_file) ~= "" and trim(options.token_file) or "~~/intro_skip/.env"),
    cache = expand_path(trim(options.cache_file) ~= "" and trim(options.cache_file) or "~~state/intro_skip_cache.json"),
}
if HELPERS.python == "" then
    HELPERS.python = "python"
end

local function kind_label(kind)
    local labels = {
        opening = tr("Опенинг", "Opening"),
        recap = tr("Рекап", "Recap"),
        ending = tr("Титры", "Credits"),
        preview = tr("Превью", "Preview"),
    }
    return labels[kind]
end

local function parse_categories()
    local set = {}
    for item in tostring(options.skip_categories or ""):gmatch("[^,;%s]+") do
        set[item:lower()] = true
    end
    return set
end

local SKIP_CATEGORIES = parse_categories()
local MANUAL = tostring(options.mode):lower() == "prompt"

local function normalize_path(path)
    return (tostring(path or ""):gsub("\\", "/"):lower())
end

local function file_basename(path)
    return (tostring(path or ""):gsub("\\", "/"):match("([^/]+)$")) or ""
end

local function split_dir(path)
    local p = tostring(path or "")
    return p:match("^(.*)[/\\][^/\\]+$") or ""
end

local function is_url(path)
    return type(path) == "string" and path:match("^%a[%w+.-]*://") ~= nil
end

local function is_season_dir_name(name)
    local s = tostring(name or "")
    if s == "" then
        return false
    end
    local l = s:lower()
    if l:match("^season[%s_%-]*%d+$") or l:match("^s%d%d?$") then
        return true
    end
    if (s:find("Сезон", 1, true) or s:find("сезон", 1, true) or s:find("СЕЗОН", 1, true))
        and s:match("%d+") and #s <= 20 then
        return true
    end
    return false
end

local function season_number(name)
    return tonumber(tostring(name or ""):match("(%d+)"))
end

local function parse_episode_info(path)
    local parent = split_dir(path)
    local parent_name = file_basename(parent)
    local info = {
        dir = parent,
        show_dir = parent,
        season_dir = parent,
        season = 0,
        episode = 0,
        title = "",
    }

    if parent ~= "" and is_season_dir_name(parent_name) then
        info.season_dir = parent
        local up = split_dir(parent)
        info.show_dir = up ~= "" and up or parent
        info.season = season_number(parent_name) or 0
    end
    info.title = file_basename(info.show_dir)

    local name = file_basename(path):lower()
    local s, e = name:match("s(%d%d?)[%s_.%-]*e(%d%d?%d?)")
    if not s then
        s, e = name:match("(%d%d?)x(%d%d?)")
    end
    if s and e then
        info.season = tonumber(s) or info.season
        info.episode = tonumber(e) or 0
    end
    if info.episode == 0 then
        local ep = name:match("[%s_%-]e(%d%d?%d?)")
            or name:match("[%s_%-]ep(%d%d?%d?)")
            or name:match("episode[%s_%-]*(%d%d?%d?)")
            or name:match("%[(%d%d?%d?)%]")
            or name:match("[%s_%-](%d%d)%s*[%(%[]")
            or name:match("[%s_%-](%d%d%d)%s*[%(%[]")
            or name:match("%s%-%s(%d%d?%d?)%s*%.")
            or name:match("%s%-%s(%d%d?%d?)%s*$")
        if ep then
            info.episode = tonumber(ep) or 0
        end
    end
    return info
end

local function is_anime_path(path)
    local norm = normalize_path(path)
    if norm:find("/anime/", 1, true) or norm:find("/аниме/", 1, true) then
        return true
    end
    local lower = tostring(path or ""):lower()
    return lower:find("[subsplease]", 1, true) ~= nil
        or lower:find("anilibria", 1, true) ~= nil
        or lower:find("ncop", 1, true) ~= nil
        or lower:find("nced", 1, true) ~= nil
end

-- ============================================================
-- State and on-screen prompt
-- ============================================================

local session = {
    generation = 0,
    path = nil,
    info = nil,
    intervals = {},
    consumed = {},
    prompt = nil,
    last_osd_second = nil,
}

local PROMPT_BINDINGS = {
    { "ENTER", "intro-skip-accept-enter" },
    { "y", "intro-skip-accept-y" },
    { "ESC", "intro-skip-cancel-esc" },
    { "n", "intro-skip-cancel-n" },
}

local function show_osd(text, duration)
    if options.show_osd then
        mp.osd_message(text, duration or ((tonumber(options.osd_duration_ms) or 1500) / 1000))
    end
end

local function clear_prompt_bindings()
    for _, binding in ipairs(PROMPT_BINDINGS) do
        mp.remove_key_binding(binding[2])
    end
end

local function publish_prompt()
    local prompt = session.prompt
    if prompt then
        mp.set_property_native("user-data/better_mpv/intro_skip_active", true)
        mp.set_property_native("user-data/better_mpv/intro_skip_kind", tostring(prompt.interval and prompt.interval.kind or ""))
    else
        mp.set_property_native("user-data/better_mpv/intro_skip_active", false)
        mp.set_property_native("user-data/better_mpv/intro_skip_kind", "")
    end
end

local function close_prompt(clear_osd)
    if not session.prompt then
        return
    end
    session.prompt = nil
    session.last_osd_second = nil
    clear_prompt_bindings()
    publish_prompt()
    if clear_osd and options.show_osd then
        mp.osd_message("", 0)
    end
end

local function inside(interval, pos)
    return pos ~= nil and pos >= interval["start"] and pos < interval["end"]
end

local function skip_interval(interval, index)
    -- A seek can leave the interval between a desktop snapshot and a click.
    if MANUAL and not inside(interval, get_number("time-pos", nil)) then
        session.consumed[index] = nil
        close_prompt(true)
        return
    end
    local duration = get_number("duration", 0) or 0
    local target = tonumber(interval["end"]) or 0
    if duration > 0 and target >= duration then
        target = math.max(0, duration - 0.15)
    end
    local label = kind_label(interval.kind) or interval.kind or tr("Фрагмент", "Segment")
    session.consumed[index] = true
    close_prompt(false)
    mp.commandv("seek", string.format("%.3f", target), "absolute+exact")
    show_osd(label .. tr(" пропущен", " skipped"), (tonumber(options.osd_duration_ms) or 1500) / 1000)
end

local function cancel_prompt(index)
    if index then
        session.consumed[index] = true
    end
    close_prompt(true)
end

local function countdown_text(kind, remaining)
    local label = kind_label(kind) or tr("Фрагмент", "Segment")
    if remaining ~= nil then
        return string.format(tr("%s · пропуск через %d с · Enter — сейчас, Esc — оставить", "%s · Skipping in %d s · Enter Skip now, Esc Keep watching"), label, remaining)
    end
    return string.format(tr("%s · Enter — пропустить, Esc — оставить", "%s · Enter Skip, Esc Keep watching"), label)
end

local function start_prompt(index, interval, now)
    session.consumed[index] = true
    local auto = not MANUAL
    local countdown_ms = math.max(300, tonumber(options.countdown_ms) or 2000)
    session.prompt = {
        index = index,
        interval = interval,
        auto = auto,
        deadline = auto and (now + countdown_ms / 1000) or nil,
    }
    session.last_osd_second = nil
    publish_prompt()

    for _, binding in ipairs(PROMPT_BINDINGS) do
        local key, name = binding[1], binding[2]
        local is_accept = key == "ENTER" or key == "y"
        mp.add_forced_key_binding(key, name, function()
            local prompt = session.prompt
            if not prompt or prompt.index ~= index then
                return
            end
            if is_accept then
                skip_interval(prompt.interval, prompt.index)
            else
                cancel_prompt(prompt.index)
            end
        end)
    end

    if auto then
        local remaining = math.max(1, math.ceil(countdown_ms / 1000))
        show_osd(countdown_text(interval.kind, remaining), countdown_ms / 1000 + 1)
        session.last_osd_second = remaining
    else
        show_osd(countdown_text(interval.kind, nil), 3600)
    end
    -- If playback is already paused, start the countdown
    -- only when playback resumes.
    if mp.get_property_native("pause") == true and session.prompt.auto then
        session.prompt.paused_at = now
    end
end

local function update_prompt(now, paused)
    local prompt = session.prompt
    if not prompt then
        return
    end

    local pos = get_number("time-pos", nil)
    local interval = prompt.interval
    if MANUAL then
        if not inside(interval, pos) then
            session.consumed[prompt.index] = nil
            close_prompt(true)
        end
        return
    end
    if pos and pos >= interval["end"] - 0.15 then
        close_prompt(true)
        return
    end

    if prompt.auto and prompt.deadline then
        if paused then
            -- Freeze the countdown on pause and extend the deadline by
            -- the paused duration to avoid an immediate skip on resume.
            if not prompt.paused_at then
                prompt.paused_at = now
            end
            return
        end
        if prompt.paused_at then
            prompt.deadline = prompt.deadline + (now - prompt.paused_at)
            prompt.paused_at = nil
            session.last_osd_second = nil
        end
        local remaining = prompt.deadline - now
        if remaining <= 0 then
            skip_interval(interval, prompt.index)
            return
        end
        local seconds = math.max(1, math.ceil(remaining))
        if seconds ~= session.last_osd_second then
            session.last_osd_second = seconds
            show_osd(countdown_text(interval.kind, seconds), remaining + 0.5)
        end
    end
end

local function tick()
    if not options.enabled then
        return
    end

    local now = mp.get_time()
    local paused = mp.get_property_native("pause") == true

    if session.prompt then
        update_prompt(now, paused)
        if session.prompt then return end
    end

    if (paused and not MANUAL) or #session.intervals == 0 then
        return
    end

    local pos = get_number("time-pos", nil)
    if pos == nil then
        return
    end

    for index, interval in ipairs(session.intervals) do
        if MANUAL and not inside(interval, pos) then
            session.consumed[index] = nil
        end
        if not session.consumed[index] and SKIP_CATEGORIES[interval.kind] then
            if (MANUAL and inside(interval, pos)) or
                (not MANUAL and pos >= interval["start"] - 0.35 and pos < interval["end"] - 0.8) then
                start_prompt(index, interval, now)
                break
            end
        end
    end
end

mp.add_periodic_timer(0.2, tick)

-- ============================================================
-- Timestamp requests
-- ============================================================

local function reset_session()
    session.generation = session.generation + 1
    mp.set_property_native("user-data/better_mpv/outro", {})
    close_prompt(session.prompt ~= nil)
    publish_prompt()
    session.path = nil
    session.info = nil
    session.intervals = {}
    session.consumed = {}
    session.last_osd_second = nil
end

local function on_helper_done(generation, path, success, result, error)
    if generation ~= session.generation or path ~= session.path then
        return
    end

    if not success then
        mp.msg.verbose("intro_skip: helper failed")
        return
    end

    local status = type(result) == "table" and tonumber(result.status) or nil
    local stdout = type(result) == "table" and tostring(result.stdout or "") or ""

    if status ~= 0 then
        mp.msg.verbose("intro_skip: helper exit status " .. tostring(status))
        return
    end

    local data = utils.parse_json(stdout)
    if type(data) ~= "table" then
        mp.msg.verbose("intro_skip: invalid helper JSON")
        return
    end
    if data.ok ~= true then
        mp.msg.verbose("intro_skip: provider request failed")
        return
    end
    if type(data.intervals) ~= "table" or #data.intervals == 0 then
        return
    end

    local intervals = {}
    local outro_end = 0
    for _, item in ipairs(data.intervals) do
        if type(item) == "table" and type(item.kind) == "string" then
            local start_t = tonumber(item["start"])
            local end_t = tonumber(item["end"])
            if start_t and end_t and end_t > start_t then
                intervals[#intervals + 1] = { kind = item.kind, ["start"] = start_t, ["end"] = end_t }
                if item.kind == "ending" and start_t >= 0 then
                    outro_end = math.max(outro_end, end_t)
                end
            end
        end
    end
    table.sort(intervals, function(a, b)
        return a["start"] < b["start"]
    end)

    session.intervals = intervals
    -- Keep the boundary available even after a skip closes the prompt or a seek bypasses it.
    if MANUAL and SKIP_CATEGORIES.ending and outro_end > 0 then
        mp.set_property_native("user-data/better_mpv/outro", { path = path, finish = outro_end })
    end
    mp.msg.verbose(string.format("intro_skip: %d intervals", #intervals))
end

local function fetch_intervals(generation, path, info)
    if HELPERS.python == "" or HELPERS.helper == "" then
        return
    end

    local duration = get_number("duration", 0) or 0
    local kind = is_anime_path(path) and "anime" or "series"
    local args = {
        HELPERS.python,
        HELPERS.helper,
        "--kind", kind,
        "--title", info.title or "",
        "--show-dir", info.show_dir or "",
        "--season", tostring(info.season or 0),
        "--episode", tostring(info.episode or 0),
        "--duration", string.format("%.3f", duration),
        "--mappings", HELPERS.mappings,
        "--cache", HELPERS.cache,
        "--token-file", HELPERS.token,
    }

    local command = {
        name = "subprocess",
        args = args,
        playback_only = true,
        capture_stdout = true,
        capture_stderr = true,
        capture_size = 1048576,
    }

    local started, start_err = mp.command_native_async(command, function(success, result, error)
        on_helper_done(generation, path, success, result, error)
    end)
    if not started then
        mp.msg.verbose("intro_skip: cannot start helper")
    end
end

mp.register_event("end-file", reset_session)
mp.register_event("file-loaded", function()
    reset_session()

    if not options.enabled then
        return
    end

    local path = mp.get_property("path")
    if type(path) ~= "string" or path == "" or is_url(path) then
        return
    end

    local info = parse_episode_info(path)
    if not info.title or info.title == "" or not info.episode or info.episode <= 0 then
        return
    end

    session.path = path
    session.info = info
    local generation = session.generation
    fetch_intervals(generation, path, info)
end)

mp.register_script_message("intro-skip-accept", function()
    local prompt = session.prompt
    if prompt then
        skip_interval(prompt.interval, prompt.index)
    end
end)

mp.register_script_message("intro-skip-cancel", function()
    local prompt = session.prompt
    if prompt then
        cancel_prompt(prompt.index)
    end
end)

publish_prompt()

mp.register_event("shutdown", function()
    close_prompt(false)
    publish_prompt()
end)
