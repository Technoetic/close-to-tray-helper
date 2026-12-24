<#
  close-to-tray.ps1 - Windows system tray helper that keeps the Aside browser
  (unofficial; not affiliated with its makers) running without a taskbar button.
  Pure ASCII so Windows PowerShell 5.1 reads it safely regardless of code page.
  Korean UI labels are encoded as C# Unicode escapes (\uXXXX).

  Contract:
    - Keeps Aside.exe and aside-daemon.exe running while removing minimized Aside
      windows from the Windows taskbar and exposing an Aside icon in the tray.
    - The menu and messages are Korean on Korean Windows and English elsewhere;
      -Language ko|en|auto (or "language" in prefs.json) overrides that.
    - Default mode (DeleteTab): keeps Chromium in its normal minimized state and
      removes only the taskbar button via ITaskbarList::DeleteTab (safest for
      aside repl / screenshots).
    - Optional mode (HideWindow): hides Aside windows with SW_HIDE (removes them
      from both taskbar and Alt+Tab). Switchable live from the tray menu. The
      windows carry a mark, so a new helper finds them if this one was killed.
    - Close-to-tray (default ON, toggleable in tray menu): intercepts left-clicks
      on the Close (X) button of the last Aside window via pure Win32 WH_MOUSE_LL
      + WM_NCHITTEST(HTCLOSE) + the close-button position read with UI Automation
      (zero DLL injection) and hides it to the tray instead of closing Aside.
      Extra windows (when 2+ Aside windows exist) close normally; Alt+F4 or
      unchecking the tray menu toggle closes Aside normally.
    - Windows drops such a hook without notice when its owner is too slow. The
      helper notices (cursor moves, no callbacks) and registers it again.
    - Exit, -Stop and the end of the Windows session unhook the mouse hook and
      restore every hidden Aside window to the taskbar. The helper never kills
      Aside; the only time it closes Aside's windows is the memory restart below.
    - Hiding and restoring only post requests to the browser, so a browser that
      hangs does not block the tray menu, -Stop or the mouse.
    - Memory restart (default OFF for new installations, toggleable in tray menu):
      some Aside builds (for example 1.0.1116.2) keep shared memory in the main
      process that is released only when Aside exits; it counts toward system
      commit but not toward any process's private bytes. Every 60 s the helper
      reads the largest shared commit of a browser process. When it reaches
      restartAtGB (default 4), or the uptime reaches restartAfterHours (default
      0 = off), it restarts the browser only if the browser has exactly one window
      (hidden ones count) and that window is in the tray, no Aside CLI process
      has run for restartCliQuietMinutes (default 15), nothing is full-screen, the
      browser has no active audio session, and there has been no keyboard or mouse
      input for restartIdleMinutes (default 10). A restart posts WM_CLOSE (never a
      forced kill), waits 60 s (60 s more for a slow exit, up to 30 min for a page
      prompt), starts the same executable with --restore-last-session and the
      switches it had before, and puts the window back in the tray. It pauses 1 h
      after a restart and 6 h after a failure. The tray menu shows the measured
      memory, what automatic restart is waiting for and the last restart, and
      offers an immediate restart (-RestartBrowser does the same).
    - Single-instance via Local\Close-To-Tray-Helper mutex. A second start tells the
      running helper, which shows where its icon is.
    - Start Aside (tray menu, -StartAside, auto-start): runs an optional launcher
      script (-AsideUpScript, default aside-up.ps1 next to this file) if present,
      otherwise starts Aside.exe directly.
    - Pure offline -SelfTest compiles the embedded C# controller, verifies real
      WH_MOUSE_LL + HTCLOSE + UIA + multi-window + disable behavior on isolated
      WinForms test windows, and exits without holding the runtime mutex.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateSet('', 'DeleteTab', 'HideWindow')]
    [string]$Mode = '',
    [string]$AsideExe = '',
    [string]$AsideUpScript = '',
    [string]$PrefsPath = '',
    [string]$StartupDir = '',
    [ValidateSet('', 'auto', 'ko', 'en')]
    [string]$Language = '',
    [switch]$CloseToTray,
    [switch]$NoCloseToTray,
    [switch]$InstallStartup,
    [switch]$UninstallStartup,
    [switch]$Stop,
    [switch]$Show,
    [switch]$Hide,
    [switch]$Toggle,
    [switch]$StartAside,
    [switch]$Restart,
    [switch]$RestartBrowser,
    [switch]$SelfTest,
    [switch]$PolicyTest,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Shown in the tray menu. The release tool, the tests and the documents are checked against this one value.
$HelperVersion = '0.5.0'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $AsideUpScript) {
    $AsideUpScript = Join-Path $ScriptDir 'aside-up.ps1'
}
$LauncherVbs = Join-Path $ScriptDir 'close-to-tray-launch.vbs'
if (-not $PrefsPath) {
    $PrefsPath = Join-Path $env:LOCALAPPDATA 'CloseToTrayHelper\prefs.json'
}
if (-not $StartupDir) {
    $StartupDir = [Environment]::GetFolderPath('Startup')
}

# -AsideExe, then ASIDE_EXE, then the path kept in prefs.json, then the usual folders. A kept path whose file is
# gone (the browser was moved or removed) does not hide the usual folders.
function Find-AsideBrowserExe([string]$Explicit, [string]$Stored = '') {
    $candidates = @()
    if ($Explicit) {
        $candidates = @($Explicit)
    } elseif ($env:ASIDE_EXE) {
        $candidates = @($env:ASIDE_EXE)
    } else {
        if ($Stored) { $candidates += $Stored }
        if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Aside\Application\Aside.exe') }
        if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Aside\Application\Aside.exe') }
        if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Aside\Application\Aside.exe') }
    }
    foreach ($c in $candidates) {
        if ($c -and ($c -notmatch '^[\\/]{2}') -and (Test-Path -LiteralPath $c -PathType Leaf)) {
            return $c
        }
    }
    return ''
}

function Get-StartupShortcutPath([string]$Dir) {
    return (Join-Path $Dir 'Close To Tray Helper.lnk')
}

function Test-OwnStartupShortcut([string]$Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $shell = $null
    $link = $null
    try {
        if ([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint) { return $false }
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($Path)
        return ($link.TargetPath -eq (Join-Path $env:SystemRoot 'System32\wscript.exe') -and
                $link.Arguments -match '^//B //Nologo "([^"]+)"\z' -and
                ($Matches[1] -eq $LauncherVbs -or
                 ($Matches[1].Contains('~') -and $Matches[1] -like '?:\*' -and
                  [IO.Path]::GetFullPath($Matches[1]) -eq [IO.Path]::GetFullPath($LauncherVbs))))
    } catch {
        return $false
    } finally {
        if ($link) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($link) }
        if ($shell) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell) }
    }
}

function Install-StartupShortcut([string]$Dir, [string]$VbsPath, [string]$IconExe) {
    if (-not (Test-Path -LiteralPath $VbsPath -PathType Leaf)) {
        throw "Launcher not found: $VbsPath"
    }
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $Dir -Force)
    }
    $lnkPath = Get-StartupShortcutPath $Dir
    if ((Test-Path -LiteralPath $lnkPath) -and !(Test-OwnStartupShortcut $lnkPath)) {
        throw 'Existing Startup shortcut does not belong to this installation.'
    }
    $wsh = New-Object -ComObject WScript.Shell
    $sc = $null
    try {
        $sc = $wsh.CreateShortcut($lnkPath)
        $sc.TargetPath = (Join-Path $env:SystemRoot 'System32\wscript.exe')
        $sc.Arguments = ('//B //Nologo "{0}"' -f $VbsPath)
        $sc.WorkingDirectory = (Split-Path -Parent $VbsPath)
        $sc.Description = 'Close-to-tray helper (unofficial)'
        if ($IconExe -and ($IconExe -notmatch '^[\\/]{2}') -and (Test-Path -LiteralPath $IconExe -PathType Leaf)) {
            $sc.IconLocation = ($IconExe + ',0')
        } else {
            $sc.IconLocation = ',0'
        }
        $sc.Save()
    } finally {
        if ($sc) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($sc) }
        if ($wsh) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wsh) }
    }
    return $lnkPath
}

function Uninstall-StartupShortcut([string]$Dir) {
    $lnkPath = Get-StartupShortcutPath $Dir
    $removed = $false
    if (Test-OwnStartupShortcut $lnkPath) {
        Remove-Item -LiteralPath $lnkPath -Force
        $removed = $true
    }
    return @{ path = $lnkPath; removed = $removed }
}

function ConvertTo-PrefNumber($Value, [double]$Min, [double]$Max, [double]$Default, [bool]$AllowZero) {
    # A JSON number (or a numeric string) inside [Min, Max], or 0 when AllowZero; anything else gives Default.
    if ($null -eq $Value -or $Value -is [bool]) { return $Default }
    $n = 0.0
    if ($Value -is [string]) {
        if (-not [double]::TryParse($Value, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$n)) { return $Default }
    } elseif ($Value -is [int] -or $Value -is [long] -or $Value -is [double] -or $Value -is [decimal] -or $Value -is [single]) {
        $n = [double]$Value
    } else {
        return $Default
    }
    if ([double]::IsNaN($n) -or [double]::IsInfinity($n)) { return $Default }
    if ($AllowZero -and $n -eq 0) { return 0.0 }
    if ($n -lt $Min -or $n -gt $Max) { return $Default }
    return $n
}

# Another program (a backup, a virus scanner) can hold the file for a moment, most of all right after sign-in.
function Read-TextPatiently([string]$Path) {
    for ($try = 1; ; $try++) {
        try { return [System.IO.File]::ReadAllText($Path) }
        catch {
            if ($try -ge 10 -or $_.Exception.GetBaseException() -isnot [System.IO.IOException]) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Read-TrayPrefs([string]$Path) {
    $prefs = [ordered]@{
        mode = 'DeleteTab'
        autoStartAside = $false
        closeToTray = $true
        autoRestart = $false
        restartAtGB = 4.0
        restartAfterHours = 0.0
        restartIdleMinutes = 10
        restartCliQuietMinutes = 15
        language = 'auto'
        asideExe = ''
        welcomeShown = $false
    }
    $prefs['unreadable'] = $false   # not a setting: whether the file is there but says nothing
    if ($Path -and (Test-Path -LiteralPath $Path -PathType Leaf)) {
        try {
            $obj = ConvertFrom-Json -InputObject (Read-TextPatiently $Path)
            if ($obj -isnot [System.Management.Automation.PSCustomObject]) { throw 'not a JSON object' }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'mode') -and ($obj.mode -is [string]) -and ($obj.mode -in 'DeleteTab', 'HideWindow')) {
                $prefs.mode = [string]$obj.mode
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'autoStartAside') -and $obj.autoStartAside -is [bool]) {
                $prefs.autoStartAside = [bool]$obj.autoStartAside
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'closeToTray') -and $obj.closeToTray -is [bool]) {
                $prefs.closeToTray = [bool]$obj.closeToTray
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'autoRestart') -and $obj.autoRestart -is [bool]) {
                $prefs.autoRestart = [bool]$obj.autoRestart
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'restartAtGB')) {
                $prefs.restartAtGB = ConvertTo-PrefNumber $obj.restartAtGB 0.5 1024 4.0 $true
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'restartAfterHours')) {
                $prefs.restartAfterHours = ConvertTo-PrefNumber $obj.restartAfterHours 1 720 0.0 $true
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'restartIdleMinutes')) {
                $prefs.restartIdleMinutes = [int](ConvertTo-PrefNumber $obj.restartIdleMinutes 1 1440 10 $false)
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'restartCliQuietMinutes')) {
                $prefs.restartCliQuietMinutes = [int](ConvertTo-PrefNumber $obj.restartCliQuietMinutes 1 1440 15 $false)
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'language') -and ($obj.language -is [string]) -and ($obj.language -cin 'auto', 'ko', 'en')) {
                $prefs.language = [string]$obj.language
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'asideExe') -and ($obj.asideExe -is [string]) -and ($obj.asideExe -match '^[A-Za-z]:\\[^<>"|?*]+\.exe$')) {
                $prefs.asideExe = [string]$obj.asideExe
            }
            if ($obj -and ($obj.PSObject.Properties.Name -contains 'welcomeShown') -and $obj.welcomeShown -is [bool]) {
                $prefs.welcomeShown = [bool]$obj.welcomeShown
            }
        } catch {
            # The defaults apply, and the helper says so.
            $prefs.unreadable = $true
        }
    }
    return $prefs
}

function Write-TrayPrefs([string]$Path, $Prefs) {
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir -PathType Container)) {
        [void](New-Item -ItemType Directory -Path $dir -Force)
    }
    $payload = ([ordered]@{
        mode = [string]$Prefs.mode
        autoStartAside = [bool]$Prefs.autoStartAside
        closeToTray = [bool]$Prefs.closeToTray
        autoRestart = [bool]$Prefs.autoRestart
        restartAtGB = [double]$Prefs.restartAtGB
        restartAfterHours = [double]$Prefs.restartAfterHours
        restartIdleMinutes = [int]$Prefs.restartIdleMinutes
        restartCliQuietMinutes = [int]$Prefs.restartCliQuietMinutes
        language = [string]$Prefs.language
        asideExe = [string]$Prefs.asideExe
        welcomeShown = [bool]$Prefs.welcomeShown
    } | ConvertTo-Json -Compress)
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $payload, $utf8NoBom)
}

# The settings for this run: the file, then the options given on the command line. Options are kept for later starts.
function Get-RunPrefs {
    $prefs = Read-TrayPrefs $PrefsPath
    $changed = $false
    if ($Mode) { $prefs.mode = $Mode; $changed = $true }
    if ($CloseToTray) { $prefs.closeToTray = $true; $changed = $true }
    if ($NoCloseToTray) { $prefs.closeToTray = $false; $changed = $true }
    if ($Language) { $prefs.language = $Language; $changed = $true }
    if ($AsideExe -and $ResolvedAsideExe) {
        $full = [IO.Path]::GetFullPath($ResolvedAsideExe)
        if ($prefs.asideExe -ne $full) { $prefs.asideExe = $full; $changed = $true }
    }
    # One wrong comma must not cost every other choice: a file that cannot be read is left for the user to correct.
    if ($changed -and !$prefs.unreadable) {
        Write-TrayPrefs -Path $PrefsPath -Prefs $prefs
        $prefs = Read-TrayPrefs $PrefsPath
    }
    return $prefs
}

function Out-Result($Obj, [string]$TextLine) {
    if ($Json) {
        Write-Output ($Obj | ConvertTo-Json -Depth 5 -Compress)
    } else {
        Write-Output $TextLine
    }
}

$ResolvedAsideExe = Find-AsideBrowserExe $AsideExe (Read-TrayPrefs $PrefsPath).asideExe

# Handle startup install/uninstall actions without launching the tray loop.
if ($InstallStartup) {
    $iconExe = if ($ResolvedAsideExe -and ($ResolvedAsideExe -notmatch '^[\\/]{2}') -and (Test-Path -LiteralPath $ResolvedAsideExe -PathType Leaf)) { $ResolvedAsideExe } else { '' }
    $lnk = Install-StartupShortcut -Dir $StartupDir -VbsPath $LauncherVbs -IconExe $iconExe
    $res = [ordered]@{
        action = 'install-startup'
        ok = (Test-Path -LiteralPath $lnk -PathType Leaf)
        shortcut = $lnk
        launcher = $LauncherVbs
        icon_exe = $iconExe
        aside_exe = $ResolvedAsideExe
    }
    Out-Result $res ("[close-to-tray] startup shortcut installed: $lnk")
    exit 0
}

