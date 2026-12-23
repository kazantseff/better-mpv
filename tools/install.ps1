# Install only BetterMPV scripts and the desktop shortcut. The app runs in place.
[CmdletBinding()]
param(
    [string]$ConfigDir = $env:MPV_HOME,
    [string]$DesktopDir = [Environment]::GetFolderPath('DesktopDirectory'),
    [switch]$SkipShortcut
)
$ErrorActionPreference = 'Stop'
if (-not $ConfigDir) { $ConfigDir = Join-Path $env:APPDATA 'mpv' }
$ConfigDir = [IO.Path]::GetFullPath($ConfigDir)
$root = Split-Path -Parent $PSScriptRoot
$guiInstallDir = Join-Path $root 'app'
$mainScriptPath = Join-Path $guiInstallDir 'main.py'
$shortcutPythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$python = Join-Path $root '.venv\Scripts\python.exe'
$iconInstallPath = Join-Path $guiInstallDir 'assets\better-mpv.ico'
$appDisplayName = 'BetterMPV — Центр управления'
$appUserModelId = 'BetterMPV.Center'
$backup = Join-Path $ConfigDir ('better-mpv-backups\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$utf8 = New-Object Text.UTF8Encoding($false)
$files = @(
    'scripts\open_gui.lua', 'scripts\watch_time.lua', 'scripts\resume_last.lua',
    'scripts\comfort.lua', 'scripts\censor_blur.lua', 'scripts\intro_skip.lua',
    'intro_skip\intro_skip_helper.py', 'script-opts\watch_time.conf'
)
$bundle = Join-Path $root 'mpv'
foreach ($file in @($mainScriptPath, $python, $shortcutPythonw, $iconInstallPath) + @($files | ForEach-Object {Join-Path $bundle $_})) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file. Run setup.bat first." }
}
function Backup-Existing([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        [IO.Directory]::CreateDirectory($backup) | Out-Null
        Copy-Item -LiteralPath $Path -Destination $backup
    }
}
function Set-ScriptOptions([string]$Name, [hashtable]$Paths) {
    $target = Join-Path $ConfigDir "script-opts\$Name.conf"
    $lines = @()
    if (Test-Path -LiteralPath $target) {
        $lines = @([IO.File]::ReadAllLines($target, $utf8) | Where-Object {
            $key = ($_ -split '=', 2)[0].Trim()
            -not $Paths.ContainsKey($key)
        })
    }
    foreach ($key in ($Paths.Keys | Sort-Object)) { $lines += "$key=$($Paths[$key])" }
    $content = ($lines -join [Environment]::NewLine) + [Environment]::NewLine
    if ((Test-Path -LiteralPath $target) -and [IO.File]::ReadAllText($target) -ceq $content) { return }
    Backup-Existing $target
    [IO.File]::WriteAllText($target, $content, $utf8)
}
foreach ($relative in $files) {
    $source = Join-Path $bundle $relative
    $target = Join-Path $ConfigDir $relative
    [IO.Directory]::CreateDirectory((Split-Path -Parent $target)) | Out-Null
    if (Test-Path -LiteralPath $target) {
        if ($relative -like '*.conf' -or [IO.File]::ReadAllText($target) -ceq [IO.File]::ReadAllText($source)) { continue }
        Backup-Existing $target
    }
    Copy-Item -LiteralPath $source -Destination $target -Force
}
Set-ScriptOptions 'open_gui' @{ python_exe=$shortcutPythonw; main_script=$mainScriptPath }
Set-ScriptOptions 'intro_skip' @{ python_exe=$python; helper_path='~~/intro_skip/intro_skip_helper.py' }
if (-not $SkipShortcut) {
        $shortcutPath = Join-Path $desktopDir ($appDisplayName + '.lnk')
        # WScript.Shell плохо работает с не-ASCII именами файлов в системной
        # кодировке, поэтому сохраняем во временный ASCII-путь и переименовываем.
        $tempShortcut = Join-Path ([System.IO.Path]::GetTempPath()) ('better-mpv-center-' + [guid]::NewGuid().ToString('N') + '.lnk')
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($tempShortcut)
        $shortcut.TargetPath = $shortcutPythonw
        $shortcut.Arguments = '-B "' + $mainScriptPath + '"'
        $shortcut.WorkingDirectory = $guiInstallDir
        if (Test-Path -LiteralPath $iconInstallPath -PathType Leaf) {
            $shortcut.IconLocation = $iconInstallPath + ',0'
        }
        $shortcut.Description = 'BetterMPV — Центр управления'
        $shortcut.Save()
        # Закреплённый ярлык должен иметь тот же AppUserModelID, который
        # устанавливает main.py для процесса pythonw.exe. Иначе Windows может
        # показать отдельную/пустую иконку вместо значка приложения.
        try {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class BetterMpvShortcutIdentity {
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct PropertyKey { public Guid fmtid; public int pid; }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    public struct PropVariant {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pointerValue;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPropertyStore {
        [PreserveSig] int GetCount(out uint count);
        [PreserveSig] int GetAt(uint index, out PropertyKey key);
        [PreserveSig] int GetValue(ref PropertyKey key, out PropVariant value);
        [PreserveSig] int SetValue(ref PropertyKey key, ref PropVariant value);
        [PreserveSig] int Commit();
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    public static extern int SHGetPropertyStoreFromParsingName(
        string path, IntPtr binder, int flags, ref Guid iid, out IPropertyStore store);

    public static void Set(string shortcutPath, string appId) {
        var iid = new Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99");
        IPropertyStore store;
        int hr = SHGetPropertyStoreFromParsingName(shortcutPath, IntPtr.Zero, 2, ref iid, out store);
        if (hr != 0) throw new COMException("open failed", hr);
        try {
            var key = new PropertyKey {
                fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5
            };
            var value = new PropVariant { vt = 31, pointerValue = Marshal.StringToCoTaskMemUni(appId) };
            try {
                hr = store.SetValue(ref key, ref value);
                if (hr != 0) throw new COMException("set failed", hr);
                hr = store.Commit();
                if (hr != 0) throw new COMException("commit failed", hr);
            } finally { Marshal.FreeCoTaskMem(value.pointerValue); }
        } finally { Marshal.ReleaseComObject(store); }
    }
}
'@ -ErrorAction Stop
            [BetterMpvShortcutIdentity]::Set($tempShortcut, $appUserModelId)
        } catch {
            Write-Host "Shortcut AppUserModelID assignment failed: $($_.Exception.Message)"
        }
        Backup-Existing $shortcutPath
        Move-Item -LiteralPath $tempShortcut -Destination $shortcutPath -Force
        Write-Host "Created desktop shortcut: $shortcutPath"
}
if (Test-Path -LiteralPath $backup) { Write-Host "Previous files saved to $backup" }
Write-Host "Installed in $ConfigDir. Restart mpv. Press F9 during playback to connect."
