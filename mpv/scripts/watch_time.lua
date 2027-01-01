-- Track actual playback time for the viewing calendar.
--
-- Write cumulative daily counters to ~~state/watch_time.jsonl.
-- Exclude pauses, buffering, seeks and idle time. Counting
-- continues while the control center is closed.
-- Track local files only. Remote URLs cannot be matched
-- to episodes in the local library.
-- The app imports events into viewing.sqlite3 and checks
-- user-data/better_mpv/watch_time to avoid duplicate live samples.

local mp = require "mp"
local utils = require "mp.utils"

local options = {
    enabled = true,
    flush_interval = 5,
    ledger_file = "",
}

local ok_options, options_mod = pcall(require, "mp.options")
if ok_options and options_mod and options_mod.read_options then
    options_mod.read_options(options, "watch_time")
end

local function trim(value)
    return (tostring(value or ""):match("^%s*(.-)%s*$")) or ""
end

local function expand_path(path)
    local ok, result = pcall(mp.command_native, { "expand-path", path })
    if ok and type(result) == "string" and result ~= "" then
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

if not options.enabled then
    return
end

local LEDGER = option_path(options.ledger_file, "~~state/watch_time.jsonl")
local FLUSH_INTERVAL = math.max(1, tonumber(options.flush_interval) or 5)
local CHECKPOINT_LIMIT = 60
local PID = (utils.getpid and utils.getpid()) or 0
local counter = 0

local parent_dir = LEDGER:match("^(.*)[/\\][^/\\]+$")
if parent_dir and parent_dir ~= "" and utils.mkdir then
    local ok, err = pcall(utils.mkdir, parent_dir)
    if not ok then
        mp.msg.warn("watch_time: cannot create ledger directory")
    end
end

-- Tell the app that mpv owns timekeeping so it can disable
-- the fallback live sampler for this session.
pcall(mp.set_property_native, "user-data/better_mpv/watch_time", true)

local session = nil
local previous = nil

local function get_bool(name)
    local ok, value = pcall(mp.get_property_native, name)
    return ok and value == true
end

local function get_number(name)
    local ok, value = pcall(mp.get_property_native, name)
    if ok and type(value) == "number" and value == value
            and value ~= math.huge and value ~= -math.huge then
        return value
    end
    return nil
end

local function get_string(name)
    local ok, value = pcall(mp.get_property_native, name)
    if ok and type(value) == "string" then
        return value
    end
    return ""
end

local function round_number(value, digits)
    if type(value) ~= "number" or value ~= value
            or value == math.huge or value == -math.huge then
        return 0
    end
    local power = 10 ^ (digits or 3)
    return math.floor(value * power + 0.5) / power
end

local function local_day(timestamp)
    local ok, value = pcall(os.date, "%Y-%m-%d", timestamp or os.time())
    return ok and value or "1970-01-01"
end

local function new_session_id()
    counter = counter + 1
    return string.format("%d-%d-%d", os.time(), PID, counter)
end

local function is_url(path)
    return type(path) == "string" and path:match("^%a[%w+.-]*://") ~= nil
end

local function near_end(session)
    if not session then
        return false
    end
    local duration = tonumber(session.duration) or 0
    local position = tonumber(session.position) or 0
    if duration <= 0 then
        return false
    end
    return position >= duration - math.min(5, duration * 0.05)
end

local function emit_event(session, finished, outro_complete)
    if not session or session.seconds < 1 then
        return true
    end
    local at = os.time()
    local days = {}
    for day, seconds in pairs(session.days) do
        days[day] = round_number(seconds, 3)
    end
    local event = {
        v = 1,
        id = session.id,
        path = session.path,
        started = session.started or at,
        at = at,
        total = round_number(session.seconds, 3),
        days = days,
        checkpoints = session.checkpoints,
        eof = finished == true or session.eof == true,
        outro_complete = outro_complete,
        finished = finished == true or session.eof == true or outro_complete == true or near_end(session),
        position = round_number(session.position or 0, 3),
        duration = round_number(session.duration or 0, 3),
    }
    local raw = utils.format_json(event)
    if not raw then
        mp.msg.warn("watch_time: cannot serialize session event")
        return false
    end
    local handle = io.open(LEDGER, "ab")
    if not handle then
        return false
    end
    handle:write(raw, "\n")
    handle:close()
    session.sent_seconds = session.seconds
    session.checkpoints = {}
    return true