if ($UninstallStartup) {
    $info = Uninstall-StartupShortcut -Dir $StartupDir
    $res = [ordered]@{
        action = 'uninstall-startup'
        ok = $true
        shortcut = $info.path
        removed = $info.removed
    }
    Out-Result $res ("[close-to-tray] startup shortcut removed=$($info.removed): $($info.path)")
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes, WindowsBase

$CSharpSource = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Forms;
using Microsoft.Win32;

namespace CloseToTrayHelper
{
    public enum HideMode
    {
        DeleteTab = 0,
        HideWindow = 1
    }

    public enum TrayIpcCommand
    {
        None = 0,
        Stop = 1,
        Show = 2,
        Hide = 3,
        Toggle = 4,
        RestartBrowser = 5,
        AlreadyRunning = 6,   // a second start: the running helper says where its icon is
        StartBrowser = 7,     // -StartAside while the helper already runs
        OptionsNotUsed = 8    // a second start with options that only a new helper can apply
    }

    // What the script hands over. Named fields, because nobody notices when two of many positional values swap places.
    public sealed class TraySettings
    {
        public string Version = "";
        public string AsideExe = "";
        public string StoredAsideExe = "";
        public string AsideUpScript = "";
        public string PrefsPath = "";
        public string StartupDir = "";
        public string LauncherVbs = "";
        public string Language = "auto";
        public HideMode Mode = HideMode.DeleteTab;
        public bool AutoStartAside;
        public bool CloseToTray = true;
        public bool AutoRestart;
        public double RestartAtGB = 4;
        public double RestartAfterHours;
        public int RestartIdleMinutes = 10;
        public int RestartCliQuietMinutes = 15;
        public bool WelcomeShown;
        public bool PrefsUnreadable;
        public bool StartAsideNow;
    }

    [ComImport]
    [Guid("56FDF342-FD6D-11d0-958A-006097C9A090")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    internal interface ITaskbarList
    {
        [PreserveSig] int HrInit();
        [PreserveSig] int AddTab(IntPtr hwnd);
        [PreserveSig] int DeleteTab(IntPtr hwnd);
        [PreserveSig] int ActivateTab(IntPtr hwnd);
        [PreserveSig] int SetActiveAlt(IntPtr hwnd);
    }

    [ComImport]
    [Guid("56FDF344-FD6D-11d0-958A-006097C9A090")]
    internal class TaskbarListComObject
    {
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT
    {
        public int X;
        public int Y;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;

        public bool SameAs(RECT other)
        {
            return Left == other.Left && Top == other.Top && Right == other.Right && Bottom == other.Bottom;
        }

        public bool Contains(int x, int y)
        {
            return x >= Left && x <= Right && y >= Top && y <= Bottom;
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct MSLLHOOKSTRUCT
    {
        public POINT pt;
        public uint mouseData;
        public uint flags;
        public uint time;
        public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct LASTINPUTINFO
    {
        public uint cbSize;
        public uint dwTime;
    }

    // PROCESS_MEMORY_COUNTERS_EX2 (psapi.h). SharedCommitUsage is the commit of shared sections the process
    // references. Documented for Windows 10 and 11 22H2 with the September 2023 update and later. An older build
    // accepts this size but fills only the part it knows and writes that size back into cb (MemoryProbe checks).
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_MEMORY_COUNTERS_EX2
    {
        public uint cb;
        public uint PageFaultCount;
        public UIntPtr PeakWorkingSetSize;
        public UIntPtr WorkingSetSize;
        public UIntPtr QuotaPeakPagedPoolUsage;
        public UIntPtr QuotaPagedPoolUsage;
        public UIntPtr QuotaPeakNonPagedPoolUsage;
        public UIntPtr QuotaNonPagedPoolUsage;
        public UIntPtr PagefileUsage;
        public UIntPtr PeakPagefileUsage;
        public UIntPtr PrivateUsage;
        public UIntPtr PrivateWorkingSetSize;
        public ulong SharedCommitUsage;
    }

    public static class NativeMethods
    {
        public delegate bool EnumWindowsProc(IntPtr hwnd, IntPtr lParam);
        public delegate IntPtr LowLevelMouseProc(int nCode, IntPtr wParam, IntPtr lParam);

        public const int GWL_STYLE = -16;
        public const int GWL_EXSTYLE = -20;
        public const int WS_MINIMIZEBOX = 0x00020000;
        public const uint GW_OWNER = 4;
        public const uint GA_ROOT = 2;

        public const int SW_HIDE = 0;
        public const int SW_SHOW = 5;
        public const int SW_MINIMIZE = 6;
        public const int SW_SHOWMINNOACTIVE = 7;
        public const int SW_RESTORE = 9;

        public const int WH_MOUSE_LL = 14;
        public const int WM_NCHITTEST = 0x0084;
        public const int WM_LBUTTONDOWN = 0x0201;
        public const int WM_LBUTTONUP = 0x0202;
        public const int HTCLOSE = 20;

        public const uint SMTO_BLOCK = 0x0001;
        public const uint SMTO_ABORTIFHUNG = 0x0002;

        public static readonly IntPtr HWND_BROADCAST = new IntPtr(0xFFFF);
        public static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = new IntPtr(-4);

        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll")]
        public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

        [DllImport("user32.dll")]
        public static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        public static extern bool IsWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool AllowSetForegroundWindow(int processId);

        [DllImport("kernel32.dll")]
        private static extern bool QueryUnbiasedInterruptTime(out long hundredNanoseconds);

        // For short waits: this time stands still while the PC sleeps and does not move when somebody sets the clock.
        // Only differences mean anything.
        public static DateTime AwakeTime()
        {
            long passed;
            QueryUnbiasedInterruptTime(out passed);
            return new DateTime(TimeSpan.TicksPerDay + passed);
        }

        [DllImport("user32.dll")]
        public static extern bool IsHungAppWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern bool GetCursorPos(out POINT point);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern bool SetProp(IntPtr hWnd, string name, IntPtr data);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr GetProp(IntPtr hWnd, string name);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr RemoveProp(IntPtr hWnd, string name);

        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr hWnd);

        // Windows 10 1607 and later; 0 on older systems.
        public static uint WindowDpi(IntPtr hwnd)
        {
            try { return GetDpiForWindow(hwnd); }
            catch (EntryPointNotFoundException) { return 0; }
        }

        [DllImport("user32.dll")]
        public static extern IntPtr GetParent(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);

        [DllImport("user32.dll")]
        public static extern IntPtr GetAncestor(IntPtr hWnd, uint gaFlags);

        [DllImport("user32.dll")]
        public static extern IntPtr WindowFromPoint(POINT point);

        [DllImport("user32.dll")]
        public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

        [DllImport("user32.dll")]
        public static extern int GetWindowLong(IntPtr hWnd, int nIndex);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr FindWindow(string lpClassName, string lpWindowName);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern uint RegisterWindowMessage(string lpString);

        [DllImport("user32.dll")]
        public static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr SendMessageTimeout(
            IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam,
            uint fuFlags, uint uTimeout, out IntPtr lpdwResult);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern IntPtr SetWindowsHookEx(int idHook, LowLevelMouseProc lpfn, IntPtr hMod, uint dwThreadId);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool UnhookWindowsHookEx(IntPtr hhk);

        [DllImport("user32.dll")]
        public static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr GetModuleHandle(string lpModuleName);

        public const uint WM_CLOSE = 0x0010;
        public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;

        [DllImport("user32.dll")]
        public static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CloseHandle(IntPtr hObject);

        [DllImport("kernel32.dll", SetLastError = true, EntryPoint = "K32GetProcessMemoryInfo")]
        public static extern bool GetProcessMemoryInfoEx2(IntPtr process, ref PROCESS_MEMORY_COUNTERS_EX2 counters, uint cb);

        public const uint SYNCHRONIZE = 0x00100000;
        public const uint WAIT_OBJECT_0 = 0;

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        public static extern bool QueryFullProcessImageName(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref uint lpdwSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern uint WaitForSingleObject(IntPtr hHandle, uint dwMilliseconds);

        [DllImport("shell32.dll")]
        public static extern int SHQueryUserNotificationState(out int pquns);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool GetProcessTimes(IntPtr hProcess, out long creation, out long exit, out long kernel, out long user);

        // Start time (UTC) of a process, read with PROCESS_QUERY_LIMITED_INFORMATION only; MinValue when unknown.
        public static DateTime ProcessStartUtc(int pid)
        {
            IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (h == IntPtr.Zero) return DateTime.MinValue;
            try
            {
                long creation, exit, kernel, user;
                if (!GetProcessTimes(h, out creation, out exit, out kernel, out user)) return DateTime.MinValue;
                return DateTime.FromFileTimeUtc(creation);
            }
            catch
            {
                return DateTime.MinValue;
            }
            finally
            {
                CloseHandle(h);
            }
        }

        [DllImport("kernel32.dll", SetLastError = true, EntryPoint = "K32EnumProcesses")]
        private static extern bool EnumProcesses([Out] int[] ids, int bytes, out int needed);

        // The ids of all processes; null when Windows does not say. A full process snapshot
        // (Process.GetProcessesByName) costs about 40 times as much and used to run three times a second.
        public static int[] ProcessIds()
        {
            var ids = new int[1024];
            while (true)
            {
                int needed;
                if (!EnumProcesses(ids, ids.Length * sizeof(int), out needed)) return null;
                if (needed < ids.Length * sizeof(int))
                {
                    Array.Resize(ref ids, needed / sizeof(int));
                    return ids;
                }
                ids = new int[ids.Length * 2];   // a full buffer may have been cut off
            }
        }

        private const int ProcessCommandLineInformation = 60;

        [DllImport("ntdll.dll")]
        private static extern int NtQueryInformationProcess(IntPtr process, int infoClass, IntPtr buffer, int size, out int needed);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CommandLineToArgvW(string commandLine, out int count);

        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr memory);

        // The options a process was started with, without the program itself; null when they cannot be read. Windows 8.1
        // and later return the command line for PROCESS_QUERY_LIMITED_INFORMATION; no process memory is read.
        public static string[] ProcessArguments(int pid)
        {
            IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (h == IntPtr.Zero) return null;
            IntPtr buffer = IntPtr.Zero;
            try
            {
                int needed;
                NtQueryInformationProcess(h, ProcessCommandLineInformation, IntPtr.Zero, 0, out needed);
                if (needed <= 0 || needed > 1 << 20) return null;
                buffer = Marshal.AllocHGlobal(needed);
                if (NtQueryInformationProcess(h, ProcessCommandLineInformation, buffer, needed, out needed) != 0) return null;
                // UNICODE_STRING: length in bytes, capacity, then (aligned) the address of the text in this buffer.
                int bytes = Marshal.ReadInt16(buffer) & 0xFFFF;
                IntPtr text = Marshal.ReadIntPtr(buffer, IntPtr.Size);
                if (text == IntPtr.Zero || bytes == 0) return null;
                int count;
                IntPtr list = CommandLineToArgvW(Marshal.PtrToStringUni(text, bytes / 2), out count);
                if (list == IntPtr.Zero) return null;
                try
                {
                    var args = new List<string>();
                    for (int i = 1; i < count; i++)
                        args.Add(Marshal.PtrToStringUni(Marshal.ReadIntPtr(list, i * IntPtr.Size)));
                    return args.ToArray();
                }
                finally
                {
                    LocalFree(list);
                }
            }
            catch
            {
                return null;
            }
            finally
            {
                if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
                CloseHandle(h);
            }
        }

        private const int ERROR_ACCESS_DENIED = 5;

        // Full image path of a process, read with PROCESS_QUERY_LIMITED_INFORMATION only (no memory access).
        public static string ImagePath(int pid)
        {
            bool denied;
            return ImagePath(pid, out denied);
        }

        // "denied" separates processes this account may never look at from one that is just starting or ending.
        public static string ImagePath(int pid, out bool denied)
        {
            IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            denied = h == IntPtr.Zero && Marshal.GetLastWin32Error() == ERROR_ACCESS_DENIED;
            if (h == IntPtr.Zero) return null;
            try
            {
                var sb = new StringBuilder(1024);
                uint size = (uint)sb.Capacity;
                if (!QueryFullProcessImageName(h, 0, sb, ref size)) return null;
                return sb.ToString(0, (int)size);
            }
            catch
            {
                return null;
            }
            finally
            {
                CloseHandle(h);
            }
        }

        // True while a full-screen program or a presentation is running (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN,
        // QUNS_PRESENTATION_MODE, QUNS_APP).
        public static bool UserIsBusyFullScreen()
        {
            try
            {
                int state;
                return SHQueryUserNotificationState(out state) == 0 && IsFullScreenState(state);
            }
            catch
            {
                return false;
            }
        }

        internal static bool IsFullScreenState(int state)
        {
            return state == 2 || state == 3 || state == 4 || state == 7;
        }

        // Seconds since the last keyboard or mouse input in this session; 0 when Windows cannot say.
        public static int IdleSeconds()
        {
            var info = new LASTINPUTINFO();
            info.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
            if (!GetLastInputInfo(ref info)) return 0;
            return IdleSecondsBetween(unchecked((uint)Environment.TickCount), info.dwTime);
        }

        // Both values are milliseconds since Windows started and wrap around after 49.7 days.
        internal static int IdleSecondsBetween(uint now, uint lastInput)
        {
            return (int)(unchecked(now - lastInput) / 1000);
        }

        public static void TryEnablePerMonitorDpi()
        {
            try
            {
                if (SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return;
            }
            catch { }
            try { SetProcessDPIAware(); } catch { }
        }

        public static IntPtr MakeScreenLParam(int x, int y)
        {
            return new IntPtr(unchecked((int)(((y & 0xFFFF) << 16) | (x & 0xFFFF))));
        }
    }

    // Where a window draws its own Close button, measured from the window's top right corner: that stays true when
    // the window moves or changes size. It belongs to one kind of frame (normal, maximized, full screen) and one DPI.
    internal sealed class CloseButtonSpot
    {
        private const int FRAME_BITS = 0x00C00000 | 0x00040000 | 0x01000000;   // WS_CAPTION, WS_THICKFRAME, WS_MAXIMIZE

        public IntPtr Hwnd;
        public int Frame;
        public uint Dpi;
        public RECT FromCorner;   // relative to (window right, window top)
        public DateTime UpdatedUtc;

        public static int FrameOf(IntPtr hwnd)
        {
            return NativeMethods.GetWindowLong(hwnd, NativeMethods.GWL_STYLE) & FRAME_BITS;
        }

        public bool SameLayout(IntPtr hwnd)
        {
            return Frame == FrameOf(hwnd) && Dpi == NativeMethods.WindowDpi(hwnd);
        }

        public RECT On(RECT window)
        {
            return new RECT
            {
                Left = window.Right + FromCorner.Left,
                Top = window.Top + FromCorner.Top,
                Right = window.Right + FromCorner.Right,
                Bottom = window.Top + FromCorner.Bottom
            };
        }

        public double AgeSeconds(DateTime nowUtc)
        {
            return (nowUtc - UpdatedUtc).Duration().TotalSeconds;
        }
    }

    public sealed class CloseButtonInterceptor : IDisposable
    {
        private const int HIT_TEST_MS = 40;
        private const double SPOT_RECHECK_SECONDS = 60;
        private const double SPOT_FRESH_SECONDS = 75;
        private const int SILENT_MOVES_LIMIT = 3;

        private readonly object _sync = new object();
        private readonly Action<IntPtr> _onCloseIntercepted;
        private readonly Func<ICollection<IntPtr>> _liveWindows;
        private readonly NativeMethods.LowLevelMouseProc _hookProc;
        private IntPtr _hookHandle = IntPtr.Zero;
        private long _retryHookAt;
        private bool _enabled = false;
        private bool _swallowNextLeftUp = false;
        private DateTime _swallowUpDeadlineUtc = DateTime.MinValue;

        private HashSet<IntPtr> _trackedWindows = new HashSet<IntPtr>();
        private readonly List<CloseButtonSpot> _spots = new List<CloseButtonSpot>();
        private int _uiaProbeInFlight = 0;
        private DateTime _lastProbeUtc = DateTime.MinValue;
        private IntPtr _lastProbeHwnd = IntPtr.Zero;
        private int _probesWithoutResult = 0;

        private long _mouseCalls = 0;          // callbacks received from the mouse hook
        private long _mouseCallsSeen = 0;
        private POINT _lastCursor;
        private bool _lastCursorKnown = false;
        private int _silentMoves = 0;

        public CloseButtonInterceptor(Action<IntPtr> onCloseIntercepted)
            : this(onCloseIntercepted, null)
        {
        }

        // liveWindows lists the browser windows at this moment; without it the last UpdateTrackedWindows list counts.
        public CloseButtonInterceptor(Action<IntPtr> onCloseIntercepted, Func<ICollection<IntPtr>> liveWindows)
        {
            _onCloseIntercepted = onCloseIntercepted;
            _liveWindows = liveWindows;
            _hookProc = MouseHookCallback;
        }

        public bool IsHookActive
        {
            get { return _hookHandle != IntPtr.Zero; }
        }

        public bool Enabled
        {
            get { return _enabled; }
            set
            {
                if (_enabled == value) return;
                _enabled = value;
                _retryHookAt = 0;
                if (_enabled)
                {
                    EnsureHook();
                }
                else
                {
                    UninstallHook();
                }
            }
        }

        public void UpdateTrackedWindows(ICollection<IntPtr> liveMainWindows)
        {
            var next = new HashSet<IntPtr>();
            IntPtr singleVisible = IntPtr.Zero;
            int visibleCount = 0;
            if (liveMainWindows != null)
            {
                foreach (var h in liveMainWindows)
                {
                    if (h != IntPtr.Zero && NativeMethods.IsWindow(h))
                    {
                        next.Add(h);
                        if (NativeMethods.IsWindowVisible(h) && !NativeMethods.IsIconic(h))
                        {
                            singleVisible = h;
                            visibleCount++;
                        }
                    }
                }
            }

            bool probe = false;
            lock (_sync)
            {
                _trackedWindows = next;
                if (_enabled && next.Count == 1 && visibleCount == 1)
                {
                    var now = DateTime.UtcNow;
                    var spot = SpotFor(singleVisible, true);
                    double sinceProbe = (now - _lastProbeUtc).Duration().TotalSeconds;
                    // Ask again right after a miss a few times (the window may still be loading), then every 5 seconds.
                    if (spot == null) probe = singleVisible != _lastProbeHwnd || _probesWithoutResult < 4 || sinceProbe >= 5;
                    else probe = spot.AgeSeconds(now) >= SPOT_RECHECK_SECONDS && sinceProbe >= 5;
                }
            }
            if (probe) ScheduleUiaCloseProbe(singleVisible);
        }

        public void TriggerUiaRefreshAsync(IntPtr hwnd)
        {
            ScheduleUiaCloseProbe(hwnd);
        }

        public bool TryGetCachedCloseRect(IntPtr hwnd, out RECT rect)
        {
            RECT window;
            if (NativeMethods.GetWindowRect(hwnd, out window))
            {
                lock (_sync)
                {
                    var spot = SpotFor(hwnd, true);
                    if (spot != null)
                    {
                        rect = spot.On(window);
                        return true;
                    }
                }
            }
            rect = default(RECT);
            return false;
        }

        public void ClearUiaCache()
        {
            lock (_sync)
            {
                _spots.Clear();
            }
        }

        // Call with _sync held. The newest spot for this window's present layout; with sameWindow = false also one
        // read from another window of the browser, which draws its frame the same way.
        private CloseButtonSpot SpotFor(IntPtr hwnd, bool sameWindow)
        {
            CloseButtonSpot other = null;
            for (int i = _spots.Count - 1; i >= 0; i--)
            {
                if (!_spots[i].SameLayout(hwnd)) continue;
                if (_spots[i].Hwnd == hwnd) return _spots[i];
                if (other == null) other = _spots[i];
            }
            return sameWindow ? null : other;
        }

        private void Remember(CloseButtonSpot spot)
        {
            lock (_sync)
            {
                _spots.RemoveAll(s => s.Hwnd == spot.Hwnd && s.Frame == spot.Frame && s.Dpi == spot.Dpi);
                _spots.Add(spot);
                if (_spots.Count > 8) _spots.RemoveAt(0);
            }
        }

        private void ScheduleUiaCloseProbe(IntPtr hwnd)
        {
            if (Interlocked.CompareExchange(ref _uiaProbeInFlight, 1, 0) != 0) return;
            _lastProbeUtc = DateTime.UtcNow;
            if (hwnd != _lastProbeHwnd) _probesWithoutResult = 0;
            _lastProbeHwnd = hwnd;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                bool found = false;
                try
                {
                    RECT before, after, button;
                    int frame = CloseButtonSpot.FrameOf(hwnd);
                    uint dpi = NativeMethods.WindowDpi(hwnd);
                    // A window that moved while it was read gives a wrong distance: drop that answer.
                    if (NativeMethods.GetWindowRect(hwnd, out before) &&
                        TryFindCloseButtonRectViaUia(hwnd, before, out button) &&
                        NativeMethods.GetWindowRect(hwnd, out after) && after.SameAs(before) &&
                        CloseButtonSpot.FrameOf(hwnd) == frame)
                    {
                        Remember(new CloseButtonSpot
                        {
                            Hwnd = hwnd,
                            Frame = frame,
                            Dpi = dpi,
                            FromCorner = new RECT
                            {
                                Left = button.Left - before.Right,
                                Top = button.Top - before.Top,
                                Right = button.Right - before.Right,
                                Bottom = button.Bottom - before.Top
                            },
                            UpdatedUtc = DateTime.UtcNow
                        });
                        found = true;
                    }
                }
                catch { }
                finally
                {
                    _probesWithoutResult = found ? 0 : _probesWithoutResult + 1;
                    Interlocked.Exchange(ref _uiaProbeInFlight, 0);
                }
            });
        }

        // The sizes in this class are for 100 % display scaling (96 DPI). Frames grow with the scaling.
        internal static int Scaled(int pixels, uint dpi)
        {
            return dpi <= 96 ? pixels : (int)(pixels * (long)dpi / 96);
        }

        internal static bool HasSizeOfCloseButton(double width, double height, uint dpi)
        {
            return width >= 24 && width <= Scaled(120, dpi) && height >= 16 && height <= Scaled(90, dpi);
        }

        // Bounded UIA tree walk that skips web Document subtrees (< 5 ms) and strictly
        // requires the rightmost top-corner window caption close button so browser tab
        // close buttons (also named "Close" / "\uB2EB\uAE30") are never misidentified.
        public static bool TryFindCloseButtonRectViaUia(IntPtr hwnd, RECT winRect, out RECT buttonRect)
        {
            buttonRect = default(RECT);
            bool foundAny = false;
            int bestRight = int.MinValue;
            try
            {
                var root = AutomationElement.FromHandle(hwnd);
                if (root == null) return false;

                var walker = TreeWalker.ControlViewWalker;
                var queue = new Queue<KeyValuePair<AutomationElement, int>>();
                queue.Enqueue(new KeyValuePair<AutomationElement, int>(root, 0));
                int visited = 0;
                const int maxVisited = 80;
                const int maxDepth = 5;

                uint dpi = NativeMethods.WindowDpi(hwnd);
                int topBandBottom = winRect.Top + Scaled(72, dpi);
                int rightEdgeMin = winRect.Right - Scaled(28, dpi);
                int rightEdgeMax = winRect.Right + Scaled(8, dpi);

                while (queue.Count > 0 && visited < maxVisited)
                {
                    var item = queue.Dequeue();
                    var el = item.Key;
                    int depth = item.Value;
                    visited++;

                    ControlType ct = null;
                    try { ct = el.Current.ControlType; } catch { continue; }

                    if (ct == ControlType.Document) continue;

                    if (ct == ControlType.Button)
                    {
                        string name = "";
                        string autoId = "";
                        try { name = el.Current.Name ?? ""; } catch { }
                        try { autoId = el.Current.AutomationId ?? ""; } catch { }

                        bool nameMatch =
                            string.Equals(name, "Close", StringComparison.OrdinalIgnoreCase) ||
                            string.Equals(name, "\uB2EB\uAE30", StringComparison.Ordinal) ||
                            string.Equals(autoId, "Close", StringComparison.OrdinalIgnoreCase) ||
                            string.Equals(autoId, "CloseButton", StringComparison.OrdinalIgnoreCase);

                        if (nameMatch)
                        {
                            System.Windows.Rect r;
                            try { r = el.Current.BoundingRectangle; } catch { continue; }
                            if (!r.IsEmpty && HasSizeOfCloseButton(r.Width, r.Height, dpi))
                            {
                                int left = (int)Math.Floor(r.Left);
                                int top = (int)Math.Floor(r.Top);
                                int right = (int)Math.Ceiling(r.Right);
                                int bottom = (int)Math.Ceiling(r.Bottom);
                                if (top <= topBandBottom && right >= rightEdgeMin && right <= rightEdgeMax)
                                {
                                    if (!foundAny || right > bestRight)
                                    {
                                        bestRight = right;
                                        buttonRect = new RECT { Left = left, Top = top, Right = right, Bottom = bottom };
                                        foundAny = true;
                                    }
                                }
                            }
                        }
                    }

                    if (depth >= maxDepth) continue;

                    AutomationElement child = null;
                    try { child = walker.GetFirstChild(el); } catch { child = null; }
                    int siblings = 0;
                    while (child != null && siblings < 25)
                    {
                        queue.Enqueue(new KeyValuePair<AutomationElement, int>(child, depth + 1));
                        siblings++;
                        try { child = walker.GetNextSibling(child); } catch { child = null; }
                    }
                }
            }
            catch { }
            return foundAny;
        }

        internal static bool RegistrationDue(bool enabled, IntPtr hook, long now, long retryAt)
        {
            return enabled && hook == IntPtr.Zero && now >= retryAt;
        }

        // Registration can fail on a busy or unavailable desktop. Retry on the UI
        // timer without changing the saved preference or installing a second hook.
        public void EnsureHook()
        {
            long now = Stopwatch.GetTimestamp();
            if (!RegistrationDue(_enabled, _hookHandle, now, _retryHookAt)) return;
            _retryHookAt = now + 5L * Stopwatch.Frequency;
            try
            {
                IntPtr hMod = NativeMethods.GetModuleHandle(null);
                _hookHandle = NativeMethods.SetWindowsHookEx(NativeMethods.WH_MOUSE_LL, _hookProc, hMod, 0);
            }
            catch (System.Runtime.InteropServices.ExternalException) { _hookHandle = IntPtr.Zero; }
        }

        // Windows drops a low-level hook without a word when its owner answered too slowly a few times. The handle
        // then still looks valid, so compare: the cursor moved, but not one callback came. Three such checks in a row
        // mean the hook is gone. (One alone can be a program that placed the cursor itself.)
        internal static int CountSilentMoves(int soFar, bool cursorMoved, bool callbackCame)
        {
            if (callbackCame) return 0;
            return cursorMoved ? soFar + 1 : soFar;
        }

        // Called on the UI timer. Returns true when the hook had to be registered again.
        public bool CheckHookAlive()
        {
            POINT cursor;
            if (_hookHandle == IntPtr.Zero || !NativeMethods.GetCursorPos(out cursor))
            {
                _lastCursorKnown = false;
                _silentMoves = 0;
                return false;
            }
            long calls = _mouseCalls;
            bool moved = _lastCursorKnown && (cursor.X != _lastCursor.X || cursor.Y != _lastCursor.Y);
            _silentMoves = CountSilentMoves(_silentMoves, moved, calls != _mouseCallsSeen);
            _mouseCallsSeen = calls;
            _lastCursor = cursor;
            _lastCursorKnown = true;
            if (_silentMoves < SILENT_MOVES_LIMIT || Stopwatch.GetTimestamp() < _retryHookAt) return false;
            _silentMoves = 0;
            UninstallHook();
            EnsureHook();
            return true;
        }

        private void UninstallHook()
        {
            _swallowNextLeftUp = false;
            if (_hookHandle != IntPtr.Zero)
            {
                try { NativeMethods.UnhookWindowsHookEx(_hookHandle); } catch { }
                _hookHandle = IntPtr.Zero;
            }
        }

        // Core mouse decision path shared identically by WH_MOUSE_LL and -SelfTest.
        // Returns true when the mouse message must be swallowed.
        public bool ProcessMouseMessage(int msg, POINT pt)
        {
            if (!_enabled) return false;

            if (msg == NativeMethods.WM_LBUTTONUP)
            {
                if (_swallowNextLeftUp)
                {
                    bool withinWindow = DateTime.UtcNow <= _swallowUpDeadlineUtc;
                    _swallowNextLeftUp = false;
                    return withinWindow;
                }
                return false;
            }

            if (msg != NativeMethods.WM_LBUTTONDOWN) return false;

            try
            {
                IntPtr hitWnd = NativeMethods.WindowFromPoint(pt);
                if (hitWnd == IntPtr.Zero) return false;

                IntPtr topWnd = NativeMethods.GetAncestor(hitWnd, NativeMethods.GA_ROOT);
                lock (_sync)
                {
                    if (!_trackedWindows.Contains(topWnd)) return false;
                }

                RECT winRect;
                if (!NativeMethods.GetWindowRect(topWnd, out winRect)) return false;

                uint dpi = NativeMethods.WindowDpi(topWnd);
                bool inTopRightCorner =
                    pt.X >= (winRect.Right - Scaled(160, dpi)) &&
                    pt.X <= (winRect.Right + 4) &&
                    pt.Y >= (winRect.Top - 4) &&
                    pt.Y <= (winRect.Top + Scaled(140, dpi));

                if (inTopRightCorner && IsOnlyWindow(topWnd) && IsPointOnCloseButton(topWnd, hitWnd, winRect, pt))
                {
                    _swallowNextLeftUp = true;
                    _swallowUpDeadlineUtc = DateTime.UtcNow.AddMilliseconds(2000);
                    if (_onCloseIntercepted != null)
                    {
                        _onCloseIntercepted(topWnd);
                    }
                    return true;
                }
            }
            catch { }
            return false;
        }

        // The tracked list is up to one timer pass old. A window opened or closed a moment ago decides whether this X
        // closes one of several windows or would end the browser, so count again for this click.
        private bool IsOnlyWindow(IntPtr topWnd)
        {
            if (_liveWindows != null)
            {
                ICollection<IntPtr> now = _liveWindows();
                return now.Count == 1 && now.Contains(topWnd);
            }
            lock (_sync)
            {
                return _trackedWindows.Count == 1 && _trackedWindows.Contains(topWnd);
            }
        }

        private IntPtr MouseHookCallback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            if (nCode >= 0) _mouseCalls++;
            if (nCode >= 0 && _enabled)
            {
                int msg = wParam.ToInt32();
                if (msg == NativeMethods.WM_LBUTTONDOWN || msg == NativeMethods.WM_LBUTTONUP)
                {
                    var info = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
                    if (ProcessMouseMessage(msg, info.pt))
                    {
                        return new IntPtr(1);
                    }
                }
            }
            return NativeMethods.CallNextHookEx(_hookHandle, nCode, wParam, lParam);
        }

        // The answer to "is this click on the Close button?" from what is known. Pure, so -PolicyTest can check it.
        //   onSpot  the point lies on the remembered button of a window with this layout
        //   fresh   that button was read from this very window a short while ago
        //   answer  what the window said to WM_NCHITTEST; null when it did not answer in time
        internal static bool IsCloseClick(bool onSpot, bool fresh, int? answer)
        {
            if (onSpot && fresh) return true;
            if (answer.HasValue) return answer.Value == NativeMethods.HTCLOSE;
            // A busy browser must not lose its window just because it could not answer: use what it showed before.
            return onSpot;
        }

        private static int? AskHitTest(IntPtr window, POINT pt, int limitMs)
        {
            IntPtr hit;
            IntPtr ok = NativeMethods.SendMessageTimeout(
                window,
                NativeMethods.WM_NCHITTEST,
                IntPtr.Zero,
                NativeMethods.MakeScreenLParam(pt.X, pt.Y),
                NativeMethods.SMTO_ABORTIFHUNG | NativeMethods.SMTO_BLOCK,
                (uint)limitMs,
                out hit);
            return ok == IntPtr.Zero ? (int?)null : unchecked((int)hit.ToInt64());
        }

        private bool IsPointOnCloseButton(IntPtr topWnd, IntPtr hitWnd, RECT winRect, POINT pt)
        {
            bool onSpot = false, fresh = false;
            lock (_sync)
            {
                var spot = SpotFor(topWnd, false);
                if (spot != null)
                {
                    onSpot = spot.On(winRect).Contains(pt.X, pt.Y);
                    fresh = spot.Hwnd == topWnd && spot.AgeSeconds(DateTime.UtcNow) <= SPOT_FRESH_SECONDS;
                }
            }
            if (onSpot && fresh) return true;   // no question to the browser needed

            var asked = Stopwatch.StartNew();
            int? answer = AskHitTest(topWnd, pt, HIT_TEST_MS);
            // A child window can draw the button itself. Both questions together take no longer than HIT_TEST_MS.
            int left = HIT_TEST_MS - (int)asked.ElapsedMilliseconds;
            if (answer.HasValue && answer.Value != NativeMethods.HTCLOSE && hitWnd != topWnd && left > 0)
            {
                answer = AskHitTest(hitWnd, pt, left);
            }
            return IsCloseClick(onSpot, fresh, answer);
        }

        public void Dispose()
        {
            _enabled = false;
            UninstallHook();
        }
    }

    internal sealed class TaskbarBridge : IDisposable
    {
        private object _comObj;
        private ITaskbarList _list;
        private IntPtr _lastTrayWnd = IntPtr.Zero;

        public bool EnsureReady(out bool shellChanged)
        {
            shellChanged = false;
            IntPtr curTray = NativeMethods.FindWindow("Shell_TrayWnd", null);
            if (curTray == IntPtr.Zero)
            {
                ReleaseCom();
                _lastTrayWnd = IntPtr.Zero;
                return false;
            }
            if (_list != null && curTray == _lastTrayWnd)
            {
                return true;
            }
            ReleaseCom();
            _lastTrayWnd = curTray;
            shellChanged = true;
            try
            {
                _comObj = new TaskbarListComObject();
                var tb = (ITaskbarList)_comObj;
                int hr = tb.HrInit();
                if (hr == 0)
                {
                    _list = tb;
                    return true;
                }
            }
            catch
            {
                // Ignore shell initialization errors on non-interactive desktops.
            }
            ReleaseCom();
            return false;
        }

        public bool DeleteTab(IntPtr hwnd)
        {
            Outside.TaskbarButton(hwnd, true);
            bool changed;
            if (!EnsureReady(out changed) || _list == null) return false;
            try { return _list.DeleteTab(hwnd) == 0; } catch { return false; }
        }

        public bool AddTab(IntPtr hwnd)
        {
            Outside.TaskbarButton(hwnd, false);
            bool changed;
            if (!EnsureReady(out changed) || _list == null) return false;
            try { return _list.AddTab(hwnd) == 0; } catch { return false; }
        }

        private void ReleaseCom()
        {
            _list = null;
            if (_comObj != null)
            {
                try { Marshal.ReleaseComObject(_comObj); } catch { }
                _comObj = null;
            }
        }

        public void Dispose()
        {
            ReleaseCom();
        }
    }

    internal enum HiddenState { Waiting, Away, Back }

    internal sealed class BrowserProcess
    {
        public DateTime Started;
        public string Path;
    }

    internal sealed class HiddenEntry
    {
        public HideMode AppliedMode;
        public string LastTitle;
        public DateTime LastEnforced;   // both are NativeMethods.AwakeTime
        public DateTime Requested;
        public bool Settled;   // seen minimized or hidden since the request

        // Requests are posted, so a busy browser carries them out later. Until then its window is still open, which
        // must not look like a window that the user brought back.
        public static HiddenState StateOf(bool away, bool settled, double sinceRequestMs, bool hung)
        {
            if (away) return HiddenState.Away;
            if (!settled && (hung || sinceRequestMs < 5000)) return HiddenState.Waiting;
            return HiddenState.Back;
        }
    }

    // The options the browser gets when it is opened again: the switches it was started with (another profile folder,
    // for example), without pages to open and without the ones that belong to one particular start.
    public static class RelaunchOptions
    {
        private const string Restore = "--restore-last-session";
        private static readonly string[] OneTime =
        {
            "restore-last-session", "restart", "no-startup-window", "new-window", "new-tab", "incognito", "guest", "app", "app-id",
            "app-launch-source", "app-launch-url-for-shortcuts-menu-item", "notification-launch-id", "notification-inline-reply",
            "win-jumplist-action", "from-installer", "make-default-browser", "uninstall", "remote-debugging-pipe", "type"
        };

        // Reads the arguments the way Chromium does: "--", "-" and "/" begin a switch, and nothing is a switch after
        // "--" or --single-argument. Windows opens links and files with --single-argument, so what follows is a name
        // that somebody else chose. It must never become a switch here.
        public static string Build(string[] arguments)
        {
            var text = new StringBuilder(Restore);
            foreach (string argument in arguments ?? new string[0])
            {
                if (argument == "--") break;
                string option = WithoutPrefix(argument);
                int equals = option.IndexOf('=');
                string name = (equals < 0 ? option : option.Substring(0, equals)).ToLowerInvariant();
                if (name == "single-argument") break;
                if (name.Length > 0 && Array.IndexOf(OneTime, name) < 0) text.Append(' ').Append(Quote("--" + option));
            }
            return text.ToString();
        }

        private static string WithoutPrefix(string argument)
        {
            foreach (string prefix in new[] { "--", "-", "/" })
                if (argument != null && argument.StartsWith(prefix, StringComparison.Ordinal)) return argument.Substring(prefix.Length);
            return "";
        }

        // The quoting that CommandLineToArgvW and the C runtime undo.
        public static string Quote(string argument)
        {
            if (argument.Length > 0 && argument.IndexOfAny(new[] { ' ', '\t', '\n', '\v', '"' }) < 0) return argument;
            var text = new StringBuilder("\"");
            int slashes = 0;
            foreach (char c in argument)
            {
                if (c == '\\') { slashes++; continue; }
                if (c == '"') text.Append('\\', 2 * slashes + 1);
                else text.Append('\\', slashes);
                slashes = 0;
                text.Append(c);
            }
            return text.Append('\\', 2 * slashes).Append('"').ToString();
        }
    }

    internal sealed class BroadcastListenerWindow : NativeWindow, IDisposable
    {
        private readonly uint _ipcMsg;
        private readonly uint _taskbarCreatedMsg;
        private readonly uint _internalHideMsg;
        private readonly Action<TrayIpcCommand> _onCommand;
        private readonly Action _onTaskbarCreated;
        private readonly Action<IntPtr> _onInternalHide;

        public BroadcastListenerWindow(
            uint ipcMsg,
            uint taskbarCreatedMsg,
            uint internalHideMsg,
            Action<TrayIpcCommand> onCommand,
            Action onTaskbarCreated,
            Action<IntPtr> onInternalHide)
        {
            _ipcMsg = ipcMsg;
            _taskbarCreatedMsg = taskbarCreatedMsg;
            _internalHideMsg = internalHideMsg;
            _onCommand = onCommand;
            _onTaskbarCreated = onTaskbarCreated;
            _onInternalHide = onInternalHide;
            var cp = new CreateParams();
            cp.Caption = "CloseToTrayHelperIpcListener";
            cp.X = 0;
            cp.Y = 0;
            cp.Width = 0;
            cp.Height = 0;
            cp.Style = 0;
            cp.ExStyle = 0x00000080; // WS_EX_TOOLWINDOW
            cp.Parent = IntPtr.Zero; // Top-level invisible window receives HWND_BROADCAST
            CreateHandle(cp);
        }

        protected override void WndProc(ref Message m)
        {
            uint msg = unchecked((uint)m.Msg);
            if (_internalHideMsg != 0 && msg == _internalHideMsg)
            {
                if (_onInternalHide != null) _onInternalHide(m.WParam);
                return;
            }
            if (_ipcMsg != 0 && msg == _ipcMsg)
            {
                int cmdCode = m.WParam.ToInt32();
                if (Enum.IsDefined(typeof(TrayIpcCommand), cmdCode))
                {
                    _onCommand((TrayIpcCommand)cmdCode);
                }
                return;
            }
            if (_taskbarCreatedMsg != 0 && msg == _taskbarCreatedMsg)
            {
                _onTaskbarCreated();
                return;
            }
            base.WndProc(ref m);
        }

        public void Dispose()
        {
            if (Handle != IntPtr.Zero)
            {
                DestroyHandle();
            }
        }
    }

    public static class AsideIpc
    {
        public const string MutexName = @"Local\Close-To-Tray-Helper";
        public const string ListenerWindowCaption = "CloseToTrayHelperIpcListener";
        public const string IpcMessageName = "CloseToTrayHelper_Command_v1";
        public const string InternalHideMessageName = "CloseToTrayHelper_InternalHide_v1";

        public static IntPtr FindListenerWindow()
        {
            return NativeMethods.FindWindow(null, ListenerWindowCaption);
        }

        public static bool IsHelperRunning()
        {
            return FindListenerWindow() != IntPtr.Zero;
        }

        public static bool SendCommand(TrayIpcCommand cmd)
        {
            IntPtr target = FindListenerWindow();
            if (target == IntPtr.Zero) return false;
            // The program the user just started may bring a window to the front; pass that right on to the helper.
            uint helper;
            NativeMethods.GetWindowThreadProcessId(target, out helper);
            if (helper != 0) NativeMethods.AllowSetForegroundWindow((int)helper);
            uint msg = NativeMethods.RegisterWindowMessage(IpcMessageName);
            if (msg == 0) return false;
            return NativeMethods.PostMessage(target, msg, new IntPtr((int)cmd), IntPtr.Zero);
        }
    }

    public enum AudioState { Unknown, Playing, Silent }

    // A probe belongs to exactly one process group. Capture birth times before sampling,
    // then check them again on consumption so even a recycled PID invalidates silence.
    internal sealed class AudioSample
    {
        private readonly long _started;
        private readonly Dictionary<int, DateTime> _births = new Dictionary<int, DateTime>();
        private AudioState _state = AudioState.Unknown;

        internal AudioSample(long started) { _started = started; }

        internal void Measure(HashSet<int> pids, Func<int, DateTime> birth, Func<AudioState> probe)
        {
            try
            {
                foreach (int pid in pids)
                {
                    DateTime created = birth(pid);
                    if (created == DateTime.MinValue) return;
                    _births.Add(pid, created);
                }
                _state = probe();
            }
            catch { _state = AudioState.Unknown; }
        }

        internal AudioState ForGroup(HashSet<int> pids, Func<int, DateTime> birth, long now)
        {
            long age = now - _started;
            if (age < 0 || age >= 5 * Stopwatch.Frequency || pids.Count == 0 || pids.Count != _births.Count)
                return AudioState.Unknown;
            foreach (int pid in pids)
            {
                DateTime created;
                if (!_births.TryGetValue(pid, out created) || birth(pid) != created) return AudioState.Unknown;
            }
            return _state;
        }
    }

    public sealed class RestartInputs
    {
        public bool Enabled;
        public bool Manual;
        public bool BrowserRunning;
        public int WindowCount;
        public bool AnyWindowShown;
        public bool CanRelaunch;
        public bool Busy;
        public bool CliRunning;
        public int CliQuietSeconds = int.MaxValue;
        public int CliQuietRequiredSeconds;
        public bool FullScreenBusy;
        public AudioState Audio = AudioState.Unknown;
        public bool NoExitSameProcess;
        public double SharedGB = -1;
        public double ThresholdGB;
        public double UptimeHours = -1;
        public double AfterHours;
        public int IdleSeconds;
        public int IdleRequiredSeconds;
        public DateTime NowUtc;
        public DateTime BackoffUntilUtc = DateTime.MinValue;
    }

    // Decides whether the browser may be restarted now. Pure: no window, process or clock access.
    public static class RestartPolicy
    {
        public const string Restart = "restart";

        // Everything Decide can answer while automatic restart is on, plus "audio-check" (the sound probe is running).
        public static readonly string[] Answers =
        {
            Restart, "not-running", "no-windows", "multi-window", "no-relaunch-path", "busy", "cli-running", "backoff",
            "no-exit-earlier", "unmeasurable", "below-threshold", "cli-recent", "window-open", "full-screen", "not-idle",
            "media-playing", "audio-unknown", "audio-check"
        };

        public static string Decide(RestartInputs i)
        {
            if (i == null) return "invalid";
            if (!i.BrowserRunning) return "not-running";
            if (i.WindowCount <= 0) return "no-windows";
            // Windows closed one at a time come back only as the last one, so several windows are never restarted.
            if (i.WindowCount > 1) return "multi-window";
            if (!i.CanRelaunch) return "no-relaunch-path";
            if (i.Busy) return "busy";
            if (i.CliRunning) return "cli-running";
            if (i.Manual) return Restart;
            if (!i.Enabled) return "off";
            if (i.NowUtc < i.BackoffUntilUtc) return "backoff";
            if (i.NoExitSameProcess) return "no-exit-earlier";
            bool byMemory = i.ThresholdGB > 0 && i.SharedGB >= i.ThresholdGB;
            bool byTime = i.AfterHours > 0 && i.UptimeHours >= i.AfterHours;
            if (!byMemory && !byTime)
            {
                if (i.ThresholdGB > 0 && i.SharedGB < 0 && i.AfterHours <= 0) return "unmeasurable";
                return "below-threshold";
            }
            if (i.CliQuietSeconds < i.CliQuietRequiredSeconds) return "cli-recent";
            if (i.AnyWindowShown) return "window-open";
            if (i.FullScreenBusy) return "full-screen";
            if (i.IdleSeconds < i.IdleRequiredSeconds) return "not-idle";
            // Reaching this gate is the only reason to start a Core Audio probe.
            if (i.Audio == AudioState.Playing) return "media-playing";
            if (i.Audio != AudioState.Silent) return "audio-unknown";
            return Restart;
        }

        // A balloon is worth showing when memory is twice the threshold (twice 4 GB when the memory trigger is off)
        // and no restart is starting. It also appears while automatic restart is turned off.
        public static bool ShouldWarn(RestartInputs i, string decision)
        {
            if (i == null || i.Manual) return false;
            // "audio-check" is a restart waiting only for the sound probe's answer (a fraction of a second).
            if (decision == Restart || decision == "audio-check" || decision == "not-running" || decision == "busy") return false;
            double basis = i.ThresholdGB > 0 ? i.ThresholdGB : 4.0;
            return i.SharedGB >= 2 * basis;
        }

        // Table of fixed cases for -PolicyTest and -SelfTest: "ok=<bool>;cases=<n>;failed=<names>".
        public static string RunTable()
        {
            var failed = new List<string>();
            int count = 0;
            DateTime now = new DateTime(2026, 1, 1, 12, 0, 0, DateTimeKind.Utc);
            Func<RestartInputs> baseCase = () =>
            {
                var b = new RestartInputs();
                b.Audio = AudioState.Silent;
                b.Enabled = true;
                b.BrowserRunning = true;
                b.WindowCount = 1;
                b.CanRelaunch = true;
                b.SharedGB = 5;
                b.ThresholdGB = 4;
                b.UptimeHours = 10;
                b.AfterHours = 0;
                b.IdleSeconds = 900;
                b.IdleRequiredSeconds = 600;
                b.CliQuietSeconds = int.MaxValue;
                b.CliQuietRequiredSeconds = 900;
                b.NowUtc = now;
                return b;
            };
            Action<string, RestartInputs, string> check = (name, input, expected) =>
            {
                count++;
                string got = Decide(input);
                if (got != expected || (got != "off" && Array.IndexOf(Answers, got) < 0)) failed.Add(name + ":" + got);
            };
            Action<string, RestartInputs, bool> warn = (name, input, expected) =>
            {
                count++;
                if (ShouldWarn(input, Decide(input)) != expected) failed.Add(name);
            };
            RestartInputs c;
            c = baseCase(); check("memory-idle-in-tray-restarts", c, Restart);
            c = baseCase(); c.SharedGB = 4; check("equal-threshold-restarts", c, Restart);
            c = baseCase(); c.SharedGB = 1; check("below-threshold", c, "below-threshold");
            c = baseCase(); c.IdleSeconds = 60; check("not-idle", c, "not-idle");
            c = baseCase(); c.IdleSeconds = 600; check("idle-boundary-restarts", c, Restart);
            c = baseCase(); c.CliRunning = true; check("cli-running", c, "cli-running");
            c = baseCase(); c.CliQuietSeconds = 60; check("cli-recent", c, "cli-recent");
            c = baseCase(); c.CliQuietSeconds = 900; check("cli-quiet-boundary-restarts", c, Restart);
            c = baseCase(); c.AnyWindowShown = true; check("window-open", c, "window-open");
            c = baseCase(); c.FullScreenBusy = true; check("full-screen", c, "full-screen");
            c = baseCase(); c.Audio = AudioState.Playing; check("media-playing", c, "media-playing");
            c = baseCase(); c.Audio = AudioState.Unknown; check("audio-unavailable", c, "audio-unknown");
            c.Manual = true; check("manual-unknown-audio", c, Restart);
            c.CliRunning = true; check("manual-unknown-audio-cli-busy", c, "cli-running");
            c = baseCase(); c.Audio = AudioState.Unknown; c.SharedGB = -1; c.AfterHours = 1;
            check("uptime-needs-silence", c, "audio-unknown");

            var group = new HashSet<int> { 1, 2 };
            Func<int, DateTime> birth = pid => now.AddMinutes(-pid);
            long when = 10 * Stopwatch.Frequency;
            var sample = new AudioSample(when);
            sample.Measure(group, birth, () => AudioState.Silent);
            c = baseCase(); c.Audio = sample.ForGroup(group, birth, when + 5 * Stopwatch.Frequency - 1);
            check("fresh-silence", c, Restart);
            c.Audio = sample.ForGroup(group, birth, when + 5 * Stopwatch.Frequency);
            check("slow-or-expired-silence", c, "audio-unknown");
            c.Audio = sample.ForGroup(new HashSet<int> { 1, 3 }, birth, when);
            check("audio-group-changed", c, "audio-unknown");
            c.Audio = sample.ForGroup(group, pid => now, when);
            check("audio-pid-recycled", c, "audio-unknown");
            var active = new AudioSample(when);
            active.Measure(group, birth, () => AudioState.Playing);
            c.Audio = active.ForGroup(group, birth, when);
            check("audio-probe-active", c, "media-playing");
            var unreadable = new AudioSample(when);
            unreadable.Measure(group, pid => DateTime.MinValue, () => AudioState.Silent);
            c.Audio = unreadable.ForGroup(group, birth, when);
            check("audio-process-unreadable", c, "audio-unknown");
            var broken = new AudioSample(when);
            broken.Measure(group, birth, () => { throw new InvalidOperationException(); });
            c.Audio = broken.ForGroup(group, birth, when);
            check("audio-probe-failed", c, "audio-unknown");
            c.SharedGB = 9; warn("warn-when-audio-unknown", c, true);

            c = baseCase(); c.WindowCount = 2; check("multi-window", c, "multi-window");
            c = baseCase(); c.Enabled = false; check("off", c, "off");
            c = baseCase(); c.BackoffUntilUtc = now.AddHours(1); check("backoff", c, "backoff");
            c = baseCase(); c.BackoffUntilUtc = now.AddHours(-1); check("backoff-over", c, Restart);
            c = baseCase(); c.NoExitSameProcess = true; check("no-exit-earlier", c, "no-exit-earlier");
            c = baseCase(); c.BrowserRunning = false; check("not-running", c, "not-running");
            c = baseCase(); c.WindowCount = 0; check("no-windows", c, "no-windows");
            c = baseCase(); c.CanRelaunch = false; check("no-relaunch-path", c, "no-relaunch-path");
            c = baseCase(); c.Busy = true; check("busy", c, "busy");
            c = baseCase(); c.Manual = true; c.Enabled = false; c.SharedGB = 0.1; c.IdleSeconds = 0; c.AnyWindowShown = true;
            c.CliQuietSeconds = 0; c.FullScreenBusy = true; c.BackoffUntilUtc = now.AddHours(1); c.NoExitSameProcess = true;
            c.Audio = AudioState.Playing;
            check("manual-overrides-the-automatic-conditions", c, Restart);
            c = baseCase(); c.Manual = true; c.Busy = true; check("manual-waits-when-busy", c, "busy");
            c = baseCase(); c.Manual = true; c.CliRunning = true; check("manual-respects-a-running-cli", c, "cli-running");
            c = baseCase(); c.Manual = true; c.CanRelaunch = false; check("manual-needs-relaunch-path", c, "no-relaunch-path");
            c = baseCase(); c.Manual = true; c.WindowCount = 2; check("manual-needs-one-window", c, "multi-window");
            c = baseCase(); c.Manual = true; c.WindowCount = 0; check("manual-needs-a-window", c, "no-windows");
            c = baseCase(); c.SharedGB = -1; check("unmeasurable", c, "unmeasurable");
            c = baseCase(); c.SharedGB = -1; c.AfterHours = 24; c.UptimeHours = 30; check("uptime-restarts", c, Restart);
            c = baseCase(); c.SharedGB = -1; c.AfterHours = 24; c.UptimeHours = 5; check("uptime-below", c, "below-threshold");
            c = baseCase(); c.ThresholdGB = 0; c.SharedGB = 100; check("memory-trigger-off", c, "below-threshold");
            c = baseCase(); c.SharedGB = 9; c.IdleSeconds = 60; warn("warn-when-high-and-user-active", c, true);
            c = baseCase(); c.SharedGB = 9; warn("no-warn-when-restarting", c, false);
            c = baseCase(); c.SharedGB = 9; c.IdleSeconds = 60; c.Enabled = false; warn("warn-even-when-off", c, true);
            c = baseCase(); c.SharedGB = 7; c.IdleSeconds = 60; warn("no-warn-below-twice", c, false);
            c = baseCase(); c.SharedGB = 9; c.Audio = AudioState.Playing; warn("warn-when-high-and-media-playing", c, true);
            c = baseCase(); c.SharedGB = 9; count++; if (ShouldWarn(c, "audio-check")) failed.Add("no-warn-while-checking-sound");
            c = baseCase(); c.ThresholdGB = 0; c.SharedGB = 9; warn("warn-with-memory-trigger-off", c, true);
            c = baseCase(); c.SharedGB = 9; c.Manual = true; c.CliRunning = true; warn("no-warn-for-manual", c, false);
            Action<string, bool> verify = (name, ok) => { count++; if (!ok) failed.Add(name); };
            var one = new IntPtr(1);
            var two = new IntPtr(2);
            verify("hook-off", !CloseButtonInterceptor.RegistrationDue(false, IntPtr.Zero, 8, 0));
            verify("hook-backoff", !CloseButtonInterceptor.RegistrationDue(true, IntPtr.Zero, 4, 5));
            verify("hook-retry", CloseButtonInterceptor.RegistrationDue(true, IntPtr.Zero, 5, 5));
            verify("hook-no-duplicate", !CloseButtonInterceptor.RegistrationDue(true, one, 8, 5));
            verify("silent-moves-count", CloseButtonInterceptor.CountSilentMoves(1, true, false) == 2);
            verify("silent-moves-end-with-a-callback", CloseButtonInterceptor.CountSilentMoves(2, true, true) == 0);
            verify("silent-moves-need-a-move", CloseButtonInterceptor.CountSilentMoves(1, false, false) == 1);

            const int closeCode = NativeMethods.HTCLOSE;
            const int clientCode = 1;
            verify("click-fresh-spot", CloseButtonInterceptor.IsCloseClick(true, true, null));
            verify("click-window-says-close", CloseButtonInterceptor.IsCloseClick(false, false, closeCode));
            verify("click-old-spot-window-says-close", CloseButtonInterceptor.IsCloseClick(true, false, closeCode));
            verify("click-old-spot-window-says-no", !CloseButtonInterceptor.IsCloseClick(true, false, clientCode));
            verify("click-elsewhere-window-says-no", !CloseButtonInterceptor.IsCloseClick(false, true, clientCode));
            verify("click-old-spot-no-answer", CloseButtonInterceptor.IsCloseClick(true, false, null));
            verify("click-elsewhere-no-answer", !CloseButtonInterceptor.IsCloseClick(false, true, null));

            verify("button-size-normal", CloseButtonInterceptor.HasSizeOfCloseButton(46, 41, 96));
            verify("button-size-scaled", CloseButtonInterceptor.HasSizeOfCloseButton(138, 123, 288));
            verify("button-size-too-large", !CloseButtonInterceptor.HasSizeOfCloseButton(138, 123, 96));
            verify("button-size-too-small", !CloseButtonInterceptor.HasSizeOfCloseButton(20, 41, 96));
            verify("button-size-unknown-scaling", CloseButtonInterceptor.HasSizeOfCloseButton(46, 41, 0));

            verify("hidden-seen-away", HiddenEntry.StateOf(true, false, 0, false) == HiddenState.Away);
            verify("hidden-request-on-its-way", HiddenEntry.StateOf(false, false, 400, false) == HiddenState.Waiting);
            verify("hidden-request-ignored", HiddenEntry.StateOf(false, false, 5000, false) == HiddenState.Back);
            verify("hidden-browser-hangs", HiddenEntry.StateOf(false, false, 60000, true) == HiddenState.Waiting);
            verify("hidden-user-brought-it-back", HiddenEntry.StateOf(false, true, 100, false) == HiddenState.Back);

            verify("idle-seconds", NativeMethods.IdleSecondsBetween(15999, 5000) == 10);
            verify("idle-seconds-after-wrap", NativeMethods.IdleSecondsBetween(5000, unchecked((uint)-5000)) == 10);
            string fullScreen = "";
            for (int state = 0; state < 9; state++) if (NativeMethods.IsFullScreenState(state)) fullScreen += state;
            verify("full-screen-states", fullScreen == "2347");
            verify("sound-states", !AudioActivity.IsActive(0) && AudioActivity.IsActive(1) && !AudioActivity.IsActive(2));
            verify("bytes-to-gb", MemoryProbe.ToGB(5368709120) == 5 && MemoryProbe.ToGB(-1) == -1);

            Action<string, string[], string> options = (name, given, expected) =>
                verify(name, RelaunchOptions.Build(given) == "--restore-last-session" + expected);
            options("relaunch-plain", new string[0], "");
            options("relaunch-unreadable", null, "");
            options("relaunch-keeps-profile", new[] { "--user-data-dir=D:\\p", "--profile-directory=Work" }, " --user-data-dir=D:\\p --profile-directory=Work");
            options("relaunch-quotes-spaces", new[] { "--user-data-dir=D:\\my data\\" }, " \"--user-data-dir=D:\\my data\\\\\"");
            options("relaunch-drops-pages", new[] { "https://example.com/", "file.html", "--single-argument", "https://example.com/" }, "");
            options("relaunch-file-name-is-no-switch", new[] { "--user-data-dir=D:\\p", "--single-argument", "C:\\x\\Invoice", "--gpu-launcher=x.exe", ".pdf" }, " --user-data-dir=D:\\p");
            options("relaunch-nothing-after-the-end-mark", new[] { "--lang=en", "--", "--no-sandbox" }, " --lang=en");
            options("relaunch-drops-one-time", new[] { "--restore-last-session", "--restart", "--no-startup-window", "--app=https://example.com/", "--Incognito", "-", "/" }, "");
            options("relaunch-other-prefixes", new[] { "-user-data-dir=D:\\p", "/lang=en", "/new-window" }, " --user-data-dir=D:\\p --lang=en");
            verify("quote-inner-quote", RelaunchOptions.Quote("a \\\"b") == "\"a \\\\\\\"b\"");

            verify("json-text", AsideTrayContext.JsonText("C:\\a\"\uac00") == "\"C:\\\\a\\\"\\uac00\"");
            verify("tooltip-length", AsideTrayContext.MaxTipLength() <= 63);
            verify("texts-in-both-languages", UiText.MissingStatus().Length == 0);

            const string image = @"C:\fixture\Aside.exe";
            var recovery = new WindowRecovery(image);
            verify("start-is-not-recovery", !recovery.Confirmed);
            verify("window-required", !recovery.Observe(IntPtr.Zero, 1, image));
            verify("other-install", !recovery.Observe(one, 1, @"C:\other\Aside.exe"));
            verify("unreadable-image", !recovery.Observe(one, 1, null));
            recovery.Observe(one, 1, image);
            recovery.Observe(one, 1, image);
            recovery.Missing();
            recovery.Observe(one, 1, image);
            verify("transient-window", !recovery.Confirmed);
            recovery.Observe(one, 1, image);
            recovery.Observe(one, 2, image);
            verify("changed-owner", !recovery.Confirmed);
            recovery.Observe(one, 2, image);
            recovery.Observe(two, 2, image);
            verify("changed-handle", !recovery.Confirmed);
            recovery.Observe(two, 2, image);
            recovery.Observe(two, 2, image.ToLowerInvariant());
            verify("same-window-recovered", recovery.Confirmed);
            return string.Format("ok={0};cases={1};failed={2}", failed.Count == 0, count, string.Join(",", failed.ToArray()));
        }
    }

    // Check playback and recording. Only a complete enumeration can establish silence.
    public static class AudioActivity
    {
        [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
        private class MMDeviceEnumeratorComObject { }

        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IMMDeviceEnumerator
        {
            [PreserveSig] int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
        }

        [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IMMDeviceCollection
        {
            [PreserveSig] int GetCount(out int count);
            [PreserveSig] int Item(int index, out IMMDevice device);
        }

        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IMMDevice
        {
            [PreserveSig] int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
        }

        [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionManager2
        {
            [PreserveSig] int GetAudioSessionControl(IntPtr sessionGuid, int streamFlags, out IntPtr sessionControl);
            [PreserveSig] int GetSimpleAudioVolume(IntPtr sessionGuid, int streamFlags, out IntPtr audioVolume);
            [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
        }

        [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionEnumerator
        {
            [PreserveSig] int GetCount(out int count);
            [PreserveSig] int GetSession(int index, out IAudioSessionControl2 session);
        }

        [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IAudioSessionControl2
        {
            [PreserveSig] int GetState(out int state);
            [PreserveSig] int GetDisplayName(out IntPtr name);
            [PreserveSig] int SetDisplayName(IntPtr name, IntPtr eventContext);
            [PreserveSig] int GetIconPath(out IntPtr path);
            [PreserveSig] int SetIconPath(IntPtr path, IntPtr eventContext);
            [PreserveSig] int GetGroupingParam(out Guid groupingId);
            [PreserveSig] int SetGroupingParam(IntPtr groupingId, IntPtr eventContext);
            [PreserveSig] int RegisterAudioSessionNotification(IntPtr client);
            [PreserveSig] int UnregisterAudioSessionNotification(IntPtr client);
            [PreserveSig] int GetSessionIdentifier(out IntPtr id);
            [PreserveSig] int GetSessionInstanceIdentifier(out IntPtr id);
            [PreserveSig] int GetProcessId(out uint pid);
        }

        private const int EDataFlowAll = 2;            // render and capture endpoints
        private const int DeviceStateActive = 1;
        private const int ClsctxAll = 23;

        // Core Audio knows 0 (inactive), 1 (active) and 2 (expired).
        internal static bool IsActive(int sessionState)
        {
            return sessionState == 1;
        }

        public static AudioState Probe(HashSet<int> pids)
        {
            if (pids == null || pids.Count == 0) return AudioState.Unknown;
            var held = new List<object>();
            try
            {
                var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumeratorComObject();
                held.Add(enumerator);
                IMMDeviceCollection devices;
                if (enumerator.EnumAudioEndpoints(EDataFlowAll, DeviceStateActive, out devices) != 0 || devices == null)
                    return AudioState.Unknown;
                held.Add(devices);
                int deviceCount;
                if (devices.GetCount(out deviceCount) != 0 || deviceCount < 0) return AudioState.Unknown;
                Guid managerId = typeof(IAudioSessionManager2).GUID;
                for (int d = 0; d < deviceCount; d++)
                {
                    IMMDevice device;
                    if (devices.Item(d, out device) != 0 || device == null) return AudioState.Unknown;
                    held.Add(device);
                    object managerObject;
                    if (device.Activate(ref managerId, ClsctxAll, IntPtr.Zero, out managerObject) != 0 || managerObject == null)
                        return AudioState.Unknown;
                    held.Add(managerObject);
                    IAudioSessionEnumerator sessions;
                    if (((IAudioSessionManager2)managerObject).GetSessionEnumerator(out sessions) != 0 || sessions == null)
                        return AudioState.Unknown;
                    held.Add(sessions);
                    int sessionCount;
                    if (sessions.GetCount(out sessionCount) != 0 || sessionCount < 0) return AudioState.Unknown;
                    for (int s = 0; s < sessionCount; s++)
                    {
                        IAudioSessionControl2 session;
                        if (sessions.GetSession(s, out session) != 0 || session == null) return AudioState.Unknown;
                        held.Add(session);
                        int state;
                        uint pid;
                        if (session.GetState(out state) != 0 || state < 0 || state > 2) return AudioState.Unknown;
                        if (!IsActive(state)) continue;
                        if (session.GetProcessId(out pid) != 0) return AudioState.Unknown;
                        if (pids.Contains((int)pid)) return AudioState.Playing;
                    }
                }
                return AudioState.Silent;
            }
            catch { return AudioState.Unknown; }
            finally
            {
                for (int n = held.Count - 1; n >= 0; n--)
                {
                    try { Marshal.ReleaseComObject(held[n]); } catch { }
                }
            }
        }
    }

    public static class MemoryProbe
    {
        // Largest shared commit, in bytes, over the given processes; -1 when none could be read.
        public static long MaxSharedCommit(IEnumerable<int> pids)
        {
            long best = -1;
            foreach (int pid in pids)
            {
                long v = SharedCommit(pid);
                if (v > best) best = v;
            }
            return best;
        }

        // -1 stays -1 (not measurable).
        internal static double ToGB(long bytes)
        {
            return bytes < 0 ? -1 : bytes / (1024.0 * 1024.0 * 1024.0);
        }

        // Opens the process only with PROCESS_QUERY_LIMITED_INFORMATION (the right Task Manager uses).
        public static long SharedCommit(int pid)
        {
            IntPtr h = NativeMethods.OpenProcess(NativeMethods.PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (h == IntPtr.Zero) return -1;
            try
            {
                var c = new PROCESS_MEMORY_COUNTERS_EX2();
                uint size = (uint)Marshal.SizeOf(typeof(PROCESS_MEMORY_COUNTERS_EX2));
                c.cb = size;
                if (!NativeMethods.GetProcessMemoryInfoEx2(h, ref c, size)) return -1;
                // Without the EX2 structure the call still succeeds but writes a smaller cb back: no value then.
                if (c.cb < size) return -1;
                if (c.SharedCommitUsage > (ulong)long.MaxValue) return long.MaxValue;
                return (long)c.SharedCommitUsage;
            }
            catch
            {
                return -1;
            }
            finally
            {
                NativeMethods.CloseHandle(h);
            }
        }
    }

    // Only the UI thread examines the window list. The restart worker reads
    // the confirmation flag and keeps the stop guard until a bounded deadline.
    internal sealed class WindowRecovery
    {
        private readonly string _exe;
        private IntPtr _window;
        private int _pid;
        private int _observations;
        public volatile bool Confirmed;

        public WindowRecovery(string exe) { _exe = exe; }

        public bool Observe(IntPtr window, int pid, string image)
        {
            if (window == IntPtr.Zero || pid <= 0 || string.IsNullOrEmpty(image)
                || !string.Equals(image, _exe, StringComparison.OrdinalIgnoreCase)) return false;
            if (window != _window || pid != _pid) _observations = 0;
            _window = window;
            _pid = pid;
            // Three consecutive timer scans exclude a launcher or short-lived splash.
            if (++_observations >= 3) Confirmed = true;
            return true;
        }

        public void Missing() { _observations = 0; }

        private bool ObserveOwner(IntPtr window)
        {
            uint pid;
            NativeMethods.GetWindowThreadProcessId(window, out pid);
            return pid != 0 && Observe(window, (int)pid, NativeMethods.ImagePath((int)pid));
        }

        public void Scan(List<IntPtr> candidates)
        {
            if (Confirmed) return;
            // Restored windows may exchange z-order while still loading.
            if (_observations > 0 && candidates.Contains(_window) && ObserveOwner(_window)) return;
            foreach (var h in candidates) if (ObserveOwner(h)) return;
            Missing();
        }
    }

    // Every text the user sees exists in Korean and English. Korean Windows gets Korean, everything else English;
    // -Language or "language" in prefs.json overrides that.
    public static class UiText
    {
        public static bool Korean = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "ko";

        public static void Use(string language)
        {
            if (language == "ko") Korean = true;
            else if (language == "en") Korean = false;
            else Korean = System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "ko";
        }

        public static string Pick(string korean, string english)
        {
            return Korean ? korean : english;
        }

        // One line for the tray menu: what automatic restart is doing or waiting for.
        public static string RestartStatus(string decision, bool automatic, double thresholdGB, int idleMinutes, int cliQuietMinutes)
        {
            var inv = System.Globalization.CultureInfo.InvariantCulture;
            if (decision == "restarting") return UiText.Pick("\ube0c\ub77c\uc6b0\uc800\ub97c \ub2e4\uc2dc \uc2dc\uc791\ud558\ub294 \uc911", "Restarting the browser now");
            string start = UiText.Pick("\uc790\ub3d9 \ub2e4\uc2dc \uc2dc\uc791: ", "Automatic restart: ");
            if (!automatic) return start + UiText.Pick("\uaebc\uc9d0", "off");
            string wait = start + UiText.Pick("\uae30\ub2e4\ub9ac\ub294 \uc911 \u00b7 ", "waiting \u00b7 ");
            string no = start + UiText.Pick("\ud560 \uc218 \uc5c6\uc74c \u00b7 ", "not possible \u00b7 ");
            switch (decision)
            {
                case RestartPolicy.Restart: return start + UiText.Pick("\uace7 \uc2dc\uc791", "about to start");
                case "below-threshold": return thresholdGB > 0
                    ? start + string.Format(inv, UiText.Pick("\uba54\ubaa8\ub9ac\uac00 {0:0.#} GB\uac00 \ub418\uba74", "when memory reaches {0:0.#} GB"), thresholdGB)
                    : start + UiText.Pick("\uc815\ud55c \uc2dc\uac04\uc774 \uc9c0\ub098\uba74", "after the set number of hours");
                case "window-open": return start + UiText.Pick("\ucc3d\uc744 \ud2b8\ub808\uc774\ub85c \uc228\uae30\uba74", "once the window is in the tray");
                case "multi-window": return start + UiText.Pick("\ucc3d\uc774 \ud558\ub098\ub9cc \ub0a8\uc73c\uba74", "once only one window is left");
                case "not-idle": return start + string.Format(inv, UiText.Pick("{0}\ubd84 \ub3d9\uc548 \uc785\ub825\uc774 \uc5c6\uc73c\uba74", "after {0} min without input"), idleMinutes);
                case "cli-running":
                case "cli-recent": return start + string.Format(inv, UiText.Pick("Aside CLI\ub97c \uc4f0\uc9c0 \uc54a\uc740 \uc9c0 {0}\ubd84\uc774 \uc9c0\ub098\uba74", "after {0} min without the Aside CLI"), cliQuietMinutes);
                case "full-screen": return wait + UiText.Pick("\uc804\uccb4 \ud654\uba74 \uc0ac\uc6a9 \uc911", "a full-screen program is running");
                case "media-playing": return wait + UiText.Pick("\uc18c\ub9ac \uc7ac\uc0dd \ub610\ub294 \ub179\uc74c \uc911", "the browser plays or records sound");
                case "audio-check": return start + UiText.Pick("\uc18c\ub9ac \ud655\uc778 \uc911", "checking for sound");
                case "audio-unknown": return wait + UiText.Pick("\uc18c\ub9ac \uc0c1\ud0dc\ub97c \ud655\uc778\ud558\uc9c0 \ubabb\ud568", "Windows does not say whether there is sound");
                case "backoff": return wait + UiText.Pick("\uc9c0\ub09c \ub2e4\uc2dc \uc2dc\uc791 \ub4a4 \uc26c\ub294 \uc911", "pausing after the last restart");
                case "busy": return wait + UiText.Pick("\ube0c\ub77c\uc6b0\uc800\ub97c \uc2dc\uc791\ud558\ub294 \uc911", "the browser is starting");
                case "no-exit-earlier": return no + UiText.Pick("\uc9c0\ub09c\ubc88\uc5d0 \ube0c\ub77c\uc6b0\uc800\uac00 \ub05d\ub098\uc9c0 \uc54a\uc558\uc74c", "the browser did not end last time");
                case "unmeasurable": return no + UiText.Pick("\uba54\ubaa8\ub9ac\ub97c \uc7b4 \uc218 \uc5c6\uc74c", "memory cannot be measured");
                case "no-relaunch-path": return no + UiText.Pick("\ube0c\ub77c\uc6b0\uc800 \uc2e4\ud589 \ud30c\uc77c\uc744 \ucc3e\uc9c0 \ubabb\ud568", "the program file was not found");
                case "no-windows": return wait + UiText.Pick("\ube0c\ub77c\uc6b0\uc800 \ucc3d\uc774 \uc5c6\uc74c", "no browser window");
                case "not-running": return wait + UiText.Pick("\ube0c\ub77c\uc6b0\uc800\uac00 \uaebc\uc838 \uc788\uc74c", "the browser is not running");
                default: return no + decision;
            }
        }

        // Every answer of RestartPolicy.Decide needs its own line in both languages. Returns the ones that lack it.
        internal static string MissingStatus()
        {
            bool korean = Korean;
            var missing = new List<string>();
            try
            {
                foreach (bool pick in new[] { true, false })
                {
                    Korean = pick;
                    foreach (string decision in RestartPolicy.Answers)
                    {
                        string line = RestartStatus(decision, true, 4, 10, 15);
                        if (line.Length > 80 || line.EndsWith(" " + decision, StringComparison.Ordinal)) missing.Add(decision);
                    }
                }
            }
            finally
            {
                Korean = korean;
            }
            return string.Join(",", missing.ToArray());
        }

        // What the last restart came to.
        public static string RestartResult(string result)
        {
            switch (result)
            {
                case "restarted":
                case "restarted-after-prompt": return UiText.Pick("\uc644\ub8cc", "done");
                case "blocked": return UiText.Pick("\ud398\uc774\uc9c0\uac00 \ub2eb\uae30\ub97c \ub9c9\uc74c", "a page kept it open");
                case "no-exit": return UiText.Pick("\ube0c\ub77c\uc6b0\uc800\uac00 \ub05d\ub098\uc9c0 \uc54a\uc74c", "the browser did not end");
                case "relaunch-failed": return UiText.Pick("\ub2e4\uc2dc \uc5f4\uc9c0 \ubabb\ud568", "could not open it again");
                case "session-ending": return UiText.Pick("Windows\ub97c \ub05d\ub0b4\ub294 \uc911\uc774\ub77c \uadf8\ub9cc\ub460", "stopped because Windows was closing");
                default: return result;
            }
        }
    }

    // What the controller asks of, or tells, the rest of the system. The tests in tests/controller replace single
    // entries, so they can run the real controller against their own windows and never start a program.
    internal static class Outside
    {
        internal static Func<int, int> Classify = AsideTrayContext.ClassifyAsideProcess;
        internal static Func<ProcessStartInfo, Process> Start = info => Process.Start(info);
        internal static Func<int> IdleSeconds = NativeMethods.IdleSeconds;
        internal static Func<bool> FullScreen = NativeMethods.UserIsBusyFullScreen;
        internal static Func<HashSet<int>, AudioState> Audio = AudioActivity.Probe;
        internal static Action<NotifyIcon, string, string, ToolTipIcon> Balloon =
            (tray, title, message, icon) => tray.ShowBalloonTip(10000, title, message, icon);
        internal static Action<IntPtr, bool> TaskbarButton = (hwnd, remove) => { };  // a button was removed or put back
        internal static int CloseWaitMs = 60000;      // for the window to close and the browser to end
        internal static int SlowExitWaitMs = 60000;   // for a browser that ends slowly after its window closed
        internal static int PromptWaitMs = 1800000;   // for the answer to a page that asks before it closes
        internal static int RelaunchSettleMs = 90000; // for the window of a browser that was started again
    }

    public sealed class AsideTrayContext : ApplicationContext
    {
        private static string TIP_HOOK_FAILED { get { return UiText.Pick(
            "\ub2eb\uae30 \uc228\uae40 \uaebc\uc9d0 \u00b7 5\ucd08\ub9c8\ub2e4 \uc7ac\uc2dc\ub3c4 \uc911",
            "Hide on close is not working \u00b7 retrying every 5 s"); } }
        private static string HOOK_WARNING { get { return UiText.Pick(
            "\ub2eb\uae30 \ubc84\ud2bc\uc744 \uac10\uc9c0\ud558\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \ucc3d\uc744 \ub2eb\uc9c0 \ub9d0\uace0 \ucd5c\uc18c\ud654\ud558\uc138\uc694. 5\ucd08\ub9c8\ub2e4 \ub2e4\uc2dc \uc2dc\ub3c4\ud569\ub2c8\ub2e4.",
            "The close button cannot be watched right now. Minimize the window instead of closing it. The helper tries again every 5 seconds."); } }
        private bool _hookUnavailable;
        private static string APP_TITLE { get { return UiText.Pick(
            "\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8",
            "Tray helper"); } }
        private static string TIP_HIDDEN { get { return UiText.Pick(
            "\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8 (\ube0c\ub77c\uc6b0\uc800 \uc228\uae40 \u00b7 \ud074\ub9ad\ud574 \uc5f4\uae30)",
            "Tray helper (browser hidden \u00b7 click to open)"); } }
        private static string TIP_VISIBLE { get { return UiText.Pick(
            "\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8 (\ucc3d \uc5f4\ub9bc \u00b7 \ucd5c\uc18c\ud654 \uc2dc \uc228\uae40)",
            "Tray helper (window open \u00b7 hides when minimized)"); } }
        private static string TIP_STOPPED { get { return UiText.Pick(
            "\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8 (\ube0c\ub77c\uc6b0\uc800 \ubbf8\uc2e4\ud589 \u00b7 \ud074\ub9ad\ud574 \uc5f4\uae30)",
            "Tray helper (browser not running \u00b7 click to open)"); } }
        private static string MENU_SHOW { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800 \ucc3d \uc5f4\uae30",
            "Open browser window"); } }
        private static string MENU_HIDE { get { return UiText.Pick(
            "\uD2B8\uB808\uC774\uB85C \uC989\uC2DC \uC228\uAE30\uAE30",
            "Hide to tray now"); } }
        private static string MENU_START { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800 \uc2dc\uc791 (\ud2b8\ub808\uc774\ub85c)",
            "Start browser (to tray)"); } }
        private static string MENU_MODE_DEL { get { return UiText.Pick(
            "\uC228\uAE40 \uBC29\uC2DD: \uC791\uC5C5 \uD45C\uC2DC\uC904\uB9CC \uC228\uAE30\uAE30 (\uAD8C\uC7A5)",
            "Hiding: taskbar button only (recommended)"); } }
        private static string MENU_MODE_HIDE { get { return UiText.Pick(
            "\uC228\uAE40 \uBC29\uC2DD: \uC644\uC804 \uC228\uAE30\uAE30 (Alt+Tab \uD3EC\uD568)",
            "Hiding: completely (also from Alt+Tab)"); } }
        private static string MENU_CLOSE_TO_TRAY { get { return UiText.Pick(
            "\uB2EB\uAE30(\u00D7) \uD074\uB9AD \uC2DC \uD2B8\uB808\uC774\uB85C \uC228\uAE30\uAE30",
            "Close button (\u00d7) hides to tray"); } }
        private static string MENU_STARTUP { get { return UiText.Pick(
            "Windows \uB85C\uADF8\uC778 \uC2DC \uC790\uB3D9 \uC2E4\uD589",
            "Start at Windows sign-in"); } }
        private static string MENU_AUTOSTART { get { return UiText.Pick(
            "\ub3c4\uc6b0\ubbf8 \uc2dc\uc791 \uc2dc \ube0c\ub77c\uc6b0\uc800\ub3c4 \uc790\ub3d9 \uc2dc\uc791",
            "Start the browser with the helper"); } }
        private static string MENU_EXIT { get { return UiText.Pick(
            "\ud2b8\ub808\uc774 \ub3c4\uc6b0\ubbf8 {0} \uc885\ub8cc (\ube0c\ub77c\uc6b0\uc800 \ucc3d \ubcf5\uc6d0)",
            "Exit tray helper {0} (restore windows)"); } }

        private static string MENU_RESTART_NOW { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800 \ub2e4\uc2dc \uc2dc\uc791 (\uba54\ubaa8\ub9ac \uc815\ub9ac)",
            "Restart browser (free memory)"); } }
        private static string MENU_AUTO_RESTART { get { return UiText.Pick(
            "\uba54\ubaa8\ub9ac\uac00 \ub9ce\uc73c\uba74 \uc790\ub9ac \ube44\uc6b4 \uc0ac\uc774 \uc790\ub3d9 \ub2e4\uc2dc \uc2dc\uc791",
            "Restart automatically while away when memory is high"); } }
        private static string MEM_INFO_PREFIX { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uac00 \ubd99\uc7a1\uc740 \uba54\ubaa8\ub9ac: ",
            "Memory held by the browser: "); } }
        private static string MEM_INFO_UNKNOWN { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uac00 \ubd99\uc7a1\uc740 \uba54\ubaa8\ub9ac: \uce21\uc815 \ubd88\uac00",
            "Memory held by the browser: cannot be measured"); } }
        private static string MEM_INFO_NOT_RUNNING { get { return UiText.Pick(
            "\uaebc\uc838 \uc788\uc74c",
            "not running"); } }
        private static string BALLOON_HIGH { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uac00 \ubd99\uc7a1\uc740 \uba54\ubaa8\ub9ac\uac00 \ub9ce\uc2b5\ub2c8\ub2e4. \ud2b8\ub808\uc774 \uba54\ub274\uc5d0\uc11c \ub2e4\uc2dc \uc2dc\uc791\ud558\uba74 \ud480\ub9bd\ub2c8\ub2e4.",
            "The browser is holding a lot of memory. Restarting it from the tray menu frees it."); } }

        private static string BALLOON_PROMPT { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uc758 \ud398\uc774\uc9c0\uac00 \ub2eb\uae30 \uc804\uc5d0 \ud655\uc778\uc744 \ubb3b\uace0 \uc788\uc2b5\ub2c8\ub2e4. 30\ubd84 \uc548\uc5d0 \ube0c\ub77c\uc6b0\uc800\uac00 \ub2eb\ud788\uba74(\ub098\uac00\uae30) \ub2e4\uc2dc \uc5fd\ub2c8\ub2e4. \ucde8\uc18c\ud558\uba74 \ube0c\ub77c\uc6b0\uc800\ub294 \uadf8\ub300\ub85c \ub450\uc9c0\ub9cc, \uadf8 30\ubd84 \ub3d9\uc548\uc740 \ube0c\ub77c\uc6b0\uc800\ub97c \ub2eb\uc73c\uba74 \ub2e4\uc2dc \uc5f4\ub9ac\uace0 \uba54\ub274\uc758 \ub2e4\uc2dc \uc2dc\uc791\uc740 \uc4f8 \uc218 \uc5c6\uc2b5\ub2c8\ub2e4.",
            "A page in the browser asks before it closes. If the browser closes within 30 minutes (Leave), it opens again. If you cancel, the browser stays as it is, but for those 30 minutes closing it opens it again and the menu's restart item cannot be used."); } }
        private static string BALLOON_NO_EXIT { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uac00 \ucc3d\uc744 \ub2eb\uc544\ub3c4 \ub05d\ub098\uc9c0 \uc54a\uc544 \uba54\ubaa8\ub9ac\ub97c \ud480\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \ube0c\ub77c\uc6b0\uc800\ub97c \uc9c1\uc811 \ub05d\ub0b4 \uc8fc\uc138\uc694.",
            "The browser did not end after its window closed, so its memory was not freed. Please end the browser yourself."); } }
        private static string BALLOON_FAILED { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \ub2e4\uc2dc \uc5f4\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \ud2b8\ub808\uc774 \uc544\uc774\ucf58\uc744 \ub204\ub974\uba74 \ub2e4\uc2dc \uc2dc\ub3c4\ud569\ub2c8\ub2e4.",
            "The browser could not be opened again. Click the tray icon to try once more."); } }
        private static string BALLOON_MULTI { get { return UiText.Pick(
            "\ucc3d\uc774 \ub458 \uc774\uc0c1\uc774\uba74 \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4(\ub9c8\uc9c0\ub9c9 \ucc3d\ub9cc \ub418\uc0b4\uc544\ub098\uae30 \ub54c\ubb38). \ucc3d\uc744 \ud558\ub098\ub9cc \ub0a8\uae30\uace0 \ub2e4\uc2dc \uc2dc\ub3c4\ud558\uc138\uc694.",
            "With two or more windows the browser is not restarted, because only the last one would come back. Keep one window and try again."); } }
        private static string BALLOON_CLI { get { return UiText.Pick(
            "Aside CLI\uac00 \uc791\uc5c5 \uc911\uc774\ub77c \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4.",
            "The Aside command line tool is working, so the browser was not restarted."); } }
        private static string BALLOON_NO_PATH { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \ub2e4\uc2dc \ub744\uc6b8 \uc2e4\ud589 \ud30c\uc77c\uc744 \ucc3e\uc9c0 \ubabb\ud574 \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4. \uc544\ubb34\uac83\ub3c4 \ub2eb\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4.",
            "The program file to open the browser again was not found, so it was not restarted. Nothing was closed."); } }
        private static string BALLOON_NO_WINDOWS { get { return UiText.Pick(
            "\uc5f4\ub9b0 \ube0c\ub77c\uc6b0\uc800 \ucc3d\uc774 \uc5c6\uc5b4 \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4.",
            "No browser window is open, so the browser was not restarted."); } }
        private static string BALLOON_BUSY { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \uc2dc\uc791\ud558\uac70\ub098 \ub2e4\uc2dc \uc2dc\uc791\ud558\ub294 \uc911\uc785\ub2c8\ub2e4(\ud398\uc774\uc9c0 \ud655\uc778 \ucc3d\uc758 \ub2f5\uc744 \uae30\ub2e4\ub9ac\ub294 \uc911\uc774\uba74 \ucd5c\ub300 30\ubd84). \ub05d\ub09c \ub4a4\uc5d0 \ub2e4\uc2dc \uc2dc\ub3c4\ud558\uc138\uc694.",
            "The browser is starting or restarting (up to 30 minutes while a page waits for your answer). Try again afterwards."); } }
        private static string BALLOON_HIDDEN_WINDOW { get { return UiText.Pick(
            "\ubcf4\uc774\uc9c0 \uc54a\ub294 \ube0c\ub77c\uc6b0\uc800 \ucc3d\uc774 \uc788\uc5b4 \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4. \uba54\ubaa8\ub9ac\ub97c \ud480\ub824\uba74 \ube0c\ub77c\uc6b0\uc800\ub97c \uc9c1\uc811 \ub05d\ub0b8 \ub4a4 \ub2e4\uc2dc \uc5ec\uc138\uc694.",
            "The browser has a window that is not visible, so it was not restarted. To free the memory, end the browser yourself and open it again."); } }
        private static string BALLOON_NOT_RUNNING { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\uac00 \uc2e4\ud589 \uc911\uc774 \uc544\ub2c8\uc5b4\uc11c \ub2e4\uc2dc \uc2dc\uc791\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4.",
            "The browser is not running, so it was not restarted."); } }

        private static string MENU_HOOK_FAILED { get { return UiText.Pick(
            " (\uac10\uc9c0 \uc2e4\ud328 \u00b7 \ud074\ub9ad\ud558\uba74 \ub054)",
            " (not working \u00b7 click to turn off)"); } }
        private static string BALLOON_WELCOME { get { return UiText.Pick(
            "\uc2dc\uacc4 \uc606\uc5d0 \uc544\uc774\ucf58\uc774 \uc0dd\uacbc\uc2b5\ub2c8\ub2e4(\uc548 \ubcf4\uc774\uba74 ^\ub97c \ub204\ub974\uc138\uc694). \ube0c\ub77c\uc6b0\uc800 \ucc3d\uc758 \u00d7\ub97c \ub204\ub974\uba74 \uc5ec\uae30\ub85c \uc228\uace0, \uc544\uc774\ucf58\uc744 \ub204\ub974\uba74 \ub2e4\uc2dc \uc5f4\ub9bd\ub2c8\ub2e4. \uc544\uc774\ucf58\uc744 \uc624\ub978\ucabd \ub2e8\ucd94\ub85c \ub204\ub974\uba74 \uba54\ub274\uac00 \ub098\uc635\ub2c8\ub2e4.",
            "The icon is next to the clock (press ^ if you do not see it). The \u00d7 of the browser window now hides it here, and a click on the icon opens it again. Right-click the icon for the menu."); } }
        private static string BALLOON_WELCOME_MINIMIZE { get { return UiText.Pick(
            "\uc2dc\uacc4 \uc606\uc5d0 \uc544\uc774\ucf58\uc774 \uc0dd\uacbc\uc2b5\ub2c8\ub2e4(\uc548 \ubcf4\uc774\uba74 ^\ub97c \ub204\ub974\uc138\uc694). \ube0c\ub77c\uc6b0\uc800 \ucc3d\uc744 \ucd5c\uc18c\ud654\ud558\uba74 \uc5ec\uae30\ub85c \uc228\uace0, \uc544\uc774\ucf58\uc744 \ub204\ub974\uba74 \ub2e4\uc2dc \uc5f4\ub9bd\ub2c8\ub2e4. \uc544\uc774\ucf58\uc744 \uc624\ub978\ucabd \ub2e8\ucd94\ub85c \ub204\ub974\uba74 \uba54\ub274\uac00 \ub098\uc635\ub2c8\ub2e4.",
            "The icon is next to the clock (press ^ if you do not see it). A browser window that you minimize now hides here, and a click on the icon opens it again. Right-click the icon for the menu."); } }
        private static string BALLOON_ALREADY { get { return UiText.Pick(
            "\uc774\ubbf8 \uc2e4\ud589 \uc911\uc785\ub2c8\ub2e4. \uc2dc\uacc4 \uc606(\ub610\ub294 ^ \uc548)\uc758 \uc544\uc774\ucf58\uc744 \ub204\ub974\uc138\uc694.",
            "Already running. Click the icon next to the clock (it may be behind ^)."); } }
        private static string BALLOON_OPTIONS_NOT_USED { get { return UiText.Pick(
            "\uc774\ubbf8 \uc2e4\ud589 \uc911\uc774\ub77c \uc774\ubc88\uc5d0 \uc900 \uc635\uc158\uc740 \uc4f0\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4. \uba54\ub274\uc5d0\uc11c \ub3c4\uc6b0\ubbf8\ub97c \uc885\ub8cc\ud55c \ub4a4 \uadf8 \uc635\uc158\uc73c\ub85c \ub2e4\uc2dc \ucf1c\uc138\uc694.",
            "Already running, so the options of this start were not used. Exit the helper in its menu and start it again with them."); } }
        private static string BALLOON_PREFS_UNREADABLE { get { return UiText.Pick(
            "\uc124\uc815 \ud30c\uc77c\uc744 \uc77d\uc9c0 \ubabb\ud574 \uc9c0\uae08\uc740 \uae30\ubcf8\uac12\uc73c\ub85c \ub3d9\uc791\ud569\ub2c8\ub2e4. prefs.json\uc744 \uace0\uce5c \ub4a4 \ub3c4\uc6b0\ubbf8\ub97c \ub2e4\uc2dc \ucf1c\uac70\ub098, \uba54\ub274\uc5d0\uc11c \ub2e4\uc2dc \uace0\ub974\uc138\uc694(\uc608\uc804 \ud30c\uc77c\uc740 prefs.json.bad\ub85c \ub0a8\uaca8 \ub461\ub2c8\ub2e4).",
            "The settings file could not be read, so the defaults apply for now. Correct prefs.json and start the helper again, or choose your settings in the menu (the old file is then kept as prefs.json.bad)."); } }
        private static string BALLOON_SAVE_FAILED { get { return UiText.Pick(
            "\uc124\uc815\uc744 \ud30c\uc77c\uc5d0 \uc800\uc7a5\ud558\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \uc9c0\uae08\uc740 \uc801\uc6a9\ub418\uc9c0\ub9cc \ub3c4\uc6b0\ubbf8\ub97c \ub2e4\uc2dc \ucf1c\uba74 \uc608\uc804 \uc124\uc815\uc73c\ub85c \ub3cc\uc544\uac11\ub2c8\ub2e4.",
            "The setting could not be saved. It works now but is lost when the helper starts again."); } }
        private static string BALLOON_STARTUP_FAILED { get { return UiText.Pick(
            "\ub85c\uadf8\uc778\ud560 \ub54c \uc790\ub3d9\uc73c\ub85c \uc2e4\ud589\ud558\ub294 \uc124\uc815\uc744 \ubc14\uafb8\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4.",
            "Starting at Windows sign-in could not be changed."); } }
        private static string BALLOON_STARTUP_FOREIGN { get { return UiText.Pick(
            "\ub2e4\ub978 \uc2dc\uc791 \ubc14\ub85c \uac00\uae30\uac00 \uc788\uc5b4 \ubcc0\uacbd\ud558\uc9c0 \uc54a\uc558\uc2b5\ub2c8\ub2e4.",
            "Another startup shortcut with the same name exists, so nothing was changed."); } }
        private static string BALLOON_NO_BROWSER { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800 \uc2e4\ud589 \ud30c\uc77c\uc744 \ucc3e\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \ube0c\ub77c\uc6b0\uc800\ub97c \uc9c1\uc811 \ud55c \ubc88 \uc5f4\uba74 \ub3c4\uc6b0\ubbf8\uac00 \uc704\uce58\ub97c \uae30\uc5b5\ud569\ub2c8\ub2e4.",
            "The browser's program file was not found. Open the browser yourself once and the helper remembers where it is."); } }
        private static string BALLOON_START_FAILED { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \uc2dc\uc791\ud558\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4. \ube0c\ub77c\uc6b0\uc800\ub97c \uc9c1\uc811 \uc5f4\uc5b4 \uc8fc\uc138\uc694.",
            "The browser could not be started. Please open it yourself."); } }
        private static string BALLOON_NO_WINDOW_CAME { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \uc2dc\uc791\ud588\uc9c0\ub9cc \ucc3d\uc774 \ub098\ud0c0\ub098\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4. \ube0c\ub77c\uc6b0\uc800\ub97c \uc9c1\uc811 \uc5f4\uc5b4 \uc8fc\uc138\uc694.",
            "The browser was started, but no window has appeared. Please open it yourself."); } }
        private static string BALLOON_RESTARTED { get { return UiText.Pick(
            "\ube0c\ub77c\uc6b0\uc800\ub97c \ub2e4\uc2dc \uc2dc\uc791\ud588\uc2b5\ub2c8\ub2e4{0}. \ucc3d\uc740 \ud2b8\ub808\uc774\uc5d0 \uc788\uc2b5\ub2c8\ub2e4.",
            "The browser was restarted{0}. Its window is in the tray."); } }
        private static string HELD_BEFORE { get { return UiText.Pick(
            " (\ub2e4\uc2dc \uc2dc\uc791\ud558\uae30 \uc804\uc5d0 \ubd99\uc7a1\uace0 \uc788\ub358 \uba54\ubaa8\ub9ac {0} GB)",
            " (it was holding {0} GB)"); } }
        private static string BALLOON_AUTO_ON { get { return UiText.Pick(
            "\ucc3d\uc774 \ud2b8\ub808\uc774\uc5d0 \uc788\uace0 {0}\ubd84 \ub3d9\uc548 \uc785\ub825\uc774 \uc5c6\uc744 \ub54c\ub9cc \ub2e4\uc2dc \uc2dc\uc791\ud569\ub2c8\ub2e4. \uc800\uc7a5\ud558\uc9c0 \uc54a\uc740 \uc785\ub825, \uc2dc\ud06c\ub9bf \ucc3d, \ube0c\ub77c\uc6b0\uc800 \uc548\uc5d0\uc11c \ub3cc\ub358 AI \uc791\uc5c5\uc740 \uc0ac\ub77c\uc9c8 \uc218 \uc788\uc2b5\ub2c8\ub2e4.",
            "The browser restarts only while its window is in the tray and there was no input for {0} minutes. Unsaved input, incognito windows and AI tasks running inside the browser can be lost."); } }
        private static string STATUS_LAST { get { return UiText.Pick(
            "\ub9c8\uc9c0\ub9c9 \ub2e4\uc2dc \uc2dc\uc791: {0}",
            "Last restart: {0}"); } }

        private const int POLICY_INTERVAL_MS = 60000;
        private const int REHIDE_GRACE_MS = 90000;
        private const int REHIDE_AFTER_WINDOW_MS = 30000;
        private const int LAUNCH_SETTLE_MS = 30000;
        private const int RECHECK_PROCESSES_SECONDS = 60;
        private const string HIDDEN_PROP = "CloseToTrayHelper_Hidden";
        private const int SESSION_END_CONFIRM_MS = 5000;
        internal const int KIND_OTHER = 0;
        internal const int KIND_BROWSER = 1;
        internal const int KIND_CLI = 2;
        private const int KIND_UNKNOWN = -1;   // the process could not be read; not cached
        private const int SIGNAL_SHOW_WINDOW = 1;
        private const int SIGNAL_BALLOON_PROMPT = 2;
        private const int SIGNAL_BALLOON_NO_EXIT = 4;
        private const int SIGNAL_BALLOON_FAILED = 8;
        private const int SIGNAL_AUDIO_DONE = 16;
        private const int SIGNAL_BALLOON_RESTARTED = 32;
        private const int SIGNAL_BALLOON_START_FAILED = 64;
        private static readonly TimeSpan BACKOFF_FAILED = TimeSpan.FromHours(6);
        private static readonly TimeSpan COOLDOWN_AFTER_RESTART = TimeSpan.FromHours(1);

        private string _asideExe;
        private string _storedAsideExe;   // only a path the user gave or that was learned, not a default location
        private readonly string _version;
        private readonly string _asideUpScript;
        private readonly string _prefsPath;
        private readonly string _startupDir;
        private readonly string _launcherVbs;

        private HideMode _mode;
        private bool _autoStartAside;
        private bool _closeToTray;
        private bool _autoRestart;
        private double _restartAtGB;
        private double _restartAfterHours;
        private int _restartIdleMinutes;
        private int _cliQuietMinutes;
        private string _language;
        private bool _welcomeShown;
        private bool _prefsUnreadable;

        private long _recheckProcessesAt = 0;
        private readonly Dictionary<int, int> _pidCache = new Dictionary<int, int>();
        private readonly Dictionary<int, BrowserProcess> _browsers = new Dictionary<int, BrowserProcess>();
        private readonly Dictionary<IntPtr, HiddenEntry> _hidden = new Dictionary<IntPtr, HiddenEntry>();
        private readonly TaskbarBridge _taskbar = new TaskbarBridge();
        private readonly uint _internalHideMsg;

        private NotifyIcon _tray;
        private Icon _ownedIcon;
        private ContextMenuStrip _menu;
        private ToolStripMenuItem _miShow;
        private ToolStripMenuItem _miHide;
        private ToolStripMenuItem _miStart;
        private ToolStripMenuItem _miModeDel;
        private ToolStripMenuItem _miModeHide;
        private ToolStripMenuItem _miCloseToTray;
        private ToolStripMenuItem _miStartup;
        private ToolStripMenuItem _miAutoStart;
        private ToolStripMenuItem _miMemInfo;
        private ToolStripMenuItem _miRestartInfo;
        private ToolStripMenuItem _miLastRestart;
        private ToolStripMenuItem _miRestartNow;
        private ToolStripMenuItem _miAutoRestart;
        private ToolStripMenuItem _miExit;
        private Font _showBoldFont;
        private System.Windows.Forms.Timer _timer;
        private BroadcastListenerWindow _listener;
        private CloseButtonInterceptor _closeInterceptor;

        private DateTime _suppressHideUntil = DateTime.MinValue;
        private DateTime _lastLeftClick = DateTime.MinValue;
        private volatile bool _launchingAside = false;
        private long _launchedTicks = 0;          // a start whose window has not been seen yet
        private bool _showAfterLaunch = false;
        private bool _cleanedUp = false;

        private volatile bool _restarting = false;
        private DateTime _lastPolicyCheck = DateTime.MinValue;
        private DateTime _lastBalloonUtc = DateTime.MinValue;
        private long _backoffUntilTicks = 0;
        private long _rehideUntilTicks = 0;
        private volatile string _rehideExe;
        private long _relaunchedTicks = 0;
        private volatile WindowRecovery _recovery;
        private double _lastSharedGB = -1;
        private string _lastDecision = "";
        private volatile string _lastRestartResult = "";
        private long _lastRestartTicks = 0;
        private double _heldBeforeRestartGB = -1;
        private readonly Dictionary<IntPtr, int> _rehideCounts = new Dictionary<IntPtr, int>();
        private bool _cliAlive = false;
        private DateTime _lastCliSeenUtc = DateTime.MinValue;
        private volatile bool _exitPending = false;
        private volatile bool _restartCritical = false;
        private volatile bool _sessionEnded = false;   // WM_ENDSESSION: Windows is really signing out or shutting down
        private long _sessionEndingTicks = 0;          // WM_QUERYENDSESSION: asked, and may still be cancelled
        private volatile bool _showAfterRestart = false;
        private volatile int _noExitMainPid = 0;
        private long _noExitMainStartTicks = 0;
        private int _audioProbeRunning = 0;
        private AudioSample _audioResult;
        private int _uiSignals = 0;

        public AsideTrayContext(TraySettings settings)
        {
            UiText.Use(settings.Language);
            _version = settings.Version ?? "";
            _language = settings.Language ?? "auto";
            _asideExe = settings.AsideExe ?? "";
            _storedAsideExe = settings.StoredAsideExe ?? "";
            _asideUpScript = settings.AsideUpScript ?? "";
            _prefsPath = settings.PrefsPath ?? "";
            _startupDir = settings.StartupDir ?? "";
            _launcherVbs = settings.LauncherVbs ?? "";
            _mode = settings.Mode;
            _autoStartAside = settings.AutoStartAside;
            _closeToTray = settings.CloseToTray;
            _autoRestart = settings.AutoRestart;
            _restartAtGB = Math.Max(0, settings.RestartAtGB);
            _restartAfterHours = Math.Max(0, settings.RestartAfterHours);
            _restartIdleMinutes = Math.Max(1, settings.RestartIdleMinutes);
            _cliQuietMinutes = Math.Max(1, settings.RestartCliQuietMinutes);
            _welcomeShown = settings.WelcomeShown;
            _prefsUnreadable = settings.PrefsUnreadable;
            // The helper cannot see CLI runs from before it started: its start counts as CLI activity, so the first
            // automatic restart needs a full quiet time (15 minutes unless changed) that this instance has watched.
            _lastCliSeenUtc = DateTime.UtcNow;

            BuildTrayUi();

            uint ipcMsg = NativeMethods.RegisterWindowMessage(AsideIpc.IpcMessageName);
            uint tbCreated = NativeMethods.RegisterWindowMessage("TaskbarCreated");
            _internalHideMsg = NativeMethods.RegisterWindowMessage(AsideIpc.InternalHideMessageName);
            _listener = new BroadcastListenerWindow(
                ipcMsg,
                tbCreated,
                _internalHideMsg,
                HandleIpcCommand,
                HandleTaskbarCreated,
                HideWindowFromCloseClick);

            _closeInterceptor = new CloseButtonInterceptor(hwnd =>
            {
                if (_listener != null && _listener.Handle != IntPtr.Zero && _internalHideMsg != 0)
                {
                    NativeMethods.PostMessage(_listener.Handle, _internalHideMsg, hwnd, IntPtr.Zero);
                }
            }, CurrentAsideWindows);
            _closeInterceptor.Enabled = _closeToTray;

            SystemEvents.SessionEnding += OnSessionEnding;
            SystemEvents.SessionEnded += OnSessionEnded;
            AppDomain.CurrentDomain.ProcessExit += OnProcessExit;
            Application.ApplicationExit += OnApplicationExit;

            _timer = new System.Windows.Forms.Timer();
            _timer.Interval = 350;
            _timer.Tick += (s, e) => Reconcile();
            _timer.Start();

            // Run one immediate scan so an already-minimized Aside window hides at once.
            Reconcile();

            if (settings.StartAsideNow || _autoStartAside) StartBrowserIntoTray();

            if (_prefsUnreadable)
            {
                // Not a first start: the file with the user's choices is there, but nobody can read it.
                _welcomeShown = true;
                ShowBalloon(BALLOON_PREFS_UNREADABLE);
            }
            else if (!_welcomeShown)
            {
                // Windows 11 puts a new icon behind the ^ button, so say once where it is.
                _welcomeShown = true;
                ShowBalloon(_closeToTray ? BALLOON_WELCOME : BALLOON_WELCOME_MINIMIZE, ToolTipIcon.Info);
                SavePrefs(false);
            }
        }

        private void StartBrowserIntoTray()
        {
            if (!IsAsideBrowserRunning()) LaunchAsideAsync(false);
        }

        private void BuildTrayUi()
        {
            _menu = new ContextMenuStrip();
            _menu.Opening += (s, e) => RefreshMenuState();

            _miShow = new ToolStripMenuItem(MENU_SHOW);
            _showBoldFont = new Font(_miShow.Font, FontStyle.Bold);
            _miShow.Font = _showBoldFont;
            _miShow.Click += (s, e) => ShowAllAsideWindows();

            _miHide = new ToolStripMenuItem(MENU_HIDE);
            _miHide.Click += (s, e) => HideAllAsideWindows();

            _miStart = new ToolStripMenuItem(MENU_START);
            _miStart.Click += (s, e) => LaunchAsideAsync(false);

            _miMemInfo = new ToolStripMenuItem(MEM_INFO_UNKNOWN);
            _miMemInfo.Enabled = false;

            _miRestartInfo = new ToolStripMenuItem("");
            _miRestartInfo.Enabled = false;

            _miLastRestart = new ToolStripMenuItem("");
            _miLastRestart.Enabled = false;
            _miLastRestart.Visible = false;

            _miRestartNow = new ToolStripMenuItem(MENU_RESTART_NOW);
            _miRestartNow.Click += (s, e) => RequestRestart(true);

            _miAutoRestart = new ToolStripMenuItem(MENU_AUTO_RESTART);
            _miAutoRestart.Click += (s, e) => ToggleAutoRestart();

            _miModeDel = new ToolStripMenuItem(MENU_MODE_DEL);
            _miModeDel.Click += (s, e) => SwitchMode(HideMode.DeleteTab);

            _miModeHide = new ToolStripMenuItem(MENU_MODE_HIDE);
            _miModeHide.Click += (s, e) => SwitchMode(HideMode.HideWindow);

            _miCloseToTray = new ToolStripMenuItem(MENU_CLOSE_TO_TRAY);
            _miCloseToTray.Click += (s, e) => ToggleCloseToTray();

            _miStartup = new ToolStripMenuItem(MENU_STARTUP);
            _miStartup.Click += (s, e) => ToggleStartupShortcut();

            _miAutoStart = new ToolStripMenuItem(MENU_AUTOSTART);
            _miAutoStart.Click += (s, e) => ToggleAutoStartAside();

            _miExit = new ToolStripMenuItem(string.Format(MENU_EXIT, _version));
            _miExit.Click += (s, e) => RequestExit();

            _menu.Items.Add(_miShow);
            _menu.Items.Add(_miHide);
            _menu.Items.Add(_miStart);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miMemInfo);
            _menu.Items.Add(_miRestartInfo);
            _menu.Items.Add(_miLastRestart);
            _menu.Items.Add(_miRestartNow);
            _menu.Items.Add(_miAutoRestart);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miModeDel);
            _menu.Items.Add(_miModeHide);
            _menu.Items.Add(_miCloseToTray);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miStartup);
            _menu.Items.Add(_miAutoStart);
            _menu.Items.Add(new ToolStripSeparator());
            _menu.Items.Add(_miExit);

            _tray = new NotifyIcon();
            _tray.Text = APP_TITLE;
            _tray.ContextMenuStrip = _menu;
            _tray.Icon = LoadTrayIcon();
            _tray.MouseClick += OnTrayMouseClick;
            _tray.Visible = true;
        }

        private static bool IsUncPath(string path)
        {
            return !string.IsNullOrEmpty(path) && path.Length >= 2 &&
                (path[0] == '\\' || path[0] == '/') &&
                (path[1] == '\\' || path[1] == '/');
        }

        public static Icon TryExtractIcon(string exePath)
        {
            try
            {
                if (string.IsNullOrEmpty(exePath)) return null;
                if (IsUncPath(exePath)) return null;
                if (!File.Exists(exePath)) return null;
                Icon ico = Icon.ExtractAssociatedIcon(exePath);
                if (ico != null && ico.Width > 0) return ico;
                if (ico != null) ico.Dispose();
            }
            catch
            {
                // Fall back to the default Windows application icon.
            }
            return null;
        }

        private Icon LoadTrayIcon()
        {
            _ownedIcon = TryExtractIcon(_asideExe);
            return _ownedIcon ?? SystemIcons.Application;
        }

        private void OnTrayMouseClick(object sender, MouseEventArgs e)
        {
            if (e.Button != MouseButtons.Left) return;
            var now = NativeMethods.AwakeTime();
            if ((now - _lastLeftClick).TotalMilliseconds < 400) return;
            _lastLeftClick = now;
            ToggleAsideWindows();
        }

        private void HideWindowFromCloseClick(IntPtr hwnd)
        {
            if (_cleanedUp || hwnd == IntPtr.Zero || !NativeMethods.IsWindow(hwnd)) return;
            if (!_closeToTray || !IsCandidateAsideWindow(hwnd, GetAsideBrowserPids())) return;
            _suppressHideUntil = DateTime.MinValue;
            ApplyHide(hwnd, _mode);
            UpdateTooltip(true);
        }

        private void HandleIpcCommand(TrayIpcCommand cmd)
        {
            switch (cmd)
            {
                case TrayIpcCommand.Stop:
                    RequestExit();
                    break;
                case TrayIpcCommand.Show:
                    ShowAllAsideWindows();
                    break;
                case TrayIpcCommand.Hide:
                    HideAllAsideWindows();
                    break;
                case TrayIpcCommand.Toggle:
                    ToggleAsideWindows();
                    break;
                case TrayIpcCommand.RestartBrowser:
                    RequestRestart(true);
                    break;
                case TrayIpcCommand.AlreadyRunning:
                    ShowBalloon(BALLOON_ALREADY, ToolTipIcon.Info);
                    break;
                case TrayIpcCommand.OptionsNotUsed:
                    ShowBalloon(BALLOON_OPTIONS_NOT_USED);
                    break;
                case TrayIpcCommand.StartBrowser:
                    StartBrowserIntoTray();
                    break;
            }
        }

        private void HandleTaskbarCreated()
        {
            bool changed;
            _taskbar.EnsureReady(out changed);
            foreach (var kv in _hidden)
            {
                if (kv.Value.AppliedMode == HideMode.DeleteTab && NativeMethods.IsWindow(kv.Key))
                {
                    _taskbar.DeleteTab(kv.Key);
                    kv.Value.LastEnforced = NativeMethods.AwakeTime();
                }
            }
        }

        private HashSet<int> GetAsideBrowserPids()
        {
            var live = new HashSet<int>();
            int[] ids = NativeMethods.ProcessIds();
            if (ids == null) return live;

            // Only ids that were not there before are opened. An id can be reused between two passes without ever
            // missing from the list, so everything is read again once a minute.
            long tick = Stopwatch.GetTimestamp();
            if (tick >= _recheckProcessesAt)
            {
                _pidCache.Clear();
                // An update may rename the program file of a browser that runs. It is still the same process.
                foreach (var known in _browsers)
                {
                    if (NativeMethods.ProcessStartUtc(known.Key) == known.Value.Started) _pidCache[known.Key] = KIND_BROWSER;
                }
                _recheckProcessesAt = tick + (long)RECHECK_PROCESSES_SECONDS * Stopwatch.Frequency;
            }

            var seen = new HashSet<int>(ids);
            bool cli = false;
            foreach (int pid in ids)
            {
                int kind;
                if (!_pidCache.TryGetValue(pid, out kind))
                {
                    kind = Outside.Classify(pid);
                    if (kind != KIND_UNKNOWN) _pidCache[pid] = kind;
                    if (kind == KIND_BROWSER)
                    {
                        var seenNow = new BrowserProcess { Started = NativeMethods.ProcessStartUtc(pid), Path = NativeMethods.ImagePath(pid) };
                        if (seenNow.Started != DateTime.MinValue && !string.IsNullOrEmpty(seenNow.Path)) _browsers[pid] = seenNow;
                    }
                }
                if (kind == KIND_BROWSER) live.Add(pid);
                else if (kind == KIND_CLI) cli = true;
            }
            // The Aside CLI drives the browser; remember when it was last seen (checked every tick, not only
            // at the once-a-minute restart check, so the gaps between CLI calls count as activity).
            _cliAlive = cli;
            if (cli) _lastCliSeenUtc = DateTime.UtcNow;

            // Forget processes that are gone on every pass, so a reused process id is classified again.
            if (_pidCache.Count > 0)
            {
                var stale = new List<int>();
                foreach (var k in _pidCache.Keys)
                {
                    if (!seen.Contains(k)) stale.Add(k);
                }
                foreach (var k in stale)
                {
                    _pidCache.Remove(k);
                    _browsers.Remove(k);
                }
            }
            return live;
        }

        private static bool CheckIsAsideBrowserProcess(Process p)
        {
            return ClassifyAsideProcess(p.Id) == KIND_BROWSER;
        }

        // The program file as it was named when the browser was first seen: its place stays right after an update.
        private string BrowserPath(int pid)
        {
            BrowserProcess known;
            return _browsers.TryGetValue(pid, out known) ? known.Path : NativeMethods.ImagePath(pid);
        }

        // Classifies a process by its image path, read with PROCESS_QUERY_LIMITED_INFORMATION only. Of the programs
        // named Aside.exe: the browser (under \Application\ or product name "Aside"), the Aside CLI, or something else.
        internal static int ClassifyAsideProcess(int pid)
        {
            try
            {
                bool denied;
                string path = NativeMethods.ImagePath(pid, out denied);
                // Services and other accounts' processes stay unreadable; asking every pass would be waste.
                if (denied) return KIND_OTHER;
                if (string.IsNullOrEmpty(path)) return KIND_UNKNOWN;
                if (!path.EndsWith(@"\Aside.exe", StringComparison.OrdinalIgnoreCase)) return KIND_OTHER;
                if (path.EndsWith(@"\Application\Aside.exe", StringComparison.OrdinalIgnoreCase)) return KIND_BROWSER;
                var info = FileVersionInfo.GetVersionInfo(path);
                if (string.Equals(info.ProductName, "Aside", StringComparison.OrdinalIgnoreCase)) return KIND_BROWSER;
                if (string.Equals(info.ProductName, "Aside CLI", StringComparison.OrdinalIgnoreCase)) return KIND_CLI;
                return KIND_OTHER;
            }
            catch
            {
                return KIND_UNKNOWN;
            }
        }

        private bool IsAsideBrowserRunning()
        {
            return GetAsideBrowserPids().Count > 0;
        }

        private static bool IsCandidateAsideWindow(IntPtr hwnd, HashSet<int> asidePids)
        {
            if (!NativeMethods.IsWindow(hwnd)) return false;
            uint pid;
            NativeMethods.GetWindowThreadProcessId(hwnd, out pid);
            if (!asidePids.Contains((int)pid)) return false;
            if (NativeMethods.GetParent(hwnd) != IntPtr.Zero) return false;
            if (NativeMethods.GetWindow(hwnd, NativeMethods.GW_OWNER) != IntPtr.Zero) return false;

            var cls = new StringBuilder(128);
            NativeMethods.GetClassName(hwnd, cls, cls.Capacity);
            string cn = cls.ToString();
            if (cn != "Chrome_WidgetWin_1" && cn != "WinUIDesktopWin32WindowClass") return false;

            int style = NativeMethods.GetWindowLong(hwnd, NativeMethods.GWL_STYLE);
            if ((style & NativeMethods.WS_MINIMIZEBOX) == 0) return false;

            return true;
        }

        private List<IntPtr> EnumAsideMainWindows(HashSet<int> asidePids)
        {
            var found = new List<IntPtr>();
            if (asidePids.Count == 0) return found;
            NativeMethods.EnumWindows((h, l) =>
            {
                if (IsCandidateAsideWindow(h, asidePids))
                {
                    // A mark on an invisible window says that a helper hid it (this one, or one that was killed).
                    if (NativeMethods.IsWindowVisible(h) || _hidden.ContainsKey(h)
                        || NativeMethods.GetProp(h, HIDDEN_PROP) != IntPtr.Zero)
                    {
                        found.Add(h);
                    }
                }
                return true;
            }, IntPtr.Zero);
            return found;
        }

        // For the mouse hook: every browser window at this moment, hidden ones included.
        private ICollection<IntPtr> CurrentAsideWindows()
        {
            var now = new HashSet<IntPtr>(EnumAsideMainWindows(GetAsideBrowserPids()));
            foreach (var h in _hidden.Keys)
            {
                if (NativeMethods.IsWindow(h)) now.Add(h);
            }
            return now;
        }

        // Without a program file the helper cannot start the browser. Remember where a running one is.
        private void LearnBrowserPath(HashSet<int> pids)
        {
            if (_asideExe.Length > 0 && File.Exists(_asideExe)) return;
            foreach (int pid in pids)
            {
                string path = BrowserPath(pid);
                if (string.IsNullOrEmpty(path) || IsUncPath(path) || !File.Exists(path)) continue;
                _asideExe = path;
                _storedAsideExe = path;
                var old = _ownedIcon;
                _tray.Icon = LoadTrayIcon();
                if (old != null) old.Dispose();
                SavePrefs(false);
                return;
            }
        }

        private static string GetWindowTitleSafe(IntPtr hwnd)
        {
            var sb = new StringBuilder(256);
            NativeMethods.GetWindowText(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        // Hiding and restoring only post requests. ShowWindow would wait for the browser's window thread, and a browser
        // that hangs would then take the tray menu and the mouse hook with it. A window that is hidden completely gets
        // a mark. Reconcile takes the mark off once the window is visible again: until a busy browser has shown it, it
        // must still be found, or the next click would start a second browser.
        private void ApplyHide(IntPtr hwnd, HideMode targetMode)
        {
            if (targetMode == HideMode.HideWindow)
            {
                NativeMethods.SetProp(hwnd, HIDDEN_PROP, new IntPtr(1));
                NativeMethods.ShowWindowAsync(hwnd, NativeMethods.SW_HIDE);
            }
            else
            {
                if (!NativeMethods.IsWindowVisible(hwnd))
                {
                    NativeMethods.ShowWindowAsync(hwnd, NativeMethods.SW_SHOWMINNOACTIVE);
                }
                else if (!NativeMethods.IsIconic(hwnd))
                {
                    NativeMethods.ShowWindowAsync(hwnd, NativeMethods.SW_MINIMIZE);
                }
                _taskbar.DeleteTab(hwnd);
            }

            var now = NativeMethods.AwakeTime();
            _hidden[hwnd] = new HiddenEntry
            {
                AppliedMode = targetMode,
                LastTitle = GetWindowTitleSafe(hwnd),
                LastEnforced = now,
                Requested = now
            };
        }

        private void ApplyRestore(IntPtr hwnd, HiddenEntry entry, bool activate)
        {
            if (!NativeMethods.IsWindow(hwnd)) return;
            bool invisible = !NativeMethods.IsWindowVisible(hwnd)
                || (entry != null && entry.AppliedMode == HideMode.HideWindow);
            if (invisible)
            {
                // SW_RESTORE would shrink a maximized window that was hidden while open.
                NativeMethods.ShowWindowAsync(hwnd,
                    !activate ? NativeMethods.SW_SHOWMINNOACTIVE
                    : NativeMethods.IsIconic(hwnd) ? NativeMethods.SW_RESTORE
                    : NativeMethods.SW_SHOW);
            }
            else
            {
                _taskbar.AddTab(hwnd);
                // The request to minimize may still be waiting in the browser's queue: undo it after it happened.
                bool pending = entry != null && !entry.Settled;
                if (activate && (pending || NativeMethods.IsIconic(hwnd)))
                {
                    NativeMethods.ShowWindowAsync(hwnd, NativeMethods.SW_RESTORE);
                }
            }
            if (activate) NativeMethods.SetForegroundWindow(hwnd);
        }

        public void ShowAllAsideWindows()
        {
            Interlocked.Exchange(ref _rehideUntilTicks, 0);
            // During a restart a Show also means: leave the reopened window on screen.
            if (_restarting || RelaunchSettling()) _showAfterRestart = true;
            _suppressHideUntil = NativeMethods.AwakeTime().AddMilliseconds(1500);
            var pids = GetAsideBrowserPids();
            var wins = EnumAsideMainWindows(pids);
            if (wins.Count == 0 && _hidden.Count == 0)
            {
                LaunchAsideAsync(true);
                return;
            }

            var toRestore = new List<IntPtr>();
            foreach (var h in _hidden.Keys) toRestore.Add(h);
            foreach (var h in wins)
            {
                if (!toRestore.Contains(h)) toRestore.Add(h);
            }

            foreach (var h in toRestore)
            {
                HiddenEntry entry;
                _hidden.TryGetValue(h, out entry);
                ApplyRestore(h, entry, true);
                _hidden.Remove(h);
            }
            if (_closeInterceptor != null)
            {
                _closeInterceptor.UpdateTrackedWindows(toRestore);
            }
            UpdateTooltip(pids.Count > 0);
        }

        public void HideAllAsideWindows()
        {
            _suppressHideUntil = DateTime.MinValue;
            var pids = GetAsideBrowserPids();
            var wins = EnumAsideMainWindows(pids);
            foreach (var h in wins)
            {
                ApplyHide(h, _mode);
            }
            UpdateTooltip(pids.Count > 0);
        }

        public void ToggleAsideWindows()
        {
            var pids = GetAsideBrowserPids();
            if (pids.Count == 0)
            {
                LaunchAsideAsync(true);
                return;
            }
            if (_hidden.Count > 0)
            {
                ShowAllAsideWindows();
                return;
            }
            var wins = EnumAsideMainWindows(pids);
            bool anyVisibleOpen = false;
            foreach (var h in wins)
            {
                if (NativeMethods.IsWindowVisible(h) && !NativeMethods.IsIconic(h))
                {
                    anyVisibleOpen = true;
                    break;
                }
            }
            if (anyVisibleOpen)
            {
                HideAllAsideWindows();
            }
            else
            {
                ShowAllAsideWindows();
            }
        }

        private void SwitchMode(HideMode newMode)
        {
            if (_mode == newMode) return;
            _mode = newMode;
            SavePrefs();

            var keys = new List<IntPtr>(_hidden.Keys);
            foreach (var h in keys)
            {
                if (!NativeMethods.IsWindow(h))
                {
                    _hidden.Remove(h);
                    continue;
                }
                ApplyHide(h, _mode);
            }
        }

        private void ToggleCloseToTray()
        {
            _closeToTray = !_closeToTray;
            if (_closeInterceptor != null)
            {
                _closeInterceptor.Enabled = _closeToTray;
                CheckCloseHook();
            }
            SavePrefs();
        }

        private void CheckCloseHook()
        {
            if (_closeInterceptor == null) return;
            _closeInterceptor.EnsureHook();
            bool failed = _closeToTray && !_closeInterceptor.IsHookActive;
            if (failed && !_hookUnavailable) ShowBalloon(HOOK_WARNING);
            _hookUnavailable = failed;
            _miCloseToTray.Checked = _closeToTray && _closeInterceptor.IsHookActive;
            _miCloseToTray.Text = failed ? MENU_CLOSE_TO_TRAY + MENU_HOOK_FAILED : MENU_CLOSE_TO_TRAY;
        }

        private void Reconcile()
        {
            if (_cleanedUp) return;
            if (_closeInterceptor != null) _closeInterceptor.CheckHookAlive();
            CheckCloseHook();

            // Requests from the other threads first, so a prompt window is shown before a pending exit. Balloons are
            // dropped when the helper is about to exit: the icon goes with it, and they would promise a reopen that an
            // exiting helper cannot do.
            int signals = Interlocked.Exchange(ref _uiSignals, 0);
            if (signals != 0)
            {
                if (_exitPending && !_restartCritical) signals &= SIGNAL_SHOW_WINDOW;
                HandleRestartSignals(signals);
            }
            // An exit asked for while the browser was closed for a restart happens once it is open again.
            if (_exitPending && !_restartCritical)
            {
                _exitPending = false;
                RequestExit();
                return;
            }

            var dead = new List<IntPtr>();
            foreach (var h in _hidden.Keys)
            {
                if (!NativeMethods.IsWindow(h)) dead.Add(h);
            }
            foreach (var h in dead) _hidden.Remove(h);

            bool shellChanged;
            _taskbar.EnsureReady(out shellChanged);

            var pids = GetAsideBrowserPids();
            var wins = EnumAsideMainWindows(pids);
            var now = NativeMethods.AwakeTime();

            // Include windows minimized or hidden by this helper after a launch.
            // An unrelated application or a different installation cannot confirm it.
            var recovery = _recovery;
            if (recovery != null) recovery.Scan(wins);

            if (pids.Count > 0) LearnBrowserPath(pids);
            WatchLaunch(wins.Count > 0, pids.Count > 0);

            // After a memory restart of a browser that was in the tray, put its new windows back for a short
            // while: the browser restores them at normal size. Opening the browser from the tray (Show) ends this
            // early; input in other programs does not.
            bool rehiding = now.Ticks < Interlocked.Read(ref _rehideUntilTicks);

            var allTracked = new HashSet<IntPtr>(wins);
            foreach (var h in _hidden.Keys) allTracked.Add(h);
            if (_closeInterceptor != null)
            {
                _closeInterceptor.UpdateTrackedWindows(allTracked);
            }

            foreach (var h in wins)
            {
                HiddenEntry entry;
                _hidden.TryGetValue(h, out entry);
                bool full = entry != null && entry.AppliedMode == HideMode.HideWindow;
                bool visible = NativeMethods.IsWindowVisible(h);
                bool iconic = NativeMethods.IsIconic(h);
                if (visible && !full) NativeMethods.RemoveProp(h, HIDDEN_PROP);
                if (entry != null)
                {
                    var state = HiddenEntry.StateOf(full ? !visible : visible && iconic, entry.Settled,
                        (now - entry.Requested).TotalMilliseconds, NativeMethods.IsHungAppWindow(h));
                    if (state == HiddenState.Waiting) continue;
                    if (state == HiddenState.Away)
                    {
                        if (!full)
                        {
                            string curTitle = GetWindowTitleSafe(h);
                            if (!entry.Settled || shellChanged || curTitle != entry.LastTitle
                                || (now - entry.LastEnforced).TotalMilliseconds >= 1500)
                            {
                                _taskbar.DeleteTab(h);
                                entry.LastTitle = curTitle;
                                entry.LastEnforced = now;
                            }
                        }
                        entry.Settled = true;
                    }
                    else if (full && visible && iconic && now >= _suppressHideUntil)
                    {
                        ApplyHide(h, _mode);   // shown again, but only minimized
                    }
                    else
                    {
                        // The user, or the browser itself, brought the window back.
                        if (!full && visible) _taskbar.AddTab(h);
                        _hidden.Remove(h);
                    }
                }
                else if (!visible)
                {
                    // Marked: hidden by a helper that was killed, or asked to show itself while the browser is busy.
                    // Take it over, so a click brings it back.
                    _hidden[h] = new HiddenEntry
                    {
                        AppliedMode = HideMode.HideWindow,
                        LastTitle = GetWindowTitleSafe(h),
                        LastEnforced = now,
                        Requested = now,
                        Settled = true
                    };
                }
                else
                {
                    if (now >= _suppressHideUntil && iconic)
                    {
                        ApplyHide(h, _mode);
                    }
                    else if (rehiding && !iconic)
                    {
                        // Minimize the reopened window; the next tick hides it like any minimized window. At most
                        // twice per window, so a window the user brings back (taskbar pin, Alt+Tab) stays open. If
                        // the browser took the foreground as it opened, minimize it the way the close button does
                        // (SW_MINIMIZE gives the foreground to the window behind it); otherwise leave the foreground
                        // alone (SW_SHOWMINNOACTIVE).
                        int done;
                        _rehideCounts.TryGetValue(h, out done);
                        if (done < 2)
                        {
                            uint winPid, fgPid;
                            NativeMethods.GetWindowThreadProcessId(h, out winPid);
                            if (!string.Equals(_rehideExe, NativeMethods.ImagePath((int)winPid),
                                               StringComparison.OrdinalIgnoreCase)) continue;
                            _rehideCounts[h] = done + 1;
                            NativeMethods.GetWindowThreadProcessId(NativeMethods.GetForegroundWindow(), out fgPid);
                            int cmd = fgPid != 0 && fgPid == winPid ? NativeMethods.SW_MINIMIZE : NativeMethods.SW_SHOWMINNOACTIVE;
                            NativeMethods.ShowWindowAsync(h, cmd);
                        }
                    }
                }
            }

            if ((now - _lastPolicyCheck).TotalMilliseconds >= POLICY_INTERVAL_MS)
            {
                _lastPolicyCheck = now;
                try { CheckRestartPolicy(pids, wins, false); }
                catch (Exception ex) { _lastDecision = "error " + ex.GetType().Name; }
            }

            UpdateTooltip(pids.Count > 0);
        }

        // After a start: show the window once it is there if the user clicked for it, or say that none came.
        private void WatchLaunch(bool windowThere, bool running)
        {
            if (Interlocked.Read(ref _launchedTicks) == 0 || _launchingAside) return;
            if (windowThere)
            {
                Interlocked.Exchange(ref _launchedTicks, 0);
                bool show = _showAfterLaunch;
                _showAfterLaunch = false;
                if (show) ShowAllAsideWindows();
            }
            else if (!LaunchSettling(running))
            {
                Interlocked.Exchange(ref _launchedTicks, 0);
                _showAfterLaunch = false;
                ShowBalloon(BALLOON_NO_WINDOW_CAME);
            }
        }

        private void UpdateTooltip(bool asideRunning)
        {
            if (_tray == null) return;
            string tip;
            if (_hookUnavailable) tip = TIP_HOOK_FAILED;
            else if (!asideRunning) tip = TIP_STOPPED;
            else if (_hidden.Count > 0) tip = TIP_HIDDEN;
            else tip = TIP_VISIBLE;
            if (_tray.Text != tip) _tray.Text = tip;
        }

        private void RefreshMenuState()
        {
            var pids = GetAsideBrowserPids();
            bool running = pids.Count > 0;
            _miShow.Enabled = running;
            _miHide.Enabled = running;
            _miStart.Enabled = !running && !_launchingAside && !LaunchSettling(false);
            _miModeDel.Checked = (_mode == HideMode.DeleteTab);
            _miModeHide.Checked = (_mode == HideMode.HideWindow);
            CheckCloseHook();
            _miStartup.Checked = IsStartupInstalled();
            _miAutoStart.Checked = _autoStartAside;
            _miAutoRestart.Checked = _autoRestart;
            _miRestartNow.Enabled = running && !_restarting && !_launchingAside;
            // While the browser is closed for a restart the helper finishes that first, so exiting is not offered.
            _miExit.Enabled = !_restartCritical && !_exitPending;
            UpdateMemoryInfoItem(pids);

            string decision = _restarting ? "restarting"
                : _lastDecision.StartsWith("error", StringComparison.Ordinal) ? _lastDecision
                : RestartPolicy.Decide(ReadRestartInputs(pids, EnumAsideMainWindows(pids), false));
            _miRestartInfo.Text = UiText.RestartStatus(decision, _autoRestart, _restartAtGB, _restartIdleMinutes, _cliQuietMinutes);
            long last = Interlocked.Read(ref _lastRestartTicks);
            _miLastRestart.Visible = last != 0;
            if (last != 0)
            {
                _miLastRestart.Text = string.Format(System.Globalization.CultureInfo.InvariantCulture, STATUS_LAST,
                    new DateTime(last, DateTimeKind.Utc).ToLocalTime().ToString("MM-dd HH:mm", System.Globalization.CultureInfo.InvariantCulture)
                    + " \u00b7 " + UiText.RestartResult(_lastRestartResult));
            }
        }

        private string GetStartupShortcutPath()
        {
            return Path.Combine(_startupDir, "Close To Tray Helper.lnk");
        }

        private bool IsStartupInstalled()
        {
            if (string.IsNullOrEmpty(_startupDir)) return false;
            string lnk = GetStartupShortcutPath();
            if (!File.Exists(lnk)) return false;
            object shell = null, shortcut = null;
            try
            {
                if ((File.GetAttributes(lnk) & FileAttributes.ReparsePoint) != 0) return false;
                Type t = Type.GetTypeFromProgID("WScript.Shell");
                shell = Activator.CreateInstance(t);
                shortcut = t.InvokeMember("CreateShortcut", System.Reflection.BindingFlags.InvokeMethod, null, shell, new object[] { lnk });
                var get = System.Reflection.BindingFlags.GetProperty;
                string target = (string)shortcut.GetType().InvokeMember("TargetPath", get, null, shortcut, null);
                string args = (string)shortcut.GetType().InvokeMember("Arguments", get, null, shortcut, null);
                return string.Equals(target, Path.Combine(Environment.SystemDirectory, "wscript.exe"), StringComparison.OrdinalIgnoreCase)
                    && string.Equals(args, "//B //Nologo \"" + _launcherVbs + "\"", StringComparison.OrdinalIgnoreCase);
            }
            catch { return false; }
            finally
            {
                if (shortcut != null) Marshal.ReleaseComObject(shortcut);
                if (shell != null) Marshal.ReleaseComObject(shell);
            }
        }

        private void ToggleStartupShortcut()
        {
            try
            {
                string lnk = GetStartupShortcutPath();
                if (File.Exists(lnk))
                {
                    if (!IsStartupInstalled())
                    {
                        ShowBalloon(BALLOON_STARTUP_FOREIGN);
                        return;
                    }
                    File.Delete(lnk);
                }
                else if (string.IsNullOrEmpty(_launcherVbs) || !File.Exists(_launcherVbs))
                {
                    ShowBalloon(BALLOON_STARTUP_FAILED);
                }
                else
                {
                    Directory.CreateDirectory(_startupDir);
                    Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                    object shell = Activator.CreateInstance(shellType);
                    try
                    {
                        object sc = shellType.InvokeMember("CreateShortcut", System.Reflection.BindingFlags.InvokeMethod, null, shell, new object[] { lnk });
                        Type scType = sc.GetType();
                        string wscript = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "wscript.exe");
                        scType.InvokeMember("TargetPath", System.Reflection.BindingFlags.SetProperty, null, sc, new object[] { wscript });
                        scType.InvokeMember("Arguments", System.Reflection.BindingFlags.SetProperty, null, sc, new object[] { string.Format("//B //Nologo \"{0}\"", _launcherVbs) });
                        scType.InvokeMember("WorkingDirectory", System.Reflection.BindingFlags.SetProperty, null, sc, new object[] { Path.GetDirectoryName(_launcherVbs) });
                        scType.InvokeMember("Description", System.Reflection.BindingFlags.SetProperty, null, sc, new object[] { "Close-to-tray helper (unofficial)" });
                        if (!string.IsNullOrEmpty(_asideExe) && !IsUncPath(_asideExe) && File.Exists(_asideExe))
                        {
                            scType.InvokeMember("IconLocation", System.Reflection.BindingFlags.SetProperty, null, sc, new object[] { _asideExe + ",0" });
                        }
                        scType.InvokeMember("Save", System.Reflection.BindingFlags.InvokeMethod, null, sc, null);
                        Marshal.ReleaseComObject(sc);
                    }
                    finally
                    {
                        Marshal.ReleaseComObject(shell);
                    }
                }
            }
            catch { ShowBalloon(BALLOON_STARTUP_FAILED); }
        }

        private void ToggleAutoStartAside()
        {
            _autoStartAside = !_autoStartAside;
            SavePrefs();
        }

        private void SavePrefs()
        {
            SavePrefs(true);
        }

        // tell = false for changes the user did not ask for: those may fail quietly.
        private void SavePrefs(bool tell)
        {
            if (string.IsNullOrEmpty(_prefsPath)) return;
            // The user may want to correct that file. Only a choice in the menu replaces it, and it is kept as .bad.
            if (_prefsUnreadable && !tell) return;
            string temp = _prefsPath + ".new";
            try
            {
                string dir = Path.GetDirectoryName(_prefsPath);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                // Written next to the old file and then swapped, so a crash never leaves half a file.
                File.WriteAllText(temp, PrefsJson(), new UTF8Encoding(false));
                if (File.Exists(_prefsPath)) File.Replace(temp, _prefsPath, _prefsUnreadable ? _prefsPath + ".bad" : null);
                else File.Move(temp, _prefsPath);
                _prefsUnreadable = false;
            }
            catch
            {
                try { File.Delete(temp); } catch { }
                if (tell) ShowBalloon(BALLOON_SAVE_FAILED);
            }
        }

        private string PrefsJson()
        {
            return string.Format(
                System.Globalization.CultureInfo.InvariantCulture,
                "{{\"mode\":\"{0}\",\"autoStartAside\":{1},\"closeToTray\":{2},\"autoRestart\":{3},\"restartAtGB\":{4:0.###},"
                + "\"restartAfterHours\":{5:0.###},\"restartIdleMinutes\":{6},\"restartCliQuietMinutes\":{7},"
                + "\"language\":{8},\"asideExe\":{9},\"welcomeShown\":{10}}}",
                _mode == HideMode.HideWindow ? "HideWindow" : "DeleteTab",
                _autoStartAside ? "true" : "false",
                _closeToTray ? "true" : "false",
                _autoRestart ? "true" : "false",
                _restartAtGB,
                _restartAfterHours,
                _restartIdleMinutes,
                _cliQuietMinutes,
                JsonText(_language),
                JsonText(_storedAsideExe),
                _welcomeShown ? "true" : "false");
        }

        internal static string JsonText(string value)
        {
            var text = new StringBuilder("\"");
            foreach (char c in value ?? "")
            {
                if (c == '"' || c == '\\') text.Append('\\').Append(c);
                else if (c < ' ' || c > '~') text.Append("\\u").Append(((int)c).ToString("x4"));
                else text.Append(c);
            }
            return text.Append('"').ToString();
        }

        private void ToggleAutoRestart()
        {
            _autoRestart = !_autoRestart;
            SavePrefs();
            if (_autoRestart)
                ShowBalloon(string.Format(System.Globalization.CultureInfo.InvariantCulture, BALLOON_AUTO_ON, _restartIdleMinutes), ToolTipIcon.Info);
        }

        private void RequestRestart(bool manual)
        {
            if (_cleanedUp) return;
            var pids = GetAsideBrowserPids();
            var wins = EnumAsideMainWindows(pids);
            CheckRestartPolicy(pids, wins, manual);
        }

        // Measures the browser. Changes nothing, so the menu can ask as well.
        private RestartInputs ReadRestartInputs(HashSet<int> pids, List<IntPtr> wins, bool manual)
        {
            var now = DateTime.UtcNow;
            long shared = pids.Count > 0 ? MemoryProbe.MaxSharedCommit(pids) : -1;
            _lastSharedGB = MemoryProbe.ToGB(shared);

            bool anyShown = false;
            foreach (var h in wins)
            {
                if (NativeMethods.IsWindowVisible(h) && !NativeMethods.IsIconic(h)) { anyShown = true; break; }
            }
            int mainPid = MainPidOf(wins);
            double quiet = _lastCliSeenUtc == DateTime.MinValue ? double.MaxValue : (now - _lastCliSeenUtc).TotalSeconds;

            var inputs = new RestartInputs();
            inputs.Enabled = _autoRestart;
            inputs.Manual = manual;
            inputs.BrowserRunning = pids.Count > 0;
            // Every browser window counts, also one hidden by something other than this helper: it would keep the
            // browser running after the visible one closes. No visible or tracked window means none.
            inputs.WindowCount = wins.Count == 0 ? 0 : Math.Max(wins.Count, CountBrowserWindows(pids));
            inputs.AnyWindowShown = anyShown;
            inputs.CanRelaunch = !string.IsNullOrEmpty(RelaunchExe(mainPid));
            inputs.Busy = _launchingAside || _restarting;
            inputs.CliRunning = _cliAlive;
            inputs.CliQuietSeconds = quiet >= int.MaxValue ? int.MaxValue : (int)Math.Max(0, quiet);
            inputs.CliQuietRequiredSeconds = _cliQuietMinutes * 60;
            inputs.FullScreenBusy = Outside.FullScreen();
            inputs.NoExitSameProcess = mainPid != 0 && mainPid == _noExitMainPid
                && NativeMethods.ProcessStartUtc(mainPid).Ticks == Interlocked.Read(ref _noExitMainStartTicks);
            inputs.SharedGB = _lastSharedGB;
            inputs.ThresholdGB = _restartAtGB;
            inputs.AfterHours = _restartAfterHours;
            inputs.UptimeHours = _restartAfterHours > 0 ? GetBrowserUptimeHours(pids) : -1;
            inputs.IdleSeconds = Outside.IdleSeconds();
            inputs.IdleRequiredSeconds = Math.Max(60, _restartIdleMinutes * 60);
            inputs.NowUtc = now;
            inputs.BackoffUntilUtc = new DateTime(Interlocked.Read(ref _backoffUntilTicks), DateTimeKind.Utc);
            return inputs;
        }

        // Asks RestartPolicy, then starts a restart or shows a balloon.
        private string CheckRestartPolicy(HashSet<int> pids, List<IntPtr> wins, bool manual)
        {
            var now = DateTime.UtcNow;
            var inputs = ReadRestartInputs(pids, wins, manual);
            string decision = RestartPolicy.Decide(inputs);
            if (decision == "audio-unknown" && !manual)
            {
                // Consume a result once. A failed, late or mismatched probe defers the restart
                // until a later policy interval instead of immediately starting another worker.
                var sample = Interlocked.Exchange(ref _audioResult, null);
                if (sample != null)
                {
                    inputs.Audio = sample.ForGroup(pids, NativeMethods.ProcessStartUtc, Stopwatch.GetTimestamp());
                    decision = RestartPolicy.Decide(inputs);
                }
                else if (StartAudioProbe(pids))
                {
                    decision = "audio-check";
                }
            }
            _lastDecision = decision;
            if (decision == RestartPolicy.Restart)
            {
                StartRestart(wins, MainPidOf(wins), !inputs.AnyWindowShown);
            }
            else if (manual)
            {
                // A hidden extra window cannot be closed from the desktop: say so instead of "keep one window".
                if (decision == "multi-window") ShowBalloon(CountBrowserWindows(pids) > wins.Count ? BALLOON_HIDDEN_WINDOW : BALLOON_MULTI);
                else if (decision == "not-running") ShowBalloon(BALLOON_NOT_RUNNING);
                else if (decision == "cli-running") ShowBalloon(BALLOON_CLI);
                else if (decision == "no-relaunch-path") ShowBalloon(BALLOON_NO_PATH);
                else if (decision == "no-windows") ShowBalloon(BALLOON_NO_WINDOWS);
                else if (decision == "busy") ShowBalloon(BALLOON_BUSY);
            }
            else if (RestartPolicy.ShouldWarn(inputs, decision) && (now - _lastBalloonUtc).TotalHours >= 1)
            {
                _lastBalloonUtc = now;
                ShowBalloon(BALLOON_HIGH);
            }
            return decision;
        }

        // Asks Core Audio on a background thread whether the browser plays or records sound, one probe at a time.
        // The answer is kept with its time and announced to the UI thread, which then runs the policy check again.
        private bool StartAudioProbe(HashSet<int> pids)
        {
            var copy = new HashSet<int>(pids);   // before the flag: a failure here must not leave it set
            if (Interlocked.CompareExchange(ref _audioProbeRunning, 1, 0) != 0) return false;
            try
            {
                var sample = new AudioSample(Stopwatch.GetTimestamp());
                var probe = new Thread(() =>
                {
                    sample.Measure(copy, NativeMethods.ProcessStartUtc, () => Outside.Audio(copy));
                    Interlocked.Exchange(ref _audioResult, sample);
                    Interlocked.Exchange(ref _audioProbeRunning, 0);
                    AddSignal(SIGNAL_AUDIO_DONE);
                });
                probe.IsBackground = true;
                probe.Name = "AudioProbe";
                probe.SetApartmentState(ApartmentState.MTA);
                probe.Start();
                return true;
            }
            catch
            {
                Interlocked.Exchange(ref _audioProbeRunning, 0);
                return false;
            }
        }

        private void ShowBalloon(string message)
        {
            ShowBalloon(message, ToolTipIcon.Warning);
        }

        private void ShowBalloon(string message, ToolTipIcon icon)
        {
            try { if (_tray != null) Outside.Balloon(_tray, APP_TITLE, message, icon); } catch { }
        }

        private void AddSignal(int bits)
        {
            int seen, next;
            do
            {
                seen = _uiSignals;
                next = seen | bits;
            } while (Interlocked.CompareExchange(ref _uiSignals, next, seen) != seen);
        }

        // Runs on the UI thread (Reconcile) for requests the restart thread cannot carry out itself.
        private void HandleRestartSignals(int signals)
        {
            // The sound probe answered: check the policy again in this pass.
            if ((signals & SIGNAL_AUDIO_DONE) != 0) _lastPolicyCheck = DateTime.MinValue;
            if ((signals & SIGNAL_SHOW_WINDOW) != 0) ShowAllAsideWindows();
            if ((signals & SIGNAL_BALLOON_FAILED) != 0) ShowBalloon(BALLOON_FAILED);
            else if ((signals & SIGNAL_BALLOON_PROMPT) != 0) ShowBalloon(BALLOON_PROMPT);
            else if ((signals & SIGNAL_BALLOON_NO_EXIT) != 0) ShowBalloon(BALLOON_NO_EXIT);
            else if ((signals & SIGNAL_BALLOON_START_FAILED) != 0) ShowBalloon(BALLOON_START_FAILED);
            else if ((signals & SIGNAL_BALLOON_RESTARTED) != 0)
            {
                string held = _heldBeforeRestartGB < 0 ? ""
                    : string.Format(System.Globalization.CultureInfo.InvariantCulture, HELD_BEFORE, Math.Round(_heldBeforeRestartGB, 1));
                ShowBalloon(string.Format(BALLOON_RESTARTED, held), ToolTipIcon.Info);
            }
        }

        // The browser process that owns the given window(s); 0 when unknown.
        private static int MainPidOf(List<IntPtr> wins)
        {
            foreach (var h in wins)
            {
                uint pid;
                NativeMethods.GetWindowThreadProcessId(h, out pid);
                if (pid != 0) return (int)pid;
            }
            return 0;
        }

        // The executable that starts the browser again: the running browser's own file, so the same install comes
        // back; when that cannot be read, the configured or detected Aside.exe.
        private string RelaunchExe(int mainPid)
        {
            if (mainPid != 0)
            {
                string path = BrowserPath(mainPid);
                if (!string.IsNullOrEmpty(path) && File.Exists(path)) return path;
            }
            if (!string.IsNullOrEmpty(_asideExe) && File.Exists(_asideExe)) return _asideExe;
            return null;
        }

        private void UpdateMemoryInfoItem(HashSet<int> pids)
        {
            if (_miMemInfo == null) return;
            long shared = pids.Count > 0 ? MemoryProbe.MaxSharedCommit(pids) : -1;
            _lastSharedGB = MemoryProbe.ToGB(shared);
            _miMemInfo.Text = pids.Count == 0 ? MEM_INFO_PREFIX + MEM_INFO_NOT_RUNNING
                : _lastSharedGB < 0 ? MEM_INFO_UNKNOWN
                : MEM_INFO_PREFIX + _lastSharedGB.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) + " GB";
        }

        private static double GetBrowserUptimeHours(HashSet<int> pids)
        {
            DateTime earliest = DateTime.MaxValue;
            foreach (int pid in pids)
            {
                DateTime started = NativeMethods.ProcessStartUtc(pid);
                if (started != DateTime.MinValue && started < earliest) earliest = started;
            }
            if (earliest == DateTime.MaxValue) return -1;
            return (DateTime.UtcNow - earliest).TotalHours;
        }

        private void StartRestart(List<IntPtr> wins, int mainPid, bool rehideAfter)
        {
            if (_restarting || _launchingAside || _cleanedUp || mainPid == 0) return;
            string exe = RelaunchExe(mainPid);
            if (string.IsNullOrEmpty(exe)) return;
            // Keep the main process open (SYNCHRONIZE) so the wait is about this process even if its id is reused.
            IntPtr mainHandle = NativeMethods.OpenProcess(NativeMethods.SYNCHRONIZE | NativeMethods.PROCESS_QUERY_LIMITED_INFORMATION, false, mainPid);
            if (mainHandle == IntPtr.Zero) return;
            long mainStartTicks = NativeMethods.ProcessStartUtc(mainPid).Ticks;
            string arguments = RelaunchOptions.Build(NativeMethods.ProcessArguments(mainPid));
            _heldBeforeRestartGB = _lastSharedGB;
            var targets = new List<IntPtr>(wins);
            foreach (var h in _hidden.Keys)
            {
                if (!targets.Contains(h)) targets.Add(h);
            }
            // The restart thread counts the main process's windows, visible or hidden: a window this helper hides
            // during the wait, or one the user opens, still counts as open.
            var mainOnly = new HashSet<int>();
            mainOnly.Add(mainPid);
            _restarting = true;
            _restartCritical = true;
            _showAfterRestart = false;
            _rehideCounts.Clear();
            // Start the waiting thread first: if that fails, nothing has been closed yet.
            try
            {
                var worker = new Thread(() => RunRestart(exe, arguments, mainPid, mainStartTicks, mainHandle, mainOnly, rehideAfter));
                worker.IsBackground = true;
                worker.Name = "BrowserRestart";
                worker.Start();
            }
            catch
            {
                NativeMethods.CloseHandle(mainHandle);
                _restartCritical = false;
                _restarting = false;
                return;
            }
            // Ask the window to close the normal way (a posted WM_CLOSE does not pass through the close-button mouse
            // hook), so the browser saves its session and exits on its own.
            foreach (var h in targets)
            {
                if (IsCandidateAsideWindow(h, mainOnly)) NativeMethods.PostMessage(h, NativeMethods.WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            }
        }

        // Runs on its own background thread: waits for the browser to exit, then starts it again. Never kills a
        // process. While _restartCritical is set the browser may be closed and not open again yet, so RequestExit
        // waits for it to clear.
        private void RunRestart(string exe, string arguments, int mainPid, long mainStartTicks, IntPtr mainHandle,
            HashSet<int> mainOnly, bool rehideAfter)
        {
            string result = "unknown";
            try
            {
                bool exited = WaitExit(mainHandle, Outside.CloseWaitMs);
                if (!exited && CountBrowserWindows(mainOnly) > 0)
                {
                    // A window is still open, so a page asks something (for example "Leave site?"). The browser is
                    // open, so this part is not critical: show the window, tell the user, and wait for the answer.
                    AddSignal(SIGNAL_SHOW_WINDOW | SIGNAL_BALLOON_PROMPT);
                    _restartCritical = false;
                    int answer = WaitForPromptAnswer(mainHandle, mainOnly);
                    if (answer == PROMPT_EXITED)
                    {
                        if (SessionIsEnding()) { result = "session-ending"; return; }
                        result = Relaunch(exe, arguments, false) ? "restarted-after-prompt" : "relaunch-failed";
                        SetBackoff(result == "restarted-after-prompt" ? COOLDOWN_AFTER_RESTART : BACKOFF_FAILED);
                        return;
                    }
                    if (answer == PROMPT_STILL_OPEN)
                    {
                        // No answer in time, or the user chose to stay: leave the browser as it is.
                        result = "blocked";
                        SetBackoff(BACKOFF_FAILED);
                        return;
                    }
                    // PROMPT_WINDOWS_GONE: the windows closed but the process stays; handled below like any other.
                }
                else if (!exited)
                {
                    // No window is left but the process lives on: give a slow shutdown a little more time.
                    exited = WaitExit(mainHandle, Outside.SlowExitWaitMs);
                }
                if (SessionIsEnding())
                {
                    result = "session-ending";
                    return;
                }
                if (exited)
                {
                    result = Relaunch(exe, arguments, rehideAfter) ? "restarted" : "relaunch-failed";
                    SetBackoff(result == "restarted" ? COOLDOWN_AFTER_RESTART : BACKOFF_FAILED);
                    if (result == "restarted" && rehideAfter && !_showAfterRestart) AddSignal(SIGNAL_BALLOON_RESTARTED);
                }
                else
                {
                    // The browser keeps running without windows (for example a "keep running in the background"
                    // setting): bring its window back. Its memory is not released, so this process (same id and start
                    // time) is not restarted automatically again while it lives.
                    Interlocked.Exchange(ref _noExitMainStartTicks, mainStartTicks);
                    _noExitMainPid = mainPid;
                    result = Relaunch(exe, arguments, false) ? "no-exit" : "relaunch-failed";
                    if (result == "no-exit") AddSignal(SIGNAL_BALLOON_NO_EXIT);
                    SetBackoff(BACKOFF_FAILED);
                }
            }
            catch (Exception ex)
            {
                result = "error:" + ex.GetType().Name;
                SetBackoff(BACKOFF_FAILED);
                AddSignal(SIGNAL_BALLOON_FAILED);
            }
            finally
            {
                NativeMethods.CloseHandle(mainHandle);
                _lastRestartResult = result;
                Interlocked.Exchange(ref _lastRestartTicks, DateTime.UtcNow.Ticks);
                _restartCritical = false;
                _restarting = false;
            }
        }

        private const int PROMPT_EXITED = 0;
        private const int PROMPT_WINDOWS_GONE = 1;
        private const int PROMPT_STILL_OPEN = 2;

        // Waits up to PromptWaitMs for the user's answer. When the windows go away (the user chose to leave, or
        // closed the browser), the browser is closing: from then on an exit request waits for the relaunch again,
        // and the browser gets SlowExitWaitMs more to finish.
        private int WaitForPromptAnswer(IntPtr mainHandle, HashSet<int> mainOnly)
        {
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < Outside.PromptWaitMs)
            {
                if (WaitExit(mainHandle, 1000))
                {
                    _restartCritical = true;
                    return PROMPT_EXITED;
                }
                if (CountBrowserWindows(mainOnly) == 0)
                {
                    _restartCritical = true;
                    return WaitExit(mainHandle, Outside.SlowExitWaitMs) ? PROMPT_EXITED : PROMPT_WINDOWS_GONE;
                }
            }
            if (!WaitExit(mainHandle, 0)) return PROMPT_STILL_OPEN;
            _restartCritical = true;
            return PROMPT_EXITED;
        }

        // True when Windows is signing out or shutting down. A query to end the session can still be cancelled, so
        // after a query in the last minute this waits up to SESSION_END_CONFIRM_MS (timed on this thread) for
        // Windows to confirm with SessionEnded; without that confirmation the session goes on.
        private bool SessionIsEnding()
        {
            if (_sessionEnded) return true;
            long asked = Interlocked.Read(ref _sessionEndingTicks);
            if (asked == 0) return false;
            if (NativeMethods.AwakeTime().Ticks - asked > TimeSpan.FromMinutes(1).Ticks) return false;
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < SESSION_END_CONFIRM_MS)
            {
                if (_sessionEnded) return true;
                Thread.Sleep(250);
            }
            return _sessionEnded;
        }

        private static bool WaitExit(IntPtr process, int ms)
        {
            return NativeMethods.WaitForSingleObject(process, (uint)ms) == NativeMethods.WAIT_OBJECT_0;
        }

        private void SetBackoff(TimeSpan span)
        {
            Interlocked.Exchange(ref _backoffUntilTicks, DateTime.UtcNow.Add(span).Ticks);
        }

        // Starts the browser again with its last session. Returns false, and asks for a balloon, when it cannot.
        private bool Relaunch(string exe, string arguments, bool rehideAfter)
        {
            if (string.IsNullOrEmpty(exe) || !File.Exists(exe))
            {
                AddSignal(SIGNAL_BALLOON_FAILED);
                return false;
            }
            for (int attempt = 0; attempt < 2; attempt++)
            {
                if (SessionIsEnding()) return false;
                try
                {
                    var psi = new ProcessStartInfo();
                    // Read again for every attempt: a click on the tray icon meanwhile means "leave it on screen".
                    bool rehide = rehideAfter && !_showAfterRestart;
                    psi.FileName = exe;
                    psi.Arguments = arguments;
                    psi.WorkingDirectory = Path.GetDirectoryName(exe);
                    psi.UseShellExecute = true;
                    psi.WindowStyle = rehide ? ProcessWindowStyle.Minimized : ProcessWindowStyle.Normal;
                    // Mark the relaunch before starting (settle time, rehide grace), so even a fast window is caught,
                    // and undo the mark when starting fails, so the Start item works again at once.
                    long startTicks = NativeMethods.AwakeTime().Ticks;
                    _rehideExe = exe;
                    Interlocked.Exchange(ref _relaunchedTicks, startTicks);
                    Interlocked.Exchange(ref _rehideUntilTicks, rehide ? startTicks + TimeSpan.FromMilliseconds(REHIDE_GRACE_MS).Ticks : 0);
                    if (_showAfterRestart) Interlocked.Exchange(ref _rehideUntilTicks, 0);
                    using (Outside.Start(psi)) { }
                }
                catch
                {
                    Interlocked.Exchange(ref _relaunchedTicks, 0);
                    Interlocked.Exchange(ref _rehideUntilTicks, 0);
                    if (attempt == 0) Thread.Sleep(2000);
                    continue;
                }
                // Only retry a rejected start. A slow but accepted start must not
                // spawn a second browser or earn a successful restart cooldown.
                var recovery = new WindowRecovery(exe);
                _recovery = recovery;
                try
                {
                    // Counted in passes and not by a clock: the PC may go to sleep meanwhile.
                    for (int left = Outside.RelaunchSettleMs / 100; left > 0 && !_sessionEnded; left--)
                    {
                        if (recovery.Confirmed)
                        {
                            // The user clicked the icon meanwhile. The window may have come up minimized all the same.
                            if (_showAfterRestart) AddSignal(SIGNAL_SHOW_WINDOW);
                            // From here on a missing window means that the user closed it, not that it is still coming.
                            Interlocked.Exchange(ref _relaunchedTicks, 0);
                            long end = NativeMethods.AwakeTime().AddMilliseconds(REHIDE_AFTER_WINDOW_MS).Ticks;
                            long until = Interlocked.Read(ref _rehideUntilTicks);
                            if (until > end) Interlocked.CompareExchange(ref _rehideUntilTicks, end, until);
                            return true;
                        }
                        // The start was accepted and the window comes up normally: a helper that was asked to exit may go.
                        if (_exitPending) return true;
                        Thread.Sleep(100);
                    }
                }
                finally
                {
                    _recovery = null;
                }
                Interlocked.Exchange(ref _rehideUntilTicks, 0);
                Interlocked.Exchange(ref _relaunchedTicks, 0);
                break;
            }
            AddSignal(SIGNAL_BALLOON_FAILED);
            return false;
        }

        private static int CountBrowserWindows(HashSet<int> pids)
        {
            int n = 0;
            NativeMethods.EnumWindows((h, l) =>
            {
                if (IsCandidateAsideWindow(h, pids)) n++;
                return true;
            }, IntPtr.Zero);
            return n;
        }

        // For RelaunchSettleMs after a restart started the browser again, the new process may have no window yet: a
        // request to show or start the browser then waits for that window instead of starting a second browser.
        private bool RelaunchSettling()
        {
            long t = Interlocked.Read(ref _relaunchedTicks);
            return t != 0 && NativeMethods.AwakeTime().Ticks - t < TimeSpan.FromMilliseconds(Outside.RelaunchSettleMs).Ticks;
        }

        // The same after an ordinary start. A browser that runs but has no window yet (the first start after sign-in
        // can be slow) gets as long as a restarted one.
        private bool LaunchSettling(bool running)
        {
            long t = Interlocked.Read(ref _launchedTicks);
            int limit = running ? Math.Max(LAUNCH_SETTLE_MS, Outside.RelaunchSettleMs) : LAUNCH_SETTLE_MS;
            return t != 0 && NativeMethods.AwakeTime().Ticks - t < TimeSpan.FromMilliseconds(limit).Ticks;
        }

        // Starts the browser. show = true (a click on the tray icon, -Show, -Toggle) leaves its window on screen;
        // false (menu item, start with the helper) starts it into the tray.
        private void LaunchAsideAsync(bool show)
        {
            if (_restarting || RelaunchSettling())
            {
                // A restart is opening the browser again: show it when it comes back instead of starting another one.
                _showAfterRestart = true;
                Interlocked.Exchange(ref _rehideUntilTicks, 0);
                return;
            }
            if (_launchingAside || LaunchSettling(IsAsideBrowserRunning()))
            {
                // Started already, no window yet. A second start would open a second window.
                if (show) _showAfterLaunch = true;
                return;
            }
            // Prefer an optional launcher script (for example one that starts Aside minimized
            // and returns focus); otherwise start Aside.exe directly.
            bool useScript = !string.IsNullOrEmpty(_asideUpScript) && File.Exists(_asideUpScript);
            bool useExe = !useScript && !string.IsNullOrEmpty(_asideExe) && File.Exists(_asideExe);
            if (!useScript && !useExe)
            {
                ShowBalloon(BALLOON_NO_BROWSER);
                return;
            }
            string exe = _asideExe;
            _launchingAside = true;
            _showAfterLaunch = show;
            Interlocked.Exchange(ref _launchedTicks, NativeMethods.AwakeTime().Ticks);
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    var psi = new ProcessStartInfo();
                    // Not the helper's own folder: Windows does not remove a folder that a running program works in.
                    psi.WorkingDirectory = Path.GetDirectoryName(useScript ? _asideUpScript : exe);
                    if (useScript)
                    {
                        psi.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
                        psi.Arguments = string.Format("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"{0}\"", _asideUpScript);
                        psi.UseShellExecute = false;
                        psi.CreateNoWindow = true;
                        using (var proc = Outside.Start(psi))
                        {
                            if (proc != null) proc.WaitForExit(35000);
                        }
                    }
                    else
                    {
                        psi.FileName = exe;
                        psi.UseShellExecute = true;
                        psi.WindowStyle = show ? ProcessWindowStyle.Normal : ProcessWindowStyle.Minimized;
                        using (Outside.Start(psi)) { }
                    }
                    Interlocked.Exchange(ref _launchedTicks, NativeMethods.AwakeTime().Ticks);
                }
                catch
                {
                    Interlocked.Exchange(ref _launchedTicks, 0);
                    AddSignal(SIGNAL_BALLOON_START_FAILED);
                }
                finally
                {
                    _launchingAside = false;
                }
            });
        }

        private void RestoreAllOnExit()
        {
            if (_cleanedUp) return;
            _cleanedUp = true;

            if (_closeInterceptor != null)
            {
                try { _closeInterceptor.Dispose(); } catch { }
                _closeInterceptor = null;
            }

            if (_timer != null)
            {
                try { _timer.Stop(); _timer.Dispose(); } catch { }
                _timer = null;
            }

            foreach (var kv in _hidden)
            {
                try { ApplyRestore(kv.Key, kv.Value, false); } catch { }
            }
            _hidden.Clear();

            if (_tray != null)
            {
                try { _tray.Visible = false; _tray.Dispose(); } catch { }
                _tray = null;
            }
            if (_ownedIcon != null)
            {
                try { _ownedIcon.Dispose(); } catch { }
                _ownedIcon = null;
            }
            if (_menu != null)
            {
                try { _menu.Dispose(); } catch { }
                _menu = null;
            }
            if (_showBoldFont != null)
            {
                try { _showBoldFont.Dispose(); } catch { }
                _showBoldFont = null;
            }
            if (_listener != null)
            {
                try { _listener.Dispose(); } catch { }
                _listener = null;
            }
            _taskbar.Dispose();
        }

        // Windows asks whether the session may end; another program can still cancel that. Restoring windows and
        // stopping happen in OnSessionEnded, once Windows confirms, so a cancelled sign-out leaves a working helper.
        private void OnSessionEnding(object sender, SessionEndingEventArgs e)
        {
            Interlocked.Exchange(ref _sessionEndingTicks, NativeMethods.AwakeTime().Ticks);
        }

        private void OnSessionEnded(object sender, SessionEndedEventArgs e)
        {
            _sessionEnded = true;
            RestoreAllOnExit();
        }

        private void OnProcessExit(object sender, EventArgs e)
        {
            RestoreAllOnExit();
        }

        private void OnApplicationExit(object sender, EventArgs e)
        {
            RestoreAllOnExit();
        }

        public void RequestExit()
        {
            if (_restartCritical)
            {
                // The browser is closed and not open again yet: finish that first; Reconcile exits afterwards. Nobody
                // is left to bring a hidden window back then, so it opens normally.
                _showAfterRestart = true;
                Interlocked.Exchange(ref _rehideUntilTicks, 0);
                _exitPending = true;
                if (_miExit != null) _miExit.Enabled = false;
                return;
            }
            RestoreAllOnExit();
            ExitThread();
        }

        private static void PumpEvents(int durationMs)
        {
            var sw = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < durationMs)
            {
                Application.DoEvents();
                Thread.Sleep(10);
            }
        }

        private static bool WaitForUiaCloseRect(CloseButtonInterceptor interceptor, IntPtr hwnd, out RECT closeRect, int timeoutMs)
        {
            var sw = Stopwatch.StartNew();
            var lastKick = Stopwatch.StartNew();
            while (sw.ElapsedMilliseconds < timeoutMs)
            {
                if (interceptor.TryGetCachedCloseRect(hwnd, out closeRect))
                {
                    return true;
                }
                if (lastKick.ElapsedMilliseconds >= 250)
                {
                    interceptor.TriggerUiaRefreshAsync(hwnd);
                    lastKick.Restart();
                }
                Application.DoEvents();
                Thread.Sleep(15);
            }
            return interceptor.TryGetCachedCloseRect(hwnd, out closeRect);
        }

        // Pure live verification of WH_MOUSE_LL install/unhook, UIA close-button detection,
        // WM_NCHITTEST(HTCLOSE) fallback, paired LBUTTONUP swallowing, client pass-through,
        // overlapping-window occlusion guard, multi-window pass-through, and disable state.
        // All UIA queries run off the owning STA UI thread while pumping Application.DoEvents().
        // Never moves the user's mouse cursor or calls SendInput.
        public static string RunCloseInterceptTest()
        {
            bool recoveryOk = false;
            bool hookInstalled = false;
            bool hookUnhooked = false;
            bool uiaCloseFound = false;
            bool htCloseMatched = false;
            bool singleIntercepted = false;
            bool pairedUpSwallowed = false;
            bool htCloseFallbackIntercepted = false;
            bool clientPassed = false;
            bool occludedPassed = false;
            bool multiTargetVerified = false;
            bool multiPassed = false;
            bool disabledPassed = false;

            int interceptedCount = 0;
            IntPtr lastInterceptedHwnd = IntPtr.Zero;

            using (var interceptor = new CloseButtonInterceptor(h =>
            {
                interceptedCount++;
                lastInterceptedHwnd = h;
            }))
            using (var f1 = new Form())
            {
                f1.Text = "CloseToTraySelfTest_Primary";
                f1.Width = 340;
                f1.Height = 220;
                f1.StartPosition = FormStartPosition.Manual;
                f1.Left = 120;
                f1.Top = 120;
                f1.TopMost = true;
                f1.Show();
                PumpEvents(80);

                // Exercise the production owner/path check on a real disposable
                // window. No browser is closed, launched, or inspected here.
                using (var self = Process.GetCurrentProcess())
                {
                    var recovery = new WindowRecovery(NativeMethods.ImagePath(self.Id));
                    var windows = new List<IntPtr> { f1.Handle };
                    recovery.Scan(windows);
                    recovery.Scan(windows);
                    bool early = recovery.Confirmed;
                    recovery.Scan(windows);
                    recoveryOk = !early && recovery.Confirmed;
                }

                interceptor.Enabled = true;
                hookInstalled = interceptor.IsHookActive;
                interceptor.UpdateTrackedWindows(new[] { f1.Handle });

                RECT closeRect;
                // The first use of UI Automation can take several seconds on a PC that is busy or has just started.
                uiaCloseFound = WaitForUiaCloseRect(interceptor, f1.Handle, out closeRect, 15000);
                if (uiaCloseFound)
                {
                    var closePt = new POINT
                    {
                        X = (closeRect.Left + closeRect.Right) / 2,
                        Y = (closeRect.Top + closeRect.Bottom) / 2
                    };

                    IntPtr hitRes;
                    IntPtr ok = NativeMethods.SendMessageTimeout(
                        f1.Handle,
                        NativeMethods.WM_NCHITTEST,
                        IntPtr.Zero,
                        NativeMethods.MakeScreenLParam(closePt.X, closePt.Y),
                        NativeMethods.SMTO_ABORTIFHUNG | NativeMethods.SMTO_BLOCK,
                        80,
                        out hitRes);
                    htCloseMatched = (ok != IntPtr.Zero && hitRes.ToInt64() == NativeMethods.HTCLOSE);

                    // 1. Single tracked window + cached UIA rect: LBUTTONDOWN swallowed, paired LBUTTONUP swallowed, stray LBUTTONUP NOT swallowed.
                    bool downSwallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, closePt);
                    bool up1Swallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONUP, closePt);
                    bool up2Swallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONUP, closePt);
                    singleIntercepted = (downSwallowed && interceptedCount == 1 && lastInterceptedHwnd == f1.Handle);
                    pairedUpSwallowed = (up1Swallowed && !up2Swallowed);

                    // 2. Clear UIA cache to force Layer B (WM_NCHITTEST == HTCLOSE) fallback path.
                    interceptor.ClearUiaCache();
                    bool fbDown = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, closePt);
                    bool fbUp = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONUP, closePt);
                    htCloseFallbackIntercepted = (fbDown && fbUp && interceptedCount == 2 && lastInterceptedHwnd == f1.Handle);

                    // Restore UIA cache asynchronously while pumping UI thread.
                    interceptor.TriggerUiaRefreshAsync(f1.Handle);
                    RECT dummyRect;
                    WaitForUiaCloseRect(interceptor, f1.Handle, out dummyRect, 15000);

                    // 3. Click on center client area must pass through untouched.
                    RECT wr1;
                    NativeMethods.GetWindowRect(f1.Handle, out wr1);
                    var clientPt = new POINT { X = (wr1.Left + wr1.Right) / 2, Y = (wr1.Top + wr1.Bottom) / 2 + 20 };
                    bool clientSwallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, clientPt);
                    clientPassed = (!clientSwallowed && interceptedCount == 2);

                    // 4. Overlapping window covering f1's X button: WindowFromPoint hits cover window -> must NOT intercept.
                    using (var fCover = new Form())
                    {
                        fCover.Text = "CloseToTraySelfTest_Cover";
                        fCover.Width = 260;
                        fCover.Height = 180;
                        fCover.StartPosition = FormStartPosition.Manual;
                        fCover.Left = closePt.X - 80;
                        fCover.Top = Math.Max(0, closePt.Y - 40);
                        fCover.TopMost = true;
                        fCover.Show();
                        fCover.BringToFront();
                        PumpEvents(80);

                        bool occSwallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, closePt);
                        occludedPassed = (!occSwallowed && interceptedCount == 2);
                        fCover.Close();
                    }
                    PumpEvents(40);

                    // 5. Multi-window (2 tracked windows): clicking X on window 2 must NOT intercept.
                    using (var f2 = new Form())
                    {
                        f2.Text = "CloseToTraySelfTest_Secondary";
                        f2.Width = 340;
                        f2.Height = 220;
                        f2.StartPosition = FormStartPosition.Manual;
                        f2.Left = 180;
                        f2.Top = 200;
                        f2.TopMost = true;
                        f2.Show();
                        PumpEvents(80);

                        // The second form's UIA provider can appear after Show().
                        // Use the same bounded refresh as the first form, then
                        // track both windows before testing the actual hit.
                        interceptor.UpdateTrackedWindows(new[] { f2.Handle });
                        RECT cr2;
                        if (WaitForUiaCloseRect(interceptor, f2.Handle, out cr2, 15000))
                        {
                            interceptor.UpdateTrackedWindows(new[] { f1.Handle, f2.Handle });
                            var pt2 = new POINT { X = (cr2.Left + cr2.Right) / 2, Y = (cr2.Top + cr2.Bottom) / 2 };
                            multiTargetVerified =
                                NativeMethods.GetAncestor(NativeMethods.WindowFromPoint(pt2), NativeMethods.GA_ROOT) == f2.Handle &&
                                NativeMethods.SendMessageTimeout(f2.Handle, NativeMethods.WM_NCHITTEST, IntPtr.Zero,
                                    NativeMethods.MakeScreenLParam(pt2.X, pt2.Y),
                                    NativeMethods.SMTO_ABORTIFHUNG | NativeMethods.SMTO_BLOCK, 80, out hitRes) != IntPtr.Zero &&
                                hitRes.ToInt64() == NativeMethods.HTCLOSE;
                            bool mSwallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, pt2);
                            multiPassed = multiTargetVerified && !mSwallowed && interceptedCount == 2;
                        }
                        f2.Close();
                    }
                    PumpEvents(40);

                    // 6. Disable interceptor: hook cleanly unhooks and X passes through.
                    interceptor.UpdateTrackedWindows(new[] { f1.Handle });
                    interceptor.Enabled = false;
                    hookUnhooked = !interceptor.IsHookActive;
                    bool disSwallowed = interceptor.ProcessMouseMessage(NativeMethods.WM_LBUTTONDOWN, closePt);
                    disabledPassed = (!disSwallowed && interceptedCount == 2);
                }
                else
                {
                    interceptor.Enabled = false;
                    hookUnhooked = !interceptor.IsHookActive;
                }

                if (!f1.IsDisposed) f1.Close();
            }

            return string.Format(
                "hook_installed={0};hook_unhooked={1};uia_close_found={2};htclose_matched={3};single_intercepted={4};paired_up_swallowed={5};htclose_fallback_intercepted={6};client_passed={7};occluded_passed={8};multi_passed={9};disabled_passed={10};window_recovery={11};multi_target_verified={12}",
                hookInstalled, hookUnhooked, uiaCloseFound, htCloseMatched,
                singleIntercepted, pairedUpSwallowed, htCloseFallbackIntercepted,
                clientPassed, occludedPassed, multiPassed, disabledPassed, recoveryOk, multiTargetVerified);
        }

        // NotifyIcon refuses tooltips longer than 63 characters. Longest one over both languages.
        public static int MaxTipLength()
        {
            bool korean = UiText.Korean;
            int max = 0;
            try
            {
                foreach (bool pick in new[] { true, false })
                {
                    UiText.Korean = pick;
                    foreach (string tip in new[] { APP_TITLE, TIP_HOOK_FAILED, TIP_HIDDEN, TIP_VISIBLE, TIP_STOPPED })
                        max = Math.Max(max, tip.Length);
                }
            }
            finally
            {
                UiText.Korean = korean;
            }
            return max;
        }

        public static string RunSelfTest(string asideExe)
        {
            NativeMethods.TryEnablePerMonitorDpi();
            bool iconFromExe = false;
            using (Icon extracted = TryExtractIcon(asideExe))
            {
                iconFromExe = (extracted != null && extracted.Width > 0);
            }
            Icon fallbackIcon = SystemIcons.Application;
            bool iconOk = iconFromExe || (fallbackIcon != null && fallbackIcon.Width > 0);
            bool shellTrayPresent = NativeMethods.FindWindow("Shell_TrayWnd", null) != IntPtr.Zero;
            bool tbReady;
            using (var tb = new TaskbarBridge())
            {
                bool changed;
                tbReady = tb.EnsureReady(out changed);
            }
            uint ipcMsg = NativeMethods.RegisterWindowMessage(AsideIpc.IpcMessageName);
            int maxTipLen = MaxTipLength();
            string closeDiag = RunCloseInterceptTest();
            return string.Format(
                "icon_ok={0};icon_from_exe={1};shell_tray={2};taskbar_ready={3};ipc_msg={4};tip_len={5};{6}",
                iconOk, iconFromExe, shellTrayPresent, tbReady, ipcMsg > 0, maxTipLen, closeDiag);
        }
    }
}
'@

