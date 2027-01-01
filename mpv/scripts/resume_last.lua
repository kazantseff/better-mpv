-- Manage watch history, F8 resume and next-episode playback.
--
-- When mpv starts with no file, resume the last unfinished video
-- or advance to the next episode after a completed one.
-- Store all file positions in watch_progress.json under the
-- local mpv state directory and automatically import the older
-- last_watched.json file.

local mp = require "mp"

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end

local utils = require "mp.utils"

local options = {
    autoload = true,
    autoload_delay_ms = 800,
    save_interval_ms = 2000,
    end_threshold_seconds = 5,
    auto_next = true,
    menu_key = "F8",
    state_file = "",
    legacy_state_file = "",
    history_file = "",
    library_roots = "",
    max_entries = 300,
    menu_limit = 12,
}

local ok, options_mod = pcall(require, "mp.options")
if ok and options_mod and options_mod.read_options then
    options_mod.read_options(options, "resume_last")
else
    mp.msg.warn("mp.options unavailable, using defaults")
end

local function trim(value)
    return (tostring(value or ""):match("^%s*(.-)%s*$")) or ""
end

-- Capture the numeric property before calling tonumber.
-- Missing properties return an extra error message that
-- would be interpreted as the base argument.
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

local function option_path(value, default_path)
    local p = trim(value)
    if p == "" then
        return expand_path(default_path)
    end
    return expand_path(p)
end

local STATE_FILE = option_path(options.state_file, "~~state/watch_progress.json")
local HISTORY_FILE = option_path(options.history_file, "~~state/watch_history.jsonl")

local LEGACY_STATE_FILE = nil
do
    local legacy_opt = trim(options.legacy_state_file)
    if legacy_opt ~= "" then
        LEGACY_STATE_FILE = expand_path(legacy_opt)
    elseif trim(options.state_file) == "" then
        LEGACY_STATE_FILE = expand_path("~~state/last_watched.json")
    end
end

local VIDEO_EXTS = {
    mkv = true, mp4 = true, avi = true, mov = true, m4v = true, wmv = true,
    webm = true, ts = true, m2ts = true, flv = true, mpg = true, mpeg = true,
    ogm = true, ogv = true,
}

local function normalize_path(path)
    return (tostring(path or ""):gsub("\\", "/"):lower())
end

local function is_url(path)
    return type(path) == "string" and path:match("^%a[%w+.-]*://") ~= nil
end

local function file_basename(path)
    return (tostring(path or ""):gsub("\\", "/"):match("([^/]+)$")) or ""
end

local function split_dir(path)
    local p = tostring(path or "")
    return p:match("^(.*)[/\\][^/\\]+$") or ""
end

local function file_ext(name)
    return (tostring(name or ""):match("%.([^.]+)$") or ""):lower()
end

local function is_video_path(path)
    return VIDEO_EXTS[file_ext(file_basename(path))] == true
end

local function local_file_exists(path)
    local info = utils.file_info(path)
    return type(info) == "table" and info.is_file == true
end

local function path_usable(path)
    if type(path) ~= "string" or path == "" then
        return false
    end
    if is_url(path) then
        return true
    end
    return local_file_exists(path)
end

local function join_paths(...)
    local parts = { ... }
    local path = parts[1] or ""
    for index = 2, #parts do
        local part = parts[index]
        if type(part) == "string" and part ~= "" then
            path = utils.join_path(path, part)
        end
    end
    return path
end

local function read_json_file(path)
    local f = io.open(path, "rb")
    if not f then
        return nil
    end
    local raw = f:read("*a")
    f:close()
    if not raw or raw == "" then
        return nil
    end
    local value = utils.parse_json(raw)
    if type(value) ~= "table" then
        return nil
    end
    return value
end

local function write_json_file(path, data)
    local raw = utils.format_json(data)
    if not raw then
        return false
    end
    local tmp = path .. ".tmp"
    local f = io.open(tmp, "wb")
    if f then
        f:write(raw)
        f:close()
        os.remove(path)
        if os.rename(tmp, path) then
            return true
        end
        os.remove(tmp)
    end
    f = io.open(path, "wb")
    if not f then
        return false
    end
    f:write(raw)
    f:close()
    return true
end

-- ============================================================
-- Season folders, episode numbers and next episodes
-- ============================================================