end

local function close_session(finished)
    if not session then
        return
    end
    if session.seconds >= 1 then
        emit_event(session, finished)
    end
    session = nil
end

local function start_session(path)
    if type(path) ~= "string" or path == "" or is_url(path) then
        session = nil
        return
    end
    session = {
        id = new_session_id(),
        path = path,
        started = nil,
        seconds = 0,
        days = {},
        checkpoints = {},
        position = 0,
        duration = 0,
        sent_seconds = 0,
        eof = false,
        last_time = mp.get_time(),
        last_pos = nil,
    }
end

local function tick()
    if not session then
        return
    end
    local now = mp.get_time()
    local dt = now - (session.last_time or now)
    session.last_time = now
    if dt < 0 or dt > 10 then
        dt = 0
    end

    local pos = get_number("time-pos")
    local dur = get_number("duration")
    if dur and dur > 0 then
        session.duration = dur
    end
    if pos ~= nil and pos >= 0 then
        session.position = pos
    end
    session.eof = get_bool("eof-reached")

    local active = pos ~= nil and not get_bool("pause")
        and not get_bool("core-idle")
        and not get_bool("idle-active")
        and not get_bool("paused-for-cache")
        and not get_bool("seeking")
        and not session.eof
    local speed = get_number("speed") or 1.0

    local credit = 0
    if active and pos ~= nil and speed > 0 and dt > 0 then
        if session.last_pos ~= nil then
            local delta = pos - session.last_pos
            local limit = dt * math.max(1.0, speed) * 2.5 + 0.75
            if delta > 0 and delta <= limit then
                credit = dt
            end
        end
    end
    if pos ~= nil then
        session.last_pos = pos
    end

    if credit > 0 then
        local stamp = os.time()
        if not session.started then
            session.started = stamp
        end
        local day = local_day(stamp)
        session.days[day] = (session.days[day] or 0) + credit
        session.seconds = session.seconds + credit
        -- A recording preference can change between writes. Keep the final
        -- cumulative value for each second of this batch, bounded on I/O failure.
        local points = session.checkpoints
        local point = points[#points]
        if not point or point[1] ~= stamp then
            if #points >= CHECKPOINT_LIMIT then
                table.remove(points, 1)
            end
            point = {stamp, day, 0}
            points[#points + 1] = point
        end
        point[3] = round_number(session.days[day], 3)
    end

    local dirty = session.seconds - (session.sent_seconds or 0)
    if dirty >= FLUSH_INTERVAL or #session.checkpoints >= CHECKPOINT_LIMIT
            or (dirty > 0 and (not active or get_bool("pause"))) then
        emit_event(session, false)
    end
end

mp.register_event("file-loaded", function()
    close_session(false)
    start_session(get_string("path"))
    if session then
        local pos = get_number("time-pos")
        if pos and pos >= 0 then
            session.position = pos
        end
        local dur = get_number("duration")
        if dur and dur > 0 then
            session.duration = dur
        end
        session.last_time = mp.get_time()
        session.last_pos = pos
    end
end)

mp.register_event("end-file", function(event)
    previous = nil
    if not session then
        return
    end
    local pos = get_number("time-pos")
    if pos and pos >= 0 then
        session.position = pos
    end
    local dur = get_number("duration")
    if dur and dur > 0 then
        session.duration = dur
    end
    local reason = type(event) == "table" and event.reason or ""
    if reason == "stop" then previous = session end
    close_session(reason == "eof")
end)

-- A successful file replacement is confirmed after end-file. Correct the same
-- cumulative counters so replaying the ledger cannot credit the skipped tail.
mp.register_script_message("better-mpv-outro-complete", function(source, target)
    if previous and previous.path == source and session and session.path == target then
        emit_event(previous, false, true)
        previous = nil
    end
end)

mp.register_event("shutdown", function()
    close_session(false)
end)

mp.add_periodic_timer(0.25, tick)