if (-not ('CloseToTrayHelper.AsideTrayContext' -as [type])) {
    Add-Type -TypeDefinition $CSharpSource -ReferencedAssemblies @(
        'System.Windows.Forms', 'System.Drawing',
        'UIAutomationClient', 'UIAutomationTypes', 'WindowsBase'
    )
}

# -Restart is not an option of this script. Declaring it keeps PowerShell from reading it as a prefix of
# -RestartBrowser, which would close and reopen the browser.
if ($Restart) {
    Out-Result ([ordered]@{ action = 'none'; error = 'unknown option -Restart'; browser = '-RestartBrowser'; helper = '-Stop, wait until the helper has exited (up to about 3 minutes while it finishes a browser restart), then start it again' }) '[close-to-tray] -Restart is not an option. To restart the browser use -RestartBrowser; to restart this helper use -Stop, wait until it has exited, then start it again.'
    exit 2
}

# What the resident helper runs with. -PolicyTest prints the same object, so a test can check every field.
function New-TraySettings($Prefs) {
    $settings = New-Object CloseToTrayHelper.TraySettings
    $settings.Version = $HelperVersion
    $settings.AsideExe = $ResolvedAsideExe
    $settings.StoredAsideExe = $Prefs.asideExe
    $settings.AsideUpScript = $AsideUpScript
    $settings.PrefsPath = $PrefsPath
    $settings.StartupDir = $StartupDir
    $settings.LauncherVbs = $LauncherVbs
    $settings.Language = $Prefs.language
    $settings.Mode = [CloseToTrayHelper.HideMode]$Prefs.mode
    $settings.AutoStartAside = $Prefs.autoStartAside
    $settings.CloseToTray = $Prefs.closeToTray
    $settings.AutoRestart = $Prefs.autoRestart
    $settings.RestartAtGB = $Prefs.restartAtGB
    $settings.RestartAfterHours = $Prefs.restartAfterHours
    $settings.RestartIdleMinutes = $Prefs.restartIdleMinutes
    $settings.RestartCliQuietMinutes = $Prefs.restartCliQuietMinutes
    $settings.WelcomeShown = $Prefs.welcomeShown
    $settings.PrefsUnreadable = $Prefs.unreadable
    $settings.StartAsideNow = [bool]$StartAside
    return $settings
}

