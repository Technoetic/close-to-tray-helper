#requires -Version 5.1
# A stray word ("-SkillsDir A, B" with a space) must be an error: it would bind to the next free parameter.
[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateNotNullOrEmpty()][string] $AppDir = ([IO.Path]::Combine($env:LOCALAPPDATA, 'CloseToTrayHelper\app')),
    [string[]] $SkillsDir,
    [string] $StartupDir = '',
    [switch] $AppOnly,
    [switch] $SkipSkills,
    [switch] $KeepPrefs,
    [switch] $Force,
    [Parameter(DontShow)][switch] $BundleLibrary
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$manifestName = '.close-to-tray-bundle.json'

function Get-FullPath([string] $Path) {
    if ($Path.Contains('"')) { throw "Not a path: $Path (leave out a backslash before the closing quote)" }
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    if ($full -ne [IO.Path]::GetPathRoot($full)) { $full = $full.TrimEnd('\', '/') }
    # Windows PowerShell expands DOS aliases in $PSScriptRoot. Record the same
    # spelling even when the install destination does not exist yet.
    $prefix = $full
    while ($prefix -and $prefix.Contains('~')) {
        $expanded = [IO.Path]::GetFullPath($prefix)
        if ($expanded -ne $prefix) {
            $full = $expanded + $full.Substring($prefix.Length)
            break
        }
        $prefix = [IO.Path]::GetDirectoryName($prefix)
    }
    return $full
}

function Test-DriveOf([string] $Path) {
    return [IO.Directory]::Exists([IO.Path]::GetPathRoot($Path))
}

# Check managed directories and files, allowing user-level junctions such
# as a .claude dotfiles folder above the StopAt boundary.
function Get-CheckedAttributes([string] $Path, [switch] $Directory, [string] $StopAt = '') {
    $normPath = Get-FullPath $Path
    $normStop = if ($StopAt) { Get-FullPath $StopAt } else { '' }
    if ($normStop -and $normPath.Equals($normStop, [StringComparison]::OrdinalIgnoreCase)) {
        return
    }
    $parent = [IO.Path]::GetDirectoryName($normPath)
    if ($parent -and (-not $normStop -or -not $parent.Equals($normStop, [StringComparison]::OrdinalIgnoreCase))) {
        $null = Get-CheckedAttributes -Path $parent -Directory -StopAt $normStop
    }
    try { $attributes = [IO.File]::GetAttributes($normPath) }
    catch [IO.FileNotFoundException] { return }
    catch [IO.DirectoryNotFoundException] { return }
    if ($attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Linked path requires manual review: $normPath"
    }
    if ([bool]($attributes -band [IO.FileAttributes]::Directory) -ne $Directory.IsPresent) {
        throw "Unexpected file or directory: $normPath"
    }
    return $attributes
}

function Get-Digest([string] $Path, [string] $StopAt = '') {
    if ($null -ne (Get-CheckedAttributes -Path $Path -StopAt $StopAt)) {
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            return Invoke-FileOperation 'read' $Path {
                $fs = [IO.File]::OpenRead($Path)
                try { [BitConverter]::ToString($sha.ComputeHash($fs)).Replace('-', '') } finally { $fs.Dispose() }
            }
        } finally {
            $sha.Dispose()
        }
    }
}

# .NET file errors often name no file at all, or only the temporary one.
function Invoke-FileOperation([string] $Action, [string] $Path, [scriptblock] $Operation) {
    try { & $Operation }
    catch { throw "Cannot $Action ${Path}: $($_.Exception.GetBaseException().Message)" }
}

# What to do about a problem that only the user can solve. Nothing for others.
function Get-Advice([string] $Problem) {
    switch -Regex ($Problem) {
        '^Linked path' {
            return 'That is a link to another place, and nothing is written or removed through a link. Put a real folder there or name another one.'
        }
        '^Unexpected file or directory' {
            return 'There is a file where a folder has to be, or the other way round. Rename it or move it away, then try again.'
        }
        '^Read-only' {
            return 'Clear the Read-only box in the properties of that file, then try again.'
        }
        '-(?:Repair|AppOnly)' { return }
        '^Cannot (?:read|write|create|replace|move|remove) ' {
            return 'If another program has that file open, close the program, then try again.'
        }
        '^(?:Unrecognized install manifest|Missing primary file in manifest|Invalid (?:skill list|skill directory|file or hashes in manifest)): ' {
            return "The list of installed files is damaged. Run install.cmd -Repair -AppDir `"$app`" from an extracted release, then uninstall again."
        }
    }
}

# powershell.exe -File passes 'C:\a,C:\b' as one string. A colon cannot occur
# inside a folder name, so a comma before a drive path always separates.
function Get-SkillTargets([string[]] $Dirs) {
    return @($Dirs | Where-Object { $_ } | ForEach-Object { $_ -split ',\s*(?=[A-Za-z]:[\\/])' } |
        Where-Object { $_ } | ForEach-Object { Join-Path (Get-FullPath $_) 'aside-repl' } | Sort-Object -Unique)
}

function Get-PropertyNames($Object) {
    return @($Object.psobject.Properties | ForEach-Object { $_.Name })
}

# A killed installer can leave its staging file behind. Call this only while
# holding the install mutex, so that no other installer still writes one.
function Remove-StagingFiles([string[]] $Files, [string] $StopAt) {
    foreach ($dir in @($Files | ForEach-Object { [IO.Path]::GetDirectoryName($_) } | Sort-Object -Unique)) {
        $null = Get-CheckedAttributes -Path $dir -Directory -StopAt $StopAt
        if (![IO.Directory]::Exists($dir)) { continue }
        foreach ($file in [IO.Directory]::GetFiles($dir, '.close-to-tray-*.tmp')) {
            if ([IO.Path]::GetFileName($file) -cnotmatch '^\.close-to-tray-[0-9a-f]{32}\.tmp\z') { continue }
            try {
                if ([IO.File]::GetAttributes($file) -band [IO.FileAttributes]::ReparsePoint) { continue }
                [IO.File]::Delete($file)
            } catch {
                Write-Host "Could not remove a leftover temporary file: $file"
            }
        }
    }
}

# The installer dot-sources this file so the same allowlist, owner and IPC
# checks are available both in the package and in the installed uninstaller.
$appFiles = @('close-to-tray.ps1', 'close-to-tray-launch.vbs', 'uninstall.ps1', 'uninstall.cmd', 'LICENSE')
$skillFiles = @('SKILL.md', 'scripts\run_repl.py', 'examples\readme-title.js')

function Read-BundleState($Text, $Manifest, $Kind, $Owner) {
    $state = $null
    try { $state = ConvertFrom-Json -InputObject $Text } catch { Write-Verbose "Invalid JSON: $Manifest" }
    $names = if ($state -is [pscustomobject]) { Get-PropertyNames $state } else { @() }
    $legacy = 'format' -in $names -and $state.format -ceq "close-to-tray-helper/$Kind/1"
    $fields = if ($legacy) { 'format', 'files' } else { 'format', 'appDir', 'skillTargets', 'files' }
    if (@($names).Count -ne $fields.Count -or @($fields | Where-Object { $_ -notin $names }).Count -or
        ($state.format -cne "close-to-tray-helper/$Kind/2" -and !$legacy) -or
        $state.files -isnot [pscustomobject]) {
        throw "Unrecognized install manifest: $Manifest"
    }
    if (!$legacy) {
        $Owner = Get-FullPath $Owner
        if ($state.appDir -isnot [string] -or $state.appDir -ne $Owner) {
            throw "Manifest belongs to a different installation: $Manifest. Use -AppOnly to leave other skills alone."
        }
        if ($state.skillTargets -isnot [array] -or ($Kind -ne 'app' -and $state.skillTargets.Count)) {
            throw "Invalid skill list: $Manifest"
        }
        foreach ($dir in $state.skillTargets) {
            # Get-FullPath needs the drive, and a recorded drive can be gone.
            if ($dir -isnot [string] -or $dir -notmatch '^[a-z]:\\(?:.+\\)?aside-repl$' -or
                $dir -ne $(if (Test-DriveOf $dir) { Get-FullPath $dir } else { [IO.Path]::GetFullPath($dir) }) -or
                $dir -eq $Owner) {
                throw "Invalid skill directory: $Manifest"
            }
        }
    }
    $allowed = if ($Kind -eq 'app') { $appFiles } else { $skillFiles }
    if ($allowed[0] -notin (Get-PropertyNames $state.files)) {
        throw "Missing primary file in manifest: $Manifest"
    }
    foreach ($prop in $state.files.psobject.Properties) {
        $known = @($prop.Value)
        if ($prop.Name -notin $allowed -or $known.Count -lt 1 -or $known.Count -gt 2 -or
            @($known | Where-Object { $_ -isnot [string] -or $_ -notmatch '^[0-9A-Fa-f]{64}$' }).Count) {
            throw "Invalid file or hashes in manifest: $Manifest"
        }
    }
    if ($legacy) { $state | Add-Member -NotePropertyName skillTargets -NotePropertyValue @() }
    return $state
}

# An empty folder can still be the working directory of another program: of a
# terminal, or for a moment of the helper that just ended. That is no reason to
# stop, because the files are gone already and the rest has to be removed, too.
function Remove-EmptyDir([string] $Dir) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ([IO.Directory]::Exists($Dir)) {
        try {
            Remove-Item -LiteralPath $Dir -Force -ErrorAction Stop
            return $true
        } catch {
            if ($timer.Elapsed.TotalSeconds -ge 3) {
                Write-Host "Left an empty folder that another program is using. Delete it later: $Dir"
                return $false
            }
        }
        Start-Sleep -Milliseconds 100
    }
    return $true
}

function Remove-EmptyDirsUpTo([string] $Dir, [string] $StopAt) {
    $cur = Get-FullPath $Dir
    $stop = Get-FullPath $StopAt
    while ($cur -and -not $cur.Equals($stop, [StringComparison]::OrdinalIgnoreCase)) {
        if (-not (Test-Path -LiteralPath $cur -PathType Container)) { break }
        $items = @(Get-ChildItem -LiteralPath $cur -Force)
        if ($items.Count -gt 0) { break }
        if (!(Remove-EmptyDir $cur)) { break }
        $cur = [IO.Path]::GetDirectoryName($cur)
    }
}

function New-UninstallPlan($Kind, $TargetDir) {
    $stopAt = [IO.Path]::GetDirectoryName($TargetDir)
    if (-not (Test-Path -LiteralPath $TargetDir -PathType Container)) {
        return $null
    }
    $null = Get-CheckedAttributes -Path $TargetDir -Directory -StopAt $stopAt
    $manifest = Join-Path $TargetDir $manifestName
    $manifestHash = Get-Digest $manifest $stopAt
    if (-not $manifestHash) {
        return $null
    }
    $state = Read-BundleState ([IO.File]::ReadAllText($manifest)) $manifest $Kind $app
    $toDelete = @()
    foreach ($prop in $state.files.psobject.Properties) {
        $name = $prop.Name
        $known = @($prop.Value)
        $filePath = Join-Path $TargetDir $name
        $curHash = Get-Digest $filePath $stopAt
        if ($curHash -and !$Force -and $curHash -notin $known) {
            throw "Locally edited file requires manual review (re-run with -Force to remove): $filePath"
        }
        $toDelete += [pscustomobject]@{ Path = $filePath; Hash = $curHash }
    }
    return [pscustomobject]@{
        State = $state
        ManifestHash = $manifestHash
        Kind = $Kind
        TargetDir = $TargetDir
        StopAt = $stopAt
        Manifest = $manifest
        Files = $toDelete
    }
}

function Assert-FileSnapshot($Path, $Digest, $StopAt) {
    if ((Get-Digest $Path $StopAt) -ne $Digest) { throw "File changed during uninstallation: $Path" }
}

function Assert-UninstallPlan($Plan) {
    Assert-FileSnapshot $Plan.Manifest $Plan.ManifestHash $Plan.StopAt
    foreach ($f in $Plan.Files) { Assert-FileSnapshot $f.Path $f.Hash $Plan.StopAt }
}

function Invoke-UninstallPlan($Plan) {
    Assert-UninstallPlan $Plan
    Remove-StagingFiles @($Plan.Manifest; $Plan.Files | ForEach-Object { $_.Path }) $Plan.StopAt
    foreach ($f in $Plan.Files) {
        if ($f.Hash) {
            Assert-FileSnapshot $f.Path $f.Hash $Plan.StopAt
            Invoke-FileOperation 'remove' $f.Path { Remove-Item -LiteralPath $f.Path -Force }
        }
        Remove-EmptyDirsUpTo ([IO.Path]::GetDirectoryName($f.Path)) $Plan.TargetDir
    }
    Assert-FileSnapshot $Plan.Manifest $Plan.ManifestHash $Plan.StopAt
    Invoke-FileOperation 'remove' $Plan.Manifest { Remove-Item -LiteralPath $Plan.Manifest -Force }
    Remove-EmptyDirsUpTo $Plan.TargetDir $Plan.StopAt
}

function Test-HelperRunning {
    $m = $null
    try {
        if ([Threading.Mutex]::TryOpenExisting('Local\Close-To-Tray-Helper', [ref]$m)) {
            return $true
        }
        return $false
    } finally {
        if ($m) { $m.Dispose() }
    }
}

function Test-BundleFile([string]$Candidate, [string]$Expected) {
    if ($Candidate -eq $Expected) { return $true }
    # Older launchers can pass an absolute 8.3 path. Never resolve a relative
    # command line against the installer's own working directory.
    return ($Candidate -match '^[a-z]:\\' -and $Candidate.Contains('~') -and
            [IO.Path]::GetFullPath($Candidate) -eq $Expected)
}

# One look at the listener window. Returns nothing while there is no window or
# its owner cannot be read yet, and refuses an owner it cannot identify.
function Get-HelperListener([string] $AppPath) {
    if (-not ('BundleNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class BundleNative {
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    public static extern uint RegisterWindowMessage(string name);
    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [StructLayout(LayoutKind.Sequential, Pack=4)]
    struct FileInfoById {
        public uint Attributes; public long Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle file, out FileInfoById info);
    // The same file can be named through a junction or a substituted drive.
    public static bool IsSameFile(string first, string second) {
        try {
            FileShare share = FileShare.ReadWrite | FileShare.Delete;
            using (var a = new FileStream(first, FileMode.Open, FileAccess.Read, share))
            using (var b = new FileStream(second, FileMode.Open, FileAccess.Read, share)) {
                FileInfoById x, y;
                return GetFileInformationByHandle(a.SafeFileHandle, out x) &&
                    GetFileInformationByHandle(b.SafeFileHandle, out y) &&
                    x.Volume == y.Volume && x.IndexHigh == y.IndexHigh && x.IndexLow == y.IndexLow;
            }
        } catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }
}
'@
    }
    # PowerShell passes $null to a string parameter as '', which matches no class.
    $hwnd = [BundleNative]::FindWindow([NullString]::Value, 'CloseToTrayHelperIpcListener')
    if ($hwnd -eq [IntPtr]::Zero) { return }
    [uint32]$ownerId = 0
    $null = [BundleNative]::GetWindowThreadProcessId($hwnd, [ref]$ownerId)
    if (!$ownerId) { return }
    $process = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $ownerId" -ErrorAction Stop
    if (!$process -or !$process.CommandLine) { return }
    # Both old and new launchers use an absolute -File path. Refuse ambiguous
    # invocations (e.g. -Command) and other programs.
    $refusal = 'Cannot verify the running helper belongs to this installation. Exit it manually before retrying.'
    if ($process.Name -notin 'powershell.exe','pwsh.exe' -or
        $process.CommandLine -notmatch '^(?:"[^"]+"|\S+)\s+(?:(?:-NoProfile|-STA|-NoLogo|-NonInteractive|-ExecutionPolicy\s+\w+|-WindowStyle\s+\w+)\s+)*-File\s+(?:"(?<file>[^"]+)"|(?<file>\S+))(?:\s|$)') {
        throw $refusal
    }
    # Never resolve a relative path against the installer's own directory.
    $named = $Matches.file
    if ($named -notmatch '^(?:[a-z]:[\\/]|\\\\[^\\/?.]).*\.ps1$') { throw $refusal }
    try { $named = [IO.Path]::GetFullPath($named) } catch { throw $refusal }
    $script = [IO.Path]::GetFullPath((Join-Path $AppPath 'close-to-tray.ps1'))
    [uint32]$currentId = 0
    $null = [BundleNative]::GetWindowThreadProcessId($hwnd, [ref]$currentId)
    if ($currentId -ne $ownerId) { return }
    return [pscustomobject]@{
        Window = $hwnd
        Script = $named
        IsOwn = $named -eq $script -or [BundleNative]::IsSameFile($named, $script)
    }
}

# A helper that is just starting or just ending holds the mutex without a
# listener window. Returns nothing when no helper runs.
function Get-RunningHelper([string] $AppPath, [double] $WaitSeconds = 5) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (Test-HelperRunning) {
        $listener = Get-HelperListener $AppPath
        if ($listener) { return $listener }
        if ($timer.Elapsed.TotalSeconds -ge $WaitSeconds) {
            throw 'Cannot verify the running helper window. Exit it manually before retrying.'
        }
        Start-Sleep -Milliseconds 100
    }
}

function Stop-BundleHelper($Listener, [int] $TimeoutSeconds = 190) {
    if (!$Listener.IsOwn) { throw "The running helper belongs to another folder: $($Listener.Script)" }
    $message = [BundleNative]::RegisterWindowMessage('CloseToTrayHelper_Command_v1')
    if (!$message -or ![BundleNative]::PostMessage($Listener.Window, $message, [IntPtr]1, [IntPtr]::Zero)) {
        throw 'Cannot signal the running helper. Exit it manually before retrying.'
    }
    # Browser recovery may delay a graceful exit. Never force termination.
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (Test-HelperRunning) {
        if ($timer.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
            throw "Helper did not exit within $TimeoutSeconds s. No files changed. Retry after it exits."
        }
        Start-Sleep -Milliseconds 150
    }
    Write-Host 'Stopped running Close to Tray Helper.'
}

function Get-ManagedShortcut($Path, $AppPath) {
    $parent = [IO.Path]::GetDirectoryName($Path)
    $digest = Get-Digest $Path $parent
    if (!$digest) { return }
    $shell = New-Object -ComObject WScript.Shell
    $link = $null
    try {
        $link = $shell.CreateShortcut($Path)
        $launcher = Join-Path $AppPath 'close-to-tray-launch.vbs'
        if ($link.TargetPath -eq (Join-Path $env:SystemRoot 'System32\wscript.exe') -and
            $link.Arguments -match '^//B //Nologo "([^"]+)"\z' -and
            (Test-BundleFile $Matches[1] $launcher)) {
            return $digest
        }
    } catch {
        Write-Verbose "Could not read Startup shortcut: $Path"
    } finally {
        if ($link) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($link) }
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
    Write-Host "Preserved unrecognized or unrelated Startup shortcut: $Path"
}

# Library mode for install.ps1. Never run an uninstall when dot-sourced.
if ($BundleLibrary -or $MyInvocation.InvocationName -eq '.') { return }

# A PowerShell 7 parent can leave module paths that this edition cannot load.
# Use only the built-in modules here and give the caller its value back.
$callerModulePath = $env:PSModulePath
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
$mutex = $null
$locked = $false
try {
    $mutex = [Threading.Mutex]::new($false, 'Local\CloseToTrayHelper.Bundle.Install')
    try { $locked = $mutex.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Another bundle installation or uninstallation is already running.' }

    # An installed copy must never fall back to removing the default app,
    # even when its own manifest has gone missing.
    if (!$PSBoundParameters.ContainsKey('AppDir') -and
        ((Test-Path -LiteralPath (Join-Path $PSScriptRoot $manifestName)) -or
         !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'install.ps1') -PathType Leaf))) {
        $AppDir = $PSScriptRoot
    }
    $app = Get-FullPath $AppDir
    $appPlan = New-UninstallPlan 'app' $app
    if (!$appPlan) {
        # LICENSE and uninstall.* are common names, so they prove nothing
        # unless this very script is the installed copy.
        if ($app -eq (Get-FullPath $PSScriptRoot) -or
            @($appFiles[0, 1] | Where-Object { Test-Path -LiteralPath (Join-Path $app $_) -PathType Leaf }).Count) {
            throw ("The install manifest is missing, so nothing was removed from $app. " +
                   "Run install.cmd -Repair -AppDir `"$app`" from an extracted release, then uninstall again.")
        }
        Write-Host 'No managed Close to Tray Helper installation found.'
        return
    }
    $parentRoot = [IO.Path]::GetDirectoryName($app)
    $isDefaultAppRoot = $app -eq (Get-FullPath (Join-Path $env:LOCALAPPDATA 'CloseToTrayHelper\app'))
    $legacyApp = $appPlan.State.format -ceq 'close-to-tray-helper/app/1'
    $plans = @()
    if (!$AppOnly -and !$SkipSkills) {
        # v1 had no owner or target list. Only infer the old default hosts
        # for the default app. Legacy custom installs require -SkillsDir.
        if ($legacyApp -and $isDefaultAppRoot -and !$SkillsDir) {
            $codex = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.agents' }
            $claude = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $env:USERPROFILE '.claude' }
            $SkillsDir = @(
                (Join-Path $codex 'skills')
                (Join-Path $claude 'skills')
                (Join-Path $env:USERPROFILE '.gemini\config\skills')
            )
        }
        $targets = $appPlan.State.skillTargets
        if ($SkillsDir) {
            $targets = Get-SkillTargets $SkillsDir
        }
        foreach ($target in $targets) {
            if (!$legacyApp -and $target -notin $appPlan.State.skillTargets) {
                throw ("Skill directory is not registered to this installation: $target. If a version before v0.4.0 " +
                       "installed it, run install.cmd -SkillsDir `"$([IO.Path]::GetDirectoryName($target))`" from an " +
                       'extracted release once, then uninstall again.')
            }
            try { $sp = New-UninstallPlan 'aside-repl' $target }
            catch {
                $problem = $_.Exception.GetBaseException().Message.TrimEnd('.')
                if ($problem -notmatch '-AppOnly') { $problem += '. Pass -AppOnly to leave the skills in place' }
                throw "$problem."
            }
            if ($sp) {
                if (!$legacyApp -and $sp.State.format -ceq 'close-to-tray-helper/aside-repl/1') {
                    throw "Skill ownership unknown. Use -AppOnly to leave it in place: $target"
                }
                $plans += $sp
            } elseif (!(Test-DriveOf $target)) {
                Write-Host "Left a recorded skill folder on a missing drive alone: $target"
            }
        }
    }
    $plans += $appPlan

    # Resolve all relative inputs before releasing our working-directory handle.
    $startupTarget = if ($StartupDir) { Get-FullPath $StartupDir } else { [Environment]::GetFolderPath('Startup') }
    $shortcutHash = $null
    if ($startupTarget) {
        $shortcut = Join-Path $startupTarget 'Close To Tray Helper.lnk'
        $shortcutHash = Get-ManagedShortcut $shortcut $app
    }
    $curDir = Get-FullPath ([Environment]::CurrentDirectory)
    $inApp = $curDir.Equals($app, [StringComparison]::OrdinalIgnoreCase) -or $curDir.StartsWith(($app + '\'), [StringComparison]::OrdinalIgnoreCase)
    $inDefaultRoot = $isDefaultAppRoot -and ($curDir.Equals($parentRoot, [StringComparison]::OrdinalIgnoreCase) -or $curDir.StartsWith(($parentRoot + '\'), [StringComparison]::OrdinalIgnoreCase))
    if ($inApp -or $inDefaultRoot) {
        $safeDir = if ($env:TEMP -and (Test-Path -LiteralPath $env:TEMP -PathType Container)) { $env:TEMP } else { [IO.Path]::GetPathRoot($app) }
        [Environment]::CurrentDirectory = $safeDir
        Set-Location -LiteralPath $safeDir
    }

    $helper = Get-RunningHelper $app
    if ($helper -and $helper.IsOwn) {
        Stop-BundleHelper $helper
        $helper = $null
    } elseif ($helper) {
        Write-Host "Left the helper that runs from another folder alone: $($helper.Script)"
    }
    # A recovery operation may have left this preflight waiting for minutes.
    # Even -Force authorizes only the bytes reviewed before that wait.
    foreach ($plan in $plans) { Assert-UninstallPlan $plan }
    if ($shortcutHash) {
        Assert-FileSnapshot $shortcut $shortcutHash $startupTarget
        Invoke-FileOperation 'remove' $shortcut { Remove-Item -LiteralPath $shortcut -Force }
        Write-Host "Removed Startup shortcut: $shortcut"
    }

    foreach ($plan in $plans) {
        Invoke-UninstallPlan $plan
        Write-Host ("Removed {0}: {1}" -f $plan.Kind, $plan.TargetDir)
    }

    if ($appPlan -and $isDefaultAppRoot) {
        $prefsFile = Join-Path $parentRoot 'prefs.json'
        # The helper writes .new before it replaces the file, and keeps a file that it could not read as .bad.
        foreach ($file in $prefsFile, "$prefsFile.new", "$prefsFile.bad") {
            if ($KeepPrefs.IsPresent -or !(Test-Path -LiteralPath $file -PathType Leaf)) { continue }
            if ($helper) {
                # Every copy of the helper reads the same preferences.
                Write-Host "Kept preferences for the running helper: $file"
            } else {
                Invoke-FileOperation 'remove' $file { Remove-Item -LiteralPath $file -Force }
                Write-Host "Removed preferences: $file"
            }
        }
        if (!$helper) { Remove-StagingFiles $prefsFile $parentRoot }
        if (Test-Path -LiteralPath $parentRoot -PathType Container) {
            $rem = @(Get-ChildItem -LiteralPath $parentRoot -Force)
            if ($rem.Count -eq 0) { $null = Remove-EmptyDir $parentRoot }
            foreach ($old in $rem) {
                if ($old.Name -like 'app-backup-*') { Write-Host "Left the old files that install.cmd -Repair moved aside: $($old.FullName)" }
            }
        }
    }

    Write-Host 'Uninstall complete.'
} catch {
    [Console]::Error.WriteLine("Uninstallation failed: " + $_.Exception.Message)
    $advice = Get-Advice $_.Exception.Message
    if ($advice) { [Console]::Error.WriteLine($advice) }
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
    $env:PSModulePath = $callerModulePath
}
exit 0
