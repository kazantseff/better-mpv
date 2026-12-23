-- Open GUI: запуск нативного центра управления better-mpv по клавише F9.
--
-- Открывает нативное окно PySide6 + Qt Quick (или поднимает уже открытое).
-- Python-интерпретатор с PySide6 и путь к main.py задаются в
-- script-opts/open_gui.conf (установщик прописывает pythonw из .venv проекта).

local mp = require "mp"

local function tr(ru, en)
    return mp.get_property("user-data/better_mpv/language") == "en" and en or ru
end

local utils = require "mp.utils"

local options = {
    enabled = true,
    key = "F9",
    python_exe = "pythonw",
    main_script = "~~/gui/main.py",
}

local ok, options_mod = pcall(require, "mp.options")
if ok and options_mod and options_mod.read_options then
    options_mod.read_options(options, "open_gui")
else
    mp.msg.warn("mp.options unavailable, using defaults")
end

local function trim(value)
    return (tostring(value or ""):match("^%s*(.-)%s*$")) or ""
end

local function expand_path(path)
    local ok_cmd, result = pcall(mp.command_native, { "expand-path", path })
    if ok_cmd and type(result) == "string" and result ~= "" then
        return result
    end
    return path
end

-- Standalone mpv can show localized messages before BetterMPV connects.
local language_file = io.open(expand_path("~~state/control_center/language.txt"), "r")
if language_file then
    local language = language_file:read("*l")
    language_file:close()
    if language == "en" or language == "ru" then
        mp.set_property_native("user-data/better_mpv/language", language)
    end
end

local function ensure_ipc()
    -- Центр управления подключается к уже запущенному вручную mpv по общему
    -- IPC-каналу. Если mpv запущен без --input-ipc-server (в mpv.conf его нет),
    -- включаем канал на лету; для экземпляров из центра (свой pipe) ничего не меняем.
    local ok, current = pcall(mp.get_property, "options/input-ipc-server")
    if not ok or type(current) ~= "string" then
        current = ""
    end
    if trim(current) ~= "" then
        return
    end
    local ok_set, err = pcall(mp.set_property, "options/input-ipc-server", "\\\\.\\pipe\\better-mpv-gui")
    if not ok_set then
        mp.msg.warn("open_gui: cannot enable mpv IPC for control center: " .. tostring(err))
    end
end

local function notify_launch()
    -- На паузе mpv не перерисовывает кадр, и OSD-сообщение может остаться на экране.
    local ok_pause, paused = pcall(mp.get_property_native, "pause")
    if ok_pause and paused then
        return
    end
    -- ВАЖНО: mp.osd_message() принимает длительность в СЕКУНДАХ (не в мс).
    mp.osd_message(tr("Центр управления: открываю…", "Opening BetterMPV…"), 1.5)
    mp.add_timeout(1.6, function()
        local ok, now_paused = pcall(mp.get_property_native, "pause")
        if ok and now_paused then
            pcall(mp.osd_message, "", 0)
        end
    end)
end

local function launch_gui()
    if not options.enabled then
        return
    end

    local script = expand_path(trim(options.main_script) ~= "" and trim(options.main_script) or "~~/gui/main.py")
    local info = utils.file_info(script)
    if type(info) ~= "table" or not info.is_file then
        mp.msg.error("open_gui: main.py not found: " .. tostring(script))
        mp.osd_message(tr("Центр управления не установлен: нет gui/main.py", "BetterMPV is not installed. main.py is missing."), 3)
        return
    end

    local python = trim(options.python_exe)
    if python == "" then
        python = "pythonw"
    end

    ensure_ipc()
    notify_launch()

    -- Launch directly so paths are not interpreted by a command shell.
    local result, err = mp.command_native({
        name = "subprocess",
        args = { python, "-B", script },
        playback_only = false,
        detach = true,
    })
    if not result then
        mp.msg.error("open_gui: failed to start control center: " .. tostring(err))
        mp.osd_message(tr("Центр управления: не удалось запустить", "Couldn’t start BetterMPV"), 2.5)
        return
    end
    if type(result) == "table" and result.status and result.status ~= 0 then
        local detail = trim(result.stderr or "")
        mp.msg.error("open_gui: launcher exited with status " .. tostring(result.status) .. ": " .. detail)
        mp.osd_message(tr("Центр управления: ошибка запуска (проверьте open_gui.conf)", "Couldn’t start BetterMPV. Check open_gui.conf."), 3)
    end
end

local key = trim(options.key)
mp.add_key_binding(key ~= "" and key or nil, "open-control-center", launch_gui)