# Handle one-shot IPC control flags (-Stop, -Show, -Hide, -Toggle).
if ($Stop -or $Show -or $Hide -or $Toggle -or $RestartBrowser) {
    $cmd = [CloseToTrayHelper.TrayIpcCommand]::None
    $name = 'none'
    if ($Stop) { $cmd = [CloseToTrayHelper.TrayIpcCommand]::Stop; $name = 'stop' }
    elseif ($Show) { $cmd = [CloseToTrayHelper.TrayIpcCommand]::Show; $name = 'show' }
    elseif ($Hide) { $cmd = [CloseToTrayHelper.TrayIpcCommand]::Hide; $name = 'hide' }
    elseif ($Toggle) { $cmd = [CloseToTrayHelper.TrayIpcCommand]::Toggle; $name = 'toggle' }
    elseif ($RestartBrowser) { $cmd = [CloseToTrayHelper.TrayIpcCommand]::RestartBrowser; $name = 'restart-browser' }
    $running = [CloseToTrayHelper.AsideIpc]::IsHelperRunning()
    $sent = [CloseToTrayHelper.AsideIpc]::SendCommand($cmd)
    $res = [ordered]@{ action = $name; running = $running; sent = $sent }
    Out-Result $res ("[close-to-tray] command=$name running=$running sent=$sent")
    exit 0
}