local function is_season_dir_name(name)
    local s = tostring(name or "")
    if s == "" then
        return false
    end
    local l = s:lower()
    if l:match("^season[%s_%-]*%d+$") or l:match("^s%d%d?$") then
        return true
    end
    if s:find("Сезон", 1, true) or s:find("сезон", 1, true) or s:find("СЕЗОН", 1, true) then
        if s:match("%d+") and #s <= 20 then
            return true
        end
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
        season = nil,
        episode = nil,
    }

    if parent ~= "" and is_season_dir_name(parent_name) then
        info.season_dir = parent
        local up = split_dir(parent)
        info.show_dir = up ~= "" and up or parent
        info.season = season_number(parent_name)
    end

    local name = file_basename(path):lower()
    local s, e = name:match("s(%d%d?)[%s_.%-]*e(%d%d?%d?)")
    if not s then
        s, e = name:match("(%d%d?)x(%d%d?)")
    end
    if s and e then
        info.season = tonumber(s) or info.season
        info.episode = tonumber(e)
    end
    if not info.episode then
        local ep = name:match("[%s_%-]e(%d%d?%d?)")
            or name:match("[%s_%-]ep(%d%d?%d?)")
            or name:match("%[(%d%d?%d?)%]")
            or name:match("[%s_%-](%d%d)%s*[%(%[]")
            or name:match("[%s_%-](%d%d%d)%s*[%(%[]")
            or name:match("%s%-%s(%d%d?%d?)%s*%.")
            or name:match("%s%-%s(%d%d?%d?)%s*$")
        if ep then
            info.episode = tonumber(ep)
        end
    end
    return info
end

local function episode_label(path)
    local info = parse_episode_info(path)
    if info.episode then
        if info.season then
            return string.format("S%02dE%02d", info.season, info.episode)
        end
        return string.format("E%02d", info.episode)
    end
    if info.season then
        return string.format("S%02d", info.season)
    end
    local name = file_basename(path)
    return (name:gsub("%.[^.]+$", ""))
end

local function is_extra_file(name)
    local l = tostring(name or ""):lower()
    local plain = {
        "ncop", "nced", "creditless", "textless", "clean opening", "clean ending",
        "clean op", "clean ed", "trailer", "teaser", "preview",
    }
    for _, word in ipairs(plain) do
        if l:find(word, 1, true) then
            return true
        end
    end
    return l:find("%f[%a]pv%d*%f[%A]") ~= nil
        or l:find("%f[%a]cm%d*%f[%A]") ~= nil
        or l:find("%f[%a]menu%f[%A]") ~= nil
end

