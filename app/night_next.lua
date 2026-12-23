-- Loaded only in the player launched by the control center.
local mp = require 'mp'

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end

local utils = require 'mp.utils'
local plan, pending, timer
local remaining = 0

local function publish()
    mp.set_property_native('user-data/night-next', {
        seconds = remaining, label = pending and pending.label or ''
    })
end

local function cancel()
    plan = nil
    if timer then
        timer:kill()
        timer = nil
        mp.remove_key_binding('night-cancel')
        mp.remove_key_binding('night-play')
        mp.osd_message('', 0)
    end
    pending = nil
    remaining = 0
    publish()
end

local function play()
    local item = pending
    cancel()
    if not item or not mp.get_property_bool('idle-active') then return end
    if not utils.file_info(item.path) then
        mp.osd_message(tr('Файл следующей серии недоступен', 'Next episode file unavailable'))
        return
    end
    mp.command_native({name='loadfile', url=item.path, flags='replace',
                       options={start=tostring(item.position)}})
    mp.set_property_bool('pause', false)
end

local function display()
    publish()
    mp.osd_message(tr('Далее   ', 'Up next   ') .. pending.label .. '   ·   ' .. remaining ..
                   tr(' с\nEnter   Смотреть сейчас       Esc   Отмена', ' s\nEnter   Play now       Esc   Cancel'), 1.1)
end

mp.register_script_message('night-plan', function(current, path, label, position)
    if current ~= mp.get_property('path') then return end
    plan = path ~= '' and {path=path, label=label, position=tonumber(position) or 0} or nil
end)
mp.register_script_message('night-cancel', cancel)
mp.register_script_message('night-play', play)
mp.register_event('start-file', cancel)
mp.register_event('end-file', function(event)
    local item = plan
    plan = nil
    if event.reason ~= 'eof' or not item or mp.get_property_number('playlist-count', 0) > 1 then return end
    pending = item
    remaining = 8
    mp.add_forced_key_binding('ESC', 'night-cancel', cancel)
    mp.add_forced_key_binding('ENTER', 'night-play', play)
    display()
    timer = mp.add_periodic_timer(1, function()
        remaining = remaining - 1
        if remaining <= 0 then play() else display() end
    end)
end)
publish()