# Handle offline -PolicyTest: checks the restart decision table and how the saved preferences
# are read. Opens no window and touches no other process.
if ($PolicyTest) {
    $diag = [CloseToTrayHelper.RestartPolicy]::RunTable()
    $kv = @{}
    foreach ($pair in ($diag -split ';')) {
        $parts = $pair -split '=', 2
        if ($parts.Count -eq 2) { $kv[$parts[0]] = $parts[1] }
    }
    $prefs = Read-TrayPrefs $PrefsPath
    $settings = New-TraySettings $prefs
    $ok = ($kv['ok'] -eq 'True')
    $res = [ordered]@{
        action = 'policy-test'
        version = $HelperVersion
        ok = $ok
        cases = [int]$kv['cases']
        failed = [string]$kv['failed']
        prefs = [ordered]@{
            auto_restart = [bool]$prefs.autoRestart
            restart_at_gb = [double]$prefs.restartAtGB
            restart_after_hours = [double]$prefs.restartAfterHours
            restart_idle_minutes = [int]$prefs.restartIdleMinutes
            restart_cli_quiet_minutes = [int]$prefs.restartCliQuietMinutes
            language = [string]$prefs.language
            aside_exe = [string]$prefs.asideExe
        }
        settings = ($settings | Select-Object -Property * -ExcludeProperty Mode)
        mode = [string]$settings.Mode
    }
    Out-Result $res ("[close-to-tray] policy-test ok=$ok cases=$($kv['cases']) failed=$($kv['failed'])")
    if ($ok) { exit 0 } else { exit 1 }
}