local function pad_digits(s)
    return (s:gsub("%d+", function(d)
        if #d < 12 then
            return string.rep("0", 12 - #d) .. d
        end
        return d
    end))
end

local function natural_less(a, b)
    local na = file_basename(a):lower()
    local nb = file_basename(b):lower()
    local pa, pb = pad_digits(na), pad_digits(nb)
    if pa == pb then
        return na < nb
    end
    return pa < pb
end

local scan_cache = {}

local function list_episode_files(dir)
    if scan_cache[dir] then
        return scan_cache[dir]
    end

    local out = {}
    local entries = dir ~= "" and utils.readdir(dir, "files") or nil
    if entries then
        for _, name in ipairs(entries) do
            if is_video_path(name) and not is_extra_file(name) then
                out[#out + 1] = utils.join_path(dir, name)
            end
        end
    end
    table.sort(out, natural_less)
    scan_cache[dir] = out
    return out
end

local function is_after_season(candidate_dir, current_dir)
    local current_name = file_basename(current_dir)
    local candidate_name = file_basename(candidate_dir)
    local current_num = season_number(current_name)
    local candidate_num = season_number(candidate_name)
    if current_num and candidate_num and current_num ~= candidate_num then
        return candidate_num > current_num
    end
    return natural_less(current_name, candidate_name)
end

local function find_next_episode(path)
    if type(path) ~= "string" or path == "" or is_url(path) then
        return nil
    end

    local info = parse_episode_info(path)
    local files = list_episode_files(info.season_dir)
    local key = normalize_path(path)

    for index, item in ipairs(files) do
        if normalize_path(item) == key then
            if files[index + 1] then
                return files[index + 1]
            end

            if info.season_dir ~= info.show_dir and info.show_dir ~= "" then
                local dirs = utils.readdir(info.show_dir, "dirs") or {}
                local seasons = {}
                for _, name in ipairs(dirs) do
                    if is_season_dir_name(name) then
                        seasons[#seasons + 1] = utils.join_path(info.show_dir, name)
                    end
                end
                table.sort(seasons, function(a, b)
                    local na = season_number(file_basename(a))
                    local nb = season_number(file_basename(b))
                    if na and nb and na ~= nb then
                        return na < nb
                    end
                    return natural_less(a, b)
                end)
                for _, season_dir in ipairs(seasons) do
                    if normalize_path(season_dir) ~= normalize_path(info.season_dir)
                        and is_after_season(season_dir, info.season_dir) then
                        local list = list_episode_files(season_dir)
                        if #list > 0 then
                            return list[1]
                        end
                    end
                end
            end
            return nil
        end
    end
    return nil
end

-- ============================================================
-- Find relocated files under library_roots
-- ============================================================

local LIBRARY_ROOTS = {}
do
    for item in tostring(options.library_roots or ""):gmatch("[^,;]+") do
        local root = trim(item)
        if root ~= "" then
            LIBRARY_ROOTS[#LIBRARY_ROOTS + 1] = expand_path(root)
        end
    end
end

local resolve_cache = {}

local function recursive_find_by_name(base)
    local wanted = base:lower()
    for _, root in ipairs(LIBRARY_ROOTS) do
        local queue = { { path = root, depth = 0 } }
        local head = 1
        local visited = 0
        while head <= #queue and visited < 600 do
            local item = queue[head]
            head = head + 1
            visited = visited + 1
            local entries = utils.readdir(item.path, "normal")
            if entries then
                for _, name in ipairs(entries) do
                    local full = utils.join_path(item.path, name)
                    local info = utils.file_info(full)
                    if type(info) == "table" then
                        if info.is_file and name:lower() == wanted then
                            return full
                        elseif info.is_dir and item.depth < 3 then
                            queue[#queue + 1] = { path = full, depth = item.depth + 1 }
                        end
                    end
                end
            end
        end
    end
    return nil
end

local function resolve_missing_path(path)
    local base = file_basename(path)
    if base == "" then
        return nil
    end

    local parent = split_dir(path)
    local parent_name = file_basename(parent)
    local season_comp = nil
    local show_comp = parent_name
    if parent_name ~= "" and is_season_dir_name(parent_name) then
        season_comp = parent_name
        show_comp = file_basename(split_dir(parent))
    end

    local candidates = {}
    for _, root in ipairs(LIBRARY_ROOTS) do
        if show_comp ~= "" then
            if season_comp then
                candidates[#candidates + 1] = join_paths(root, show_comp, season_comp, base)
            end
            candidates[#candidates + 1] = join_paths(root, show_comp, base)
        end
        candidates[#candidates + 1] = join_paths(root, base)
    end

    for _, candidate in ipairs(candidates) do
        if local_file_exists(candidate) then
            return candidate
        end
    end

    if #LIBRARY_ROOTS > 0 then
        return recursive_find_by_name(base)
    end
    return nil
end

local function resolve_path(path)
    if path_usable(path) then
        return path
    end
    if type(path) ~= "string" or path == "" or is_url(path) then
        return nil
    end

    local key = normalize_path(path)
    if resolve_cache[key] ~= nil then
        return resolve_cache[key] or nil
    end

    local found = resolve_missing_path(path)
    resolve_cache[key] = found or false
    return found
end

-- ============================================================
-- Progress database
-- ============================================================

local entries = {}
local legacy_migrated = false
local current_path = nil
local current_pos = nil
local current_dur = nil
local pending_resume = nil
local startup_saw_file = false
local auto_load_started = false
local switching_files = false
local suppress_current_progress = false
local queued_next_path = nil
local previous_path = nil

local function threshold()
    local value = tonumber(options.end_threshold_seconds) or 5
    if value < 0 then
        value = 0
    end
    return value
end

local function make_entry(path, position, duration, updated)
    local pos = tonumber(position) or 0
    local dur = tonumber(duration) or 0
    return {
        path = path,
        position = pos,
        duration = dur,
        updated = tonumber(updated) or os.time(),
        finished = dur > 0 and pos >= dur - threshold(),
    }
end

local function get_entry(path)
    return entries[normalize_path(path)]
end

local function save_db()
    local limit = math.max(10, tonumber(options.max_entries) or 300)
    local list = {}
    for _, entry in pairs(entries) do
        list[#list + 1] = entry
    end

    if #list > limit then
        table.sort(list, function(a, b)
            return (tonumber(a.updated) or 0) > (tonumber(b.updated) or 0)
        end)
        local kept = {}
        for index = 1, limit do
            local entry = list[index]
            if entry then
                kept[normalize_path(entry.path)] = entry
            end
        end
        if current_path and entries[normalize_path(current_path)] then
            kept[normalize_path(current_path)] = entries[normalize_path(current_path)]
        end
        entries = kept
    end

    return write_json_file(STATE_FILE, {
        version = 2,
        legacy_migrated = legacy_migrated,
        entries = entries,
    })
end

local function delete_entry(path)
    entries[normalize_path(path)] = nil
end

local function migrate_entry_paths()
    local changed = false
    local snapshot = {}
    for _, entry in pairs(entries) do
        snapshot[#snapshot + 1] = entry
    end

    for _, entry in ipairs(snapshot) do
        local old_key = normalize_path(entry.path)
        local resolved = resolve_path(entry.path)
        if resolved and normalize_path(resolved) ~= old_key then
            entries[old_key] = nil
            entry.path = resolved
            local new_key = normalize_path(resolved)
            local existing = entries[new_key]
            if not existing or (tonumber(entry.updated) or 0) >= (tonumber(existing.updated) or 0) then
                entries[new_key] = entry
            end
            changed = true
        end
    end
    return changed
end

local function load_db()
    local raw = read_json_file(STATE_FILE)
    if type(raw) == "table" then
        if type(raw.entries) == "table" then
            for key, entry in pairs(raw.entries) do
                if type(entry) == "table" and type(entry.path) == "string" then
                    entries[normalize_path(entry.path or key)] = entry
                end
            end
            legacy_migrated = raw.legacy_migrated == true
        elseif type(raw.path) == "string" then
            -- Legacy single-entry last_watched.json format.
            entries[normalize_path(raw.path)] = make_entry(raw.path, raw.position, raw.duration, raw.updated)
            legacy_migrated = false
        end
    end

    if LEGACY_STATE_FILE and not legacy_migrated then
        local legacy = read_json_file(LEGACY_STATE_FILE)
        if type(legacy) == "table" and type(legacy.path) == "string" then
            local key = normalize_path(legacy.path)
            if not entries[key] then
                entries[key] = make_entry(legacy.path, legacy.position, legacy.duration, legacy.updated)
            end
        end
        legacy_migrated = true
    end

    local changed = migrate_entry_paths()
    if changed or (LEGACY_STATE_FILE and legacy_migrated) then
        save_db()
    end
end

local function update_progress(path, position, duration, finished_override)
    if type(path) ~= "string" or path == "" then
        return false
    end
    local pos = tonumber(position)
    if pos == nil then
        return false
    end
    local dur = tonumber(duration) or 0
    if dur <= 0 then
        local old = get_entry(path)
        dur = old and tonumber(old.duration) or 0
    end

    local entry = get_entry(path) or make_entry(path, pos, dur, os.time())
    entry.path = path
    entry.position = pos
    entry.duration = dur
    entry.updated = os.time()
    if finished_override ~= nil then
        entry.finished = finished_override
    else
        entry.finished = dur > 0 and pos >= dur - threshold()
    end
    entries[normalize_path(path)] = entry
    return true
end

-- ============================================================
-- Save the current position
-- ============================================================

local function save_current_state(pos_override, finished_override)
    if suppress_current_progress then
        return false
    end
    if type(current_path) ~= "string" or current_path == "" then
        return false
    end

    local pos = tonumber(pos_override)
    if pos == nil then
        pos = get_number("time-pos", nil)
    end
    if pos == nil then
        pos = current_pos
    end
    if pos == nil then
        return false
    end

    -- Use the stored duration for the current file. During automatic
    -- transitions a fresh duration property may already refer to
    -- the next episode.
    local dur = tonumber(current_dur) or 0
    if dur <= 0 then
        dur = get_number("duration", 0) or 0
    end
    if dur and dur > 0 then
        current_dur = dur
    end

    current_pos = pos
    update_progress(current_path, pos, current_dur or 0, finished_override)
    return save_db()
end

local function apply_pending_resume()
    if not pending_resume then
        return
    end

    local path = mp.get_property("path") or ""
    if normalize_path(path) ~= normalize_path(pending_resume.path) then
        return
    end

    local resume = pending_resume
    pending_resume = nil

    local target = tonumber(resume.position) or 0
    local duration = tonumber(get_number("duration", 0)) or tonumber(resume.duration) or 0
    local threshold_value = threshold()

    if resume.force_start or target <= 0 or (duration > 0 and target >= duration - threshold_value) then
        target = 0
    end

    if target > 0 then
        mp.commandv("seek", string.format("%.3f", target), "absolute+exact")
    else
        mp.commandv("seek", "0", "absolute")
    end
end

local function load_episode(path, position, duration, notice)
    if type(path) ~= "string" or path == "" then
        return false
    end
    if notice then
        mp.osd_message(notice, 2500)
    end
    pending_resume = {
        path = path,
        position = tonumber(position) or 0,
        duration = tonumber(duration) or 0,
        force_start = false,
    }
    local _, err = mp.command_native({ "loadfile", path, "replace" })
    if err then
        pending_resume = nil
        mp.msg.error("Failed to open video")
        return false
    end
    return true
end

local function target_for_path(path)
    local entry = get_entry(path)
    if not entry then
        return nil, nil
    end
    local dur = tonumber(entry.duration) or 0
    local pos = tonumber(entry.position) or 0
    if entry.finished or (dur > 0 and pos >= dur - threshold()) then
        return 0, dur
    end
    if pos <= 0 then
        return 0, dur
    end
    return pos, dur
end

local function play_next_episode(from_path)
    local source = from_path or current_path
    if type(source) ~= "string" or source == "" then
        return false
    end
    local next_path = find_next_episode(source)
    if not next_path then
        mp.osd_message(tr("Следующей серии нет", "No next episode"), 2000)
        return false
    end
    local pos, dur = target_for_path(next_path)
    return load_episode(next_path, pos, dur, tr("Следующая серия: ", "Next episode: ") .. episode_label(next_path))
end

-- ============================================================
-- Select the startup file
-- ============================================================

local function sorted_entries()
    local list = {}
    for _, entry in pairs(entries) do
        if type(entry) == "table" and type(entry.path) == "string" then
            list[#list + 1] = entry
        end
    end
    table.sort(list, function(a, b)
        return (tonumber(a.updated) or 0) > (tonumber(b.updated) or 0)
    end)
    return list
end

local function is_unfinished(entry)
    local dur = tonumber(entry.duration) or 0
    local pos = tonumber(entry.position) or 0
    if entry.finished then
        return false
    end
    return not (dur > 0 and pos >= dur - threshold())
end

local function last_history_candidate()
    local f = io.open(HISTORY_FILE, "rb")
    if not f then
        return nil
    end
    local raw = f:read("*a") or ""
    f:close()

    local candidates = {}
    for line in raw:gmatch("[^\r\n]+") do
        local obj = utils.parse_json(line)
        if type(obj) == "table" and type(obj.path) == "string" and obj.path ~= "" then
            candidates[#candidates + 1] = obj.path
        end
    end

    for index = #candidates, 1, -1 do
        local resolved = resolve_path(candidates[index])
        if resolved then
            return resolved
        end
    end
    return nil
end

local function startup_candidate()
    local list = sorted_entries()

    -- 1. Resume the last file if unfinished.
    if list[1] then
        local latest = list[1]
        local latest_path = resolve_path(latest.path)
        if latest_path then
            if is_unfinished(latest) then
                return { path = latest_path, position = latest.position, duration = latest.duration, from_state = true }
            end

            -- 2. Try the next episode after a completed one.
            local next_path = find_next_episode(latest_path)
            if next_path then
                local next_entry = get_entry(next_path)
                if next_entry then
                    local npos, ndur = target_for_path(next_path)
                    return { path = next_path, position = npos, duration = ndur, from_state = true }
                end
                return { path = next_path, position = nil, duration = nil, from_state = false }
            end
        end
    end

    -- 3. Otherwise look for another unfinished file.
    for index, entry in ipairs(list) do
        local resolved = resolve_path(entry.path)
        if resolved and is_unfinished(entry) then
            return { path = resolved, position = entry.position, duration = entry.duration, from_state = true }
        end
    end

    -- 4. Restart the last completed file.
    for _, entry in ipairs(list) do
        local resolved = resolve_path(entry.path)
        if resolved then
            return { path = resolved, position = 0, duration = entry.duration, from_state = true }
        end
    end

    -- 5. Fall back to mpv history with watch-later positions.
    local history_path = last_history_candidate()
    if history_path then
        return { path = history_path, position = nil, duration = nil, from_state = false }
    end
    return nil
end

-- ============================================================
-- Resume menu
-- ============================================================

local menu = {
    visible = false,
    items = {},
    selected = 1,
    bindings_added = false,
}

local function format_time(seconds)
    local total = math.max(0, math.floor(tonumber(seconds) or 0))
    local h = math.floor(total / 3600)
    local m = math.floor((total % 3600) / 60)
    local s = total % 60
    if h > 0 then
        return string.format("%d:%02d:%02d", h, m, s)
    end
    return string.format("%d:%02d", m, s)
end

local function progress_bar(ratio)
    local width = 10
    local filled = math.floor(math.max(0, math.min(1, ratio)) * width + 0.5)
    return "[" .. string.rep("#", filled) .. string.rep(".", width - filled) .. "]"
end

local function build_menu_items()
    local groups = {}
    for _, entry in pairs(entries) do
        if type(entry) == "table" and type(entry.path) == "string" then
            local resolved = resolve_path(entry.path)
            if resolved and is_video_path(resolved) then
                local info = parse_episode_info(resolved)
                local gkey = normalize_path(info.show_dir)
                local group = groups[gkey]
                if not group then
                    group = {
                        show_dir = info.show_dir,
                        title = file_basename(info.show_dir),
                        entries = {},
                        updated = 0,
                    }
                    if group.title == "" then
                        group.title = tr("Видео", "Video")
                    end
                    groups[gkey] = group
                end
                local copy = {}
                for k, v in pairs(entry) do
                    copy[k] = v
                end
                copy.path = resolved
                copy.finished = entry.finished == true
                    or ((tonumber(entry.duration) or 0) > 0
                        and (tonumber(entry.position) or 0) >= (tonumber(entry.duration) or 0) - threshold())
                group.entries[#group.entries + 1] = copy
                local updated = tonumber(entry.updated) or 0
                if updated > group.updated then
                    group.updated = updated
                end
            end
        end
    end

    local items = {}
    for _, group in pairs(groups) do
        table.sort(group.entries, function(a, b)
            return (tonumber(a.updated) or 0) > (tonumber(b.updated) or 0)
        end)
        group.active = group.entries[1]
        for _, entry in ipairs(group.entries) do
            if not entry.finished then
                group.active = entry
                break
            end
        end
        group.next_path = find_next_episode(group.active.path)
        items[#items + 1] = group
    end

    table.sort(items, function(a, b)
        return (tonumber(a.updated) or 0) > (tonumber(b.updated) or 0)
    end)

    local limit = math.max(1, tonumber(options.menu_limit) or 12)
    while #items > limit do
        table.remove(items)
    end
    return items
end

local function close_menu()
    if not menu.visible and not menu.bindings_added then
        return
    end
    menu.visible = false
    mp.osd_message("", 0)
    for _, binding in ipairs({
        { "UP", "resume-last-menu-up" },
        { "DOWN", "resume-last-menu-down" },
        { "ENTER", "resume-last-menu-enter" },
        { "RIGHT", "resume-last-menu-next" },
        { "DEL", "resume-last-menu-delete" },
        { "ESC", "resume-last-menu-close" },
    }) do
        mp.remove_key_binding(binding[2])
    end
    menu.bindings_added = false
end

local function draw_menu()
    if not menu.visible then
        return
    end

    menu.items = build_menu_items()
    if #menu.items == 0 then
        menu.selected = 1
    else
        menu.selected = math.max(1, math.min(#menu.items, menu.selected))
    end

    local lines = {
        tr("ПРОДОЛЖИТЬ ПРОСМОТР", "CONTINUE WATCHING"),
        tr("↑/↓ — выбор   Enter — смотреть   → — следующая серия   Del — убрать   Esc — закрыть", "↑/↓ Select   Enter Play   → Next episode   Del Remove   Esc Close"),
        "----------------------------------------------------------------",
    }

    if #menu.items == 0 then
        lines[#lines + 1] = tr("История просмотров пока пуста.", "No viewing history yet.")
    else
        for index, item in ipairs(menu.items) do
            local entry = item.active
            local marker = index == menu.selected and "▶ " or "  "
            local label = episode_label(entry.path)
            local dur = tonumber(entry.duration) or 0
            local pos = tonumber(entry.position) or 0
            local row
            if entry.finished then
                if item.next_path then
                    row = string.format(tr("%s%s — %s досмотрен → %s", "%s%s — %s finished → %s"), marker, item.title, label, episode_label(item.next_path))
                else
                    row = string.format(tr("%s%s — %s досмотрен", "%s%s — %s finished"), marker, item.title, label)
                end
            else
                local ratio = dur > 0 and math.max(0, math.min(1, pos / dur)) or 0
                row = string.format("%s%s — %s  %s %d%%  (%s / %s)",
                    marker, item.title, label, progress_bar(ratio),
                    math.floor(ratio * 100), format_time(pos), format_time(dur))
            end
            lines[#lines + 1] = row
        end
        lines[#lines + 1] = "----------------------------------------------------------------"
        local item = menu.items[menu.selected]
        if item then
            local entry = item.active
            lines[#lines + 1] = string.format(tr("Файл: %s", "File: %s"), file_basename(entry.path))
            if item.next_path then
                lines[#lines + 1] = string.format(tr("Следующая серия: %s", "Next episode: %s"), file_basename(item.next_path))
            end
        end
    end

    mp.osd_message(table.concat(lines, "\n"), 3600)
end

local menu_actions

local function add_menu_bindings()
    if menu.bindings_added then
        return
    end
    mp.add_forced_key_binding("UP", "resume-last-menu-up", function()
        if menu.visible then
            menu.selected = math.max(1, menu.selected - 1)
            draw_menu()
        end
    end)
    mp.add_forced_key_binding("DOWN", "resume-last-menu-down", function()
        if menu.visible then
            menu.selected = math.min(math.max(1, #menu.items), menu.selected + 1)
            draw_menu()
        end
    end)
    mp.add_forced_key_binding("ENTER", "resume-last-menu-enter", function()
        if menu.visible then
            menu_actions.play_selected()
        end
    end)
    mp.add_forced_key_binding("RIGHT", "resume-last-menu-next", function()
        if menu.visible then
            menu_actions.next_selected()
        end
    end)
    mp.add_forced_key_binding("DEL", "resume-last-menu-delete", function()
        if menu.visible then
            menu_actions.delete_selected()
        end
    end)
    mp.add_forced_key_binding("ESC", "resume-last-menu-close", function()
        if menu.visible then
            close_menu()
        end
    end)
    menu.bindings_added = true
end

local function toggle_menu()
    if menu.visible then
        close_menu()
        return
    end
    scan_cache = {}
    menu.items = build_menu_items()
    menu.selected = 1
    menu.visible = true
    add_menu_bindings()
    draw_menu()
end

menu_actions = {
    play_selected = function()
        local item = menu.items[menu.selected]
        if not item or not item.active then
            return
        end
        local entry = item.active
        local target = entry.path
        local pos = tonumber(entry.position) or 0
        local dur = tonumber(entry.duration) or 0

        if entry.finished then
            if item.next_path then
                local npos, ndur = target_for_path(item.next_path)
                if npos == nil then
                    npos, ndur = 0, 0
                end
                pending_resume = { path = item.next_path, position = npos, duration = ndur }
                target = item.next_path
            else
                pending_resume = { path = entry.path, position = 0, duration = dur }
            end
        else
            pending_resume = { path = entry.path, position = pos, duration = dur }
        end

        close_menu()
        local _, err = mp.command_native({ "loadfile", target, "replace" })
        if err then
            pending_resume = nil
            mp.msg.error("Failed to open video")
        end
    end,

    next_selected = function()
        local item = menu.items[menu.selected]
        if not item or not item.active then
            return
        end
        local next_path = item.next_path or find_next_episode(item.active.path)
        if not next_path then
            mp.osd_message(tr("Следующей серии нет", "No next episode"), 2000)
            return
        end
        local npos, ndur = target_for_path(next_path)
        if npos == nil then
            npos, ndur = 0, 0
        end
        pending_resume = { path = next_path, position = npos, duration = ndur }
        close_menu()
        local _, err = mp.command_native({ "loadfile", next_path, "replace" })
        if err then
            pending_resume = nil
            mp.msg.error("Failed to open video")
        end
    end,

    delete_selected = function()
        local item = menu.items[menu.selected]
        if not item or not item.active then
            return
        end
        local show_dir = parse_episode_info(item.active.path).show_dir
        local to_remove = {}
        for key, entry in pairs(entries) do
            if type(entry) == "table" and type(entry.path) == "string" then
                local resolved = resolve_path(entry.path) or entry.path
                if normalize_path(parse_episode_info(resolved).show_dir) == normalize_path(show_dir) then
                    to_remove[#to_remove + 1] = key
                end
            end
        end
        for _, key in ipairs(to_remove) do
            entries[key] = nil
        end
        if current_path and normalize_path(parse_episode_info(current_path).show_dir) == normalize_path(show_dir) then
            -- Prevent the next periodic save from restoring a current
            -- item that was explicitly removed from history.
            suppress_current_progress = true
        end
        save_db()
        draw_menu()
    end,
}

-- ============================================================
-- mpv events
-- ============================================================

mp.observe_property("time-pos", "number", function(_, value)
    if switching_files then
        return
    end
    if type(value) == "number" and value >= 0 then
        current_pos = value
    end
end)

mp.observe_property("duration", "number", function(_, value)
    if switching_files then
        return
    end
    if type(value) == "number" and value > 0 then
        current_dur = value
    end
end)

mp.register_event("start-file", function()
    startup_saw_file = true
    switching_files = true
end)

local function queue_next_if_needed()
    queued_next_path = nil
    if not options.auto_next then
        return
    end
    if type(current_path) ~= "string" or current_path == "" or is_url(current_path) then
        return
    end

    local playlist_pos = get_number("playlist-pos", -1)
    local playlist_count = get_number("playlist-count", 0)
    if playlist_pos >= 0 and playlist_count > 0 and playlist_pos + 1 < playlist_count then
        -- Respect the existing queue, including earlier appends
        -- and user playlists.
        return
    end

    local next_path = find_next_episode(current_path)
    if not next_path then
        return
    end

    -- Queue the next episode before EOF so mpv can advance
    -- without exiting between files.
    local _, err = mp.command_native({ "loadfile", next_path, "append" })
    if err then
        mp.msg.error("Failed to queue next episode")
        return
    end
    queued_next_path = next_path
end

mp.register_event("file-loaded", function()
    switching_files = false
    current_path = mp.get_property("path")
    suppress_current_progress = false
    current_pos = get_number("time-pos", nil)
    current_dur = get_number("duration", nil)
    if current_dur and current_dur <= 0 then
        current_dur = nil
    end
    if pending_resume then
        pending_resume.force_start = false
    end
    apply_pending_resume()
    if menu.visible then
        close_menu()
    end
    queue_next_if_needed()
end)

mp.register_event("end-file", function(event)
    local reason = type(event) == "table" and event.reason or ""
    local path = current_path
    previous_path = reason == "stop" and not suppress_current_progress and path or nil
    local queued = queued_next_path
    queued_next_path = nil

    if reason == "eof" then
        if path then
            local dur = get_number("duration", 0)
            if dur and dur > 0 then
                current_dur = dur
            end
            save_current_state(current_dur or current_pos or 0, true)
        end

        if options.auto_next and path and queued then
            local pos, dur = target_for_path(queued)
            pending_resume = {
                path = queued,
                position = pos or 0,
                duration = dur or 0,
            }
            mp.osd_message(tr("Следующая серия: ", "Next episode: ") .. episode_label(queued), 2500)
        end
        switching_files = true
        return
    end

    if path then
        local pos = get_number("time-pos", nil)
        if pos == nil then
            pos = current_pos
        end
        save_current_state(pos, nil)
    end
    switching_files = true
end)

mp.register_event("shutdown", function()
    if current_path and not switching_files then
        save_current_state(get_number("time-pos", current_pos), nil)
    end
end)

mp.register_script_message("better-mpv-outro-complete", function(source, target)
    if previous_path ~= source or current_path ~= target then return end
    previous_path = nil
    local entry = get_entry(source)
    if entry then
        update_progress(source, entry.duration, entry.duration, true)
        save_db()
    end
end)

mp.register_script_message("next-episode", function()
    play_next_episode(current_path)
end)

local function periodic_save()
    if current_path and not switching_files then
        save_current_state(nil, nil)
    end
end

load_db()

local save_interval = math.max(0.5, (tonumber(options.save_interval_ms) or 2000) / 1000)
mp.add_periodic_timer(save_interval, periodic_save)

local function try_autoload()
    if auto_load_started or not options.autoload then
        return
    end
    auto_load_started = true

    if startup_saw_file then
        return
    end

    local path = mp.get_property("path")
    if type(path) == "string" and path ~= "" then
        return
    end
    local count = get_number("playlist-count", 0)
    if count and count > 0 then
        return
    end

    local candidate = startup_candidate()
    if not candidate then
        mp.msg.info("No previous video found to resume")
        return
    end

    if candidate.from_state then
        pending_resume = {
            path = candidate.path,
            position = candidate.position or 0,
            duration = candidate.duration or 0,
            force_restart = not is_unfinished({ position = candidate.position, duration = candidate.duration, finished = false }),
        }
    else
        pending_resume = nil
    end

    mp.msg.info("Opening previous video")
    local _, err = mp.command_native({ "loadfile", candidate.path, "replace" })
    if err then
        pending_resume = nil
        mp.msg.error("Failed to open previous video")
    end
end

local menu_key = trim(options.menu_key)
mp.add_key_binding(menu_key ~= "" and menu_key or nil, "resume-last-menu", toggle_menu)

if options.autoload then
    local delay = math.max(50, tonumber(options.autoload_delay_ms) or 800)
    mp.add_timeout(delay / 1000, try_autoload)
end