# Handle offline -SelfTest: compiles the controller, briefly shows three small top-most
# test windows and installs a temporary mouse hook; never touches Aside or holds the mutex.
if ($SelfTest) {
    $prefs = Get-RunPrefs
    $csDiag = [CloseToTrayHelper.AsideTrayContext]::RunSelfTest($ResolvedAsideExe)
    $policyOk = ([CloseToTrayHelper.RestartPolicy]::RunTable()).StartsWith('ok=True;')
    $kv = @{}
    foreach ($pair in ($csDiag -split ';')) {
        $parts = $pair -split '=', 2
        if ($parts.Count -eq 2) { $kv[$parts[0]] = $parts[1] }
    }
    $closeOk = (
        $kv['hook_installed'] -eq 'True' -and
        $kv['hook_unhooked'] -eq 'True' -and
        $kv['uia_close_found'] -eq 'True' -and
        $kv['htclose_matched'] -eq 'True' -and
        $kv['single_intercepted'] -eq 'True' -and
        $kv['paired_up_swallowed'] -eq 'True' -and
        $kv['htclose_fallback_intercepted'] -eq 'True' -and
        $kv['client_passed'] -eq 'True' -and
        $kv['occluded_passed'] -eq 'True' -and
        $kv['multi_passed'] -eq 'True' -and
        $kv['disabled_passed'] -eq 'True' -and
        $kv['window_recovery'] -eq 'True'
    )
    $ok = ([bool]($kv['ipc_msg'] -eq 'True') -and [int]$kv['tip_len'] -le 63 -and (Test-Path -LiteralPath $LauncherVbs -PathType Leaf) -and $closeOk -and $policyOk)
    $res = [ordered]@{
        self_test_ok = $ok
        version = $HelperVersion
        mode = $prefs.mode
        auto_start_aside = [bool]$prefs.autoStartAside
        close_to_tray = [bool]$prefs.closeToTray
        auto_restart = [bool]$prefs.autoRestart
        restart_at_gb = [double]$prefs.restartAtGB
        restart_after_hours = [double]$prefs.restartAfterHours
        restart_idle_minutes = [int]$prefs.restartIdleMinutes
        restart_cli_quiet_minutes = [int]$prefs.restartCliQuietMinutes
        language = [string]$prefs.language
        restart_policy_ok = $policyOk
        window_recovery = ($kv['window_recovery'] -eq 'True')
        aside_exe = $ResolvedAsideExe
        aside_exe_found = ([bool]$ResolvedAsideExe -and (Test-Path -LiteralPath $ResolvedAsideExe -PathType Leaf))
        aside_up_found = (Test-Path -LiteralPath $AsideUpScript -PathType Leaf)
        launcher_found = (Test-Path -LiteralPath $LauncherVbs -PathType Leaf)
        icon_extracted = ($kv['icon_ok'] -eq 'True')
        icon_from_exe = ($kv['icon_from_exe'] -eq 'True')
        shell_tray_present = ($kv['shell_tray'] -eq 'True')
        taskbar_ready = ($kv['taskbar_ready'] -eq 'True')
        ipc_msg_registered = ($kv['ipc_msg'] -eq 'True')
        tooltip_max_len = [int]$kv['tip_len']
        apartment_state = [System.Threading.Thread]::CurrentThread.ApartmentState.ToString()
        startup_installed = (Test-OwnStartupShortcut (Get-StartupShortcutPath $StartupDir))
        close_intercept = [ordered]@{
            hook_installed = ($kv['hook_installed'] -eq 'True')
            hook_unhooked = ($kv['hook_unhooked'] -eq 'True')
            uia_close_found = ($kv['uia_close_found'] -eq 'True')
            htclose_matched = ($kv['htclose_matched'] -eq 'True')
            single_intercepted = ($kv['single_intercepted'] -eq 'True')
            paired_up_swallowed = ($kv['paired_up_swallowed'] -eq 'True')
            htclose_fallback_intercepted = ($kv['htclose_fallback_intercepted'] -eq 'True')
            client_passed = ($kv['client_passed'] -eq 'True')
            occluded_passed = ($kv['occluded_passed'] -eq 'True')
            multi_target_verified = ($kv['multi_target_verified'] -eq 'True')
            multi_passed = ($kv['multi_passed'] -eq 'True')
            disabled_passed = ($kv['disabled_passed'] -eq 'True')
        }
    }
    Out-Result $res ("[close-to-tray] self-test ok=$ok mode=$($prefs.mode) close_to_tray=$($prefs.closeToTray) close_ok=$closeOk")
    if ($ok) { exit 0 } else { exit 1 }
}

# Normal resident tray execution: single-instance mutex.
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, [CloseToTrayHelper.AsideIpc]::MutexName, [ref]$createdNew)
if (-not $createdNew) {
    $mutex.Dispose()
    # A helper runs already. Let it show where its icon is, or start the browser if that was asked for. The launcher has
    # no console, so the running helper also tells that options were not used.
    $ignored = @('Mode', 'CloseToTray', 'NoCloseToTray', 'Language', 'AsideExe', 'AsideUpScript', 'PrefsPath', 'StartupDir' |
        Where-Object { $PSBoundParameters.ContainsKey($_) })
    if ($StartAside) { [void][CloseToTrayHelper.AsideIpc]::SendCommand([CloseToTrayHelper.TrayIpcCommand]::StartBrowser) }
    if ($ignored.Count) { [void][CloseToTrayHelper.AsideIpc]::SendCommand([CloseToTrayHelper.TrayIpcCommand]::OptionsNotUsed) }
    elseif (!$StartAside) { [void][CloseToTrayHelper.AsideIpc]::SendCommand([CloseToTrayHelper.TrayIpcCommand]::AlreadyRunning) }
    $line = '[close-to-tray] already running'
    if ($ignored.Count) { $line += '; not applied: -' + ($ignored -join ', -') + '. Use the tray menu, or -Stop and start it again.' }
    Out-Result ([ordered]@{ action = 'already-running'; ignored = $ignored }) $line
    if ($ignored.Count) { exit 3 } else { exit 0 }
}

try {
    [CloseToTrayHelper.NativeMethods]::TryEnablePerMonitorDpi()
    [System.Windows.Forms.Application]::EnableVisualStyles()
    [System.Windows.Forms.Application]::SetCompatibleTextRenderingDefault($false)

    $settings = New-TraySettings (Get-RunPrefs)
    $ctx = New-Object CloseToTrayHelper.AsideTrayContext($settings)
    [System.Windows.Forms.Application]::Run($ctx)
} finally {
    try { $mutex.ReleaseMutex() } catch { }
    $mutex.Dispose()
}
