#requires -Version 5.1
# A stray word ("-SkillsDir A, B" with a space) must be an error: it would bind to the next free parameter.
[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateNotNullOrEmpty()][string] $AppDir = ([IO.Path]::Combine($env:LOCALAPPDATA, 'CloseToTrayHelper\app')),
    [ValidateNotNullOrEmpty()][string[]] $SkillsDir,
    [switch] $AppOnly,
    [switch] $SkipSkills,
    [switch] $AllHosts,
    [switch] $Restart,
    [switch] $Repair
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# A PowerShell 7 parent can leave module paths that this edition cannot load.
# Use only the built-in modules here and give the caller its value back.
$callerModulePath = $env:PSModulePath
$env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
# A mixed package containing a legacy uninstaller must fail parameter
# binding before it can execute any code.
try {
    . (Join-Path $PSScriptRoot 'uninstall.ps1') -BundleLibrary -AppDir $AppDir -SkillsDir $SkillsDir -AppOnly:$AppOnly -SkipSkills:$SkipSkills
} catch {
    $env:PSModulePath = $callerModulePath
    throw
}

function Get-StateText($Kind, $Files, $Targets) {
    return ([ordered]@{
        format = "close-to-tray-helper/$Kind/2"
        appDir = $app
        skillTargets = @($Targets)
        files = $Files
    } | ConvertTo-Json -Depth 4)
}

# Publish a complete sibling file by rename. An existing copy is replaced only
# when its bytes still match the snapshot taken at preflight.
function Publish-File($Path, $Before, $Source, $After, $Contents, $StopAt) {
    $parent = [IO.Path]::GetDirectoryName($Path)
    $null = Get-CheckedAttributes -Path $parent -Directory -StopAt $StopAt
    $null = [IO.Directory]::CreateDirectory($parent)
    $temp = Join-Path $parent ('.close-to-tray-' + [guid]::NewGuid().ToString('N') + '.tmp')
    $stream = Invoke-FileOperation 'write' $Path {
        [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    }
    try {
        try {
            if ($Source) {
                $inputStream = [IO.File]::OpenRead($Source)
                try { $inputStream.CopyTo($stream) } finally { $inputStream.Dispose() }
            } else {
                $bytes = [Text.Encoding]::UTF8.GetBytes($Contents)
                $stream.Write($bytes, 0, $bytes.Length)
            }
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        if ($Source -and (Get-Digest $temp $StopAt) -ne $After) { throw "Source changed: $Source" }
        if ((Get-Digest $Path $StopAt) -ne $Before) { throw "File changed during installation: $Path" }
        if ($Before) {
            Invoke-FileOperation 'replace' $Path { [IO.File]::Replace($temp, $Path, [NullString]::Value) }
        } else {
            Invoke-FileOperation 'create' $Path { [IO.File]::Move($temp, $Path) }
        }
    } finally {
        # Never hide the first error. The next run removes a file left here.
        try { [IO.File]::Delete($temp) } catch { Write-Verbose "Left behind: $temp" }
    }
}

# Read what an earlier run recorded in a directory. A manifest that cannot be
# accepted is reported in Problem, so that each caller can decide.
function Read-Installation($Kind, $TargetDir) {
    $stopAt = [IO.Path]::GetDirectoryName($TargetDir)
    $null = Get-CheckedAttributes -Path $TargetDir -Directory -StopAt $stopAt
    $manifest = Join-Path $TargetDir $manifestName
    $found = [pscustomobject]@{
        Dir = $TargetDir; Kind = $Kind; StopAt = $stopAt; Manifest = $manifest
        Hash = Get-Digest $manifest $stopAt; Text = $null; State = $null; Problem = $null
    }
    if ($found.Hash) {
        $found.Text = [IO.File]::ReadAllText($manifest)
        try { $found.State = Read-BundleState $found.Text $manifest $Kind $app }
        catch { $found.Problem = $_.Exception.Message }
    }
    return $found
}

# A plan writes nothing. Conflict names a file that is not ours to replace.
# With -MoveExisting such files are planned to go to a backup folder instead.
function New-InstallPlan($Found, $SourceDir, $Names, $Record, [switch] $MoveExisting) {
    $conflict = $null
    $files = @()
    $pending = [ordered]@{}
    $final = [ordered]@{}
    foreach ($name in $Names) {
        $source = Join-Path $SourceDir $name
        $target = Join-Path $Found.Dir $name
        $after = Get-Digest $source $SourceDir
        if (!$after) { throw "Missing bundle file: $source" }
        $before = Get-Digest $target $Found.StopAt
        $pending[$name] = @($after)
        $final[$name] = @($after)
        if ($before -and !$MoveExisting) {
            $known = @()
            if ($Found.State -and $name -in (Get-PropertyNames $Found.State.files)) {
                $known = @($Found.State.files.$name)
            }
            if ($before -notin $known) {
                if (!$conflict) { $conflict = $target }
            } elseif ($before -ne $after) {
                if ([IO.File]::GetAttributes($target) -band [IO.FileAttributes]::ReadOnly) {
                    throw "Read-only file requires manual review: $target"
                }
                $pending[$name] += $before
            }
        }
        $files += [pscustomobject]@{ Name = $name; Path = $target; Before = $before; Source = $source; After = $after }
    }
    $pendingText = Get-StateText $Found.Kind $pending $Record
    $finalText = Get-StateText $Found.Kind $final $Record
    $null = Read-BundleState $finalText $Found.Manifest $Found.Kind $app
    if ($Found.Hash -and !$MoveExisting -and ($Found.Text -cne $pendingText -or $Found.Text -cne $finalText) -and
        ([IO.File]::GetAttributes($Found.Manifest) -band [IO.FileAttributes]::ReadOnly)) {
        throw "Read-only install manifest requires manual review: $($Found.Manifest)"
    }
    return [pscustomobject]@{
        Dir = $Found.Dir; Manifest = $Found.Manifest; ManifestHash = $Found.Hash; Old = $Found.Text
        StopAt = $Found.StopAt; Files = $files; Pending = $pendingText; Final = $finalText
        Conflict = $conflict; MoveExisting = $MoveExisting.IsPresent
    }
}

function Assert-InstallPlan($Plan) {
    if ((Get-Digest $Plan.Manifest $Plan.StopAt) -ne $Plan.ManifestHash) {
        throw "Manifest changed during installation: $($Plan.Manifest)"
    }
    foreach ($file in $Plan.Files) {
        if ((Get-Digest $file.Path $Plan.StopAt) -ne $file.Before) {
            throw "File changed during installation: $($file.Path)"
        }
    }
}

# Rename the reviewed files into a new sibling folder. Nothing is deleted, and
# a failed rename puts the earlier ones back.
function Move-ExistingFiles($Plan) {
    $paths = @(@($Plan.Files) | Where-Object { $_.Before } | ForEach-Object { $_.Path })
    if ($Plan.ManifestHash) { $paths += $Plan.Manifest }
    if ($paths.Count) {
        $stamp = [DateTime]::Now.ToString('yyyyMMdd-HHmmss', [Globalization.CultureInfo]::InvariantCulture)
        $backup = '{0}-backup-{1}' -f $Plan.Dir, $stamp
        if ([IO.Directory]::Exists($backup) -or [IO.File]::Exists($backup)) { throw "Backup folder already exists: $backup" }
        $null = [IO.Directory]::CreateDirectory($backup)
        $moved = @()
        try {
            foreach ($path in $paths) {
                $copy = Join-Path $backup ([IO.Path]::GetFileName($path))
                Invoke-FileOperation 'move' $path { [IO.File]::Move($path, $copy) }
                $moved += [pscustomobject]@{ From = $path; To = $copy }
            }
        } catch {
            foreach ($item in $moved) {
                try { [IO.File]::Move($item.To, $item.From) } catch { Write-Host "Not moved back: $($item.To)" }
            }
            Remove-EmptyDirsUpTo $backup $Plan.StopAt
            throw
        }
        Write-Host "Moved the existing files to: $backup"
        Write-Host 'If you installed skills with -SkillsDir, pass it again: the old list of folders is not used.'
    }
    $Plan.ManifestHash = $null
    $Plan.Old = $null
    foreach ($file in $Plan.Files) { $file.Before = $null }
}

function Install-Plan($Plan) {
    # Both the old and new hash are valid while an update is in progress.
    # After interruption, the next run can finish or apply a newer bundle.
    Remove-StagingFiles @($Plan.Manifest; $Plan.Files | ForEach-Object { $_.Path }) $Plan.StopAt
    $hash = $Plan.ManifestHash
    if ($Plan.Old -cne $Plan.Pending) {
        Publish-File $Plan.Manifest $hash $null $null $Plan.Pending $Plan.StopAt
        $hash = Get-Digest $Plan.Manifest $Plan.StopAt
    }
    foreach ($copy in @($Plan.Files | Where-Object { $_.Before -ne $_.After })) {
        Publish-File $copy.Path $copy.Before $copy.Source $copy.After $null $Plan.StopAt
    }
    if ($Plan.Pending -cne $Plan.Final) {
        Publish-File $Plan.Manifest $hash $null $null $Plan.Final $Plan.StopAt
    }
}

# Set autoRestart in a JSON object and keep every other key, value and number
# as written. ConvertTo-Json would rewrite numbers and cut deep values.
function Add-AutoRestart([string] $Json) {
    Add-Type -AssemblyName System.Runtime.Serialization, System.Xml
    $utf8 = [Text.UTF8Encoding]::new($false)
    $document = [Xml.XmlDocument]::new()
    $document.PreserveWhitespace = $true
    $reader = [Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonReader(
        $utf8.GetBytes($Json), [Xml.XmlDictionaryReaderQuotas]::Max)
    try { $document.Load($reader) } finally { $reader.Dispose() }
    $root = $document.DocumentElement
    $setting = $document.CreateElement('autoRestart')
    $setting.SetAttribute('type', 'boolean')
    $setting.InnerText = 'true'
    $old = @($root.ChildNodes | Where-Object { $_.LocalName -eq 'autoRestart' })
    # For a repeated key the last value counts, so remove every old one.
    foreach ($node in $old) { $null = $root.RemoveChild($node) }
    $null = $root.AppendChild($setting)
    $stream = [IO.MemoryStream]::new()
    $writer = [Runtime.Serialization.Json.JsonReaderWriterFactory]::CreateJsonWriter($stream, $utf8, $false)
    try { $document.WriteTo($writer) } finally { $writer.Dispose() }
    return $utf8.GetString($stream.ToArray())
}

# Automatic restart was on by default from v0.3.0 to v0.4.x and is off since
# v0.5.0. Someone who relied on the old default keeps it as a stored choice.
function Save-OldRestartDefault($Plan) {
    $script = $Plan.Files | Where-Object { $_.Name -eq 'close-to-tray.ps1' }
    # A list without its script: a virus scanner, for example, took the file away.
    $unknown = !$script.Before -and $Plan.Old
    if (!$unknown -and (!$script.Before -or $script.Before -eq $script.After -or
        [IO.File]::ReadAllText($script.Path) -cnotmatch '(?m)^\s*autoRestart = \$true\s*$')) { return }

    $prefs = [IO.Path]::Combine($env:LOCALAPPDATA, 'CloseToTrayHelper\prefs.json')
    $folder = [IO.Path]::GetDirectoryName($prefs)
    $json = '{"autoRestart":true}'
    $before = $null
    $attributes = $null
    try { $attributes = [IO.File]::GetAttributes($prefs) }
    catch [IO.FileNotFoundException] { Write-Verbose 'No preferences yet.' }
    catch [IO.DirectoryNotFoundException] { Write-Verbose 'No preferences yet.' }
    if ($null -ne $attributes) {
        $json = $null
        if (!($attributes -band ([IO.FileAttributes]::Directory -bor [IO.FileAttributes]::ReparsePoint))) {
            $before = Get-Digest $prefs $folder
            $text = [IO.File]::ReadAllText($prefs)
            try {
                # The helper reads its preferences with ConvertFrom-Json, too.
                $current = ConvertFrom-Json -InputObject $text
                if ($current -is [pscustomobject]) {
                    if ('autoRestart' -in (Get-PropertyNames $current) -and $current.autoRestart -is [bool]) { return }
                    $json = Add-AutoRestart $text
                }
            } catch { $json = $null }
        }
        if (!$json) {
            Write-Host "Automatic restart is now off by default; left the unreadable preferences alone: $prefs"
            return
        }
    }
    if ($unknown) {
        Write-Host 'Automatic restart is off now: the old close-to-tray.ps1 is missing, so nothing shows whether it was on. You can switch it on in the tray menu.'
        return
    }
    Remove-StagingFiles $prefs $folder
    Publish-File $prefs $before $null $null $json $folder
    Write-Host "Kept automatic restart on for this existing installation: $prefs"
}

function Resolve-DefaultSkillDirs([bool] $IncludeAll) {
    $dirs = @()
    $codexHome = $env:CODEX_HOME
    $codexDefault = Join-Path $env:USERPROFILE '.agents'
    $codexAlt = Join-Path $env:USERPROFILE '.codex'
    if ($IncludeAll -or $codexHome -or (Test-Path -LiteralPath $codexDefault) -or (Test-Path -LiteralPath $codexAlt)) {
        $root = if ($codexHome) { $codexHome } else { $codexDefault }
        $dirs += (Join-Path $root 'skills')
    }

    $claudeHome = $env:CLAUDE_CONFIG_DIR
    $claudeDefault = Join-Path $env:USERPROFILE '.claude'
    if ($IncludeAll -or $claudeHome -or (Test-Path -LiteralPath $claudeDefault)) {
        $root = if ($claudeHome) { $claudeHome } else { $claudeDefault }
        $dirs += (Join-Path $root 'skills')
    }

    $geminiRoot = Join-Path $env:USERPROFILE '.gemini'
    if ($IncludeAll -or (Test-Path -LiteralPath $geminiRoot)) {
        $dirs += (Join-Path $geminiRoot 'config\skills')
    }
    return $dirs
}

$mutex = $null
$locked = $false
$stopped = $false
try {
    $mutex = [Threading.Mutex]::new($false, 'Local\CloseToTrayHelper.Bundle.Install')
    try { $locked = $mutex.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Another bundle installation is already running.' }

    $skipSkillInstall = $AppOnly.IsPresent -or $SkipSkills.IsPresent
    $explicit = !$skipSkillInstall -and [bool]$SkillsDir
    $skillTargets = @()
    if ($explicit) {
        $skillTargets = @(Get-SkillTargets $SkillsDir)
    } elseif (!$skipSkillInstall) {
        $skillTargets = @(Get-SkillTargets @(Resolve-DefaultSkillDirs -IncludeAll:$AllHosts.IsPresent))
    }

    $app = Get-FullPath $AppDir
    if ($app -in $skillTargets) { throw "The application and skill cannot share a directory: $app" }
    if ($app -eq (Get-FullPath $PSScriptRoot)) {
        throw "The extracted release cannot be the application folder. Leave out -AppDir or name another folder: $app"
    }

    $installed = Read-Installation 'app' $app
    $repairHint = ' Pass -Repair to move the existing files to a backup folder first.'
    if ($installed.Problem -and !$Repair) { throw ($installed.Problem + '.' + $repairHint) }
    $recorded = @(if ($installed.State) { $installed.State.skillTargets })
    $record = @($recorded)
    $notes = @()
    $skillPlans = @()
    if ($skipSkillInstall -and $installed.State -and $installed.State.format -clike '*/1') {
        # The list of that version names no skills, and the new one is only right about skills that this run installs.
        try {
            $old = @(Get-SkillTargets @(Resolve-DefaultSkillDirs $true) | Where-Object {
                try { (Read-Installation 'aside-repl' $_).State } catch { $false }   # no list, or one of another installation
            })
            if ($old.Count) {
                $notes += "The uninstaller will leave these skills of the older version behind unless you run install.cmd once without -AppOnly: $($old -join ', ')"
            }
        } catch { Write-Verbose "Did not look for older skills: $($_.Exception.Message)" }
    }
    if (!$skipSkillInstall) {
        $candidates = @($skillTargets)
        if (!$explicit) { $candidates += @($recorded | Where-Object { $_ -notin $skillTargets }) }
        $skillSource = Join-Path $PSScriptRoot '.agents\skills\aside-repl'
        # An incomplete release must stop here and not look like a bad target.
        foreach ($name in @(if ($candidates.Count) { $skillFiles })) {
            if (!(Get-Digest (Join-Path $skillSource $name) $skillSource)) {
                throw "Missing bundle file: $(Join-Path $skillSource $name)"
            }
        }
        foreach ($target in $candidates) {
            # Nobody asked for a folder that only the record names, so its state
            # must not block the update of the helper.
            $recordOnly = $target -notin $skillTargets
            $skill = $null
            $plan = $null
            $lost = if ($recordOnly -and !(Test-DriveOf $target)) { 'its drive is missing' } else { '' }
            try {
                if ($target -notmatch '^[A-Za-z]:\\') { throw "A skill folder has to be on a drive with a letter: $target" }
                if (!$lost) { $skill = Read-Installation 'aside-repl' $target }
                if ($skill -and $recordOnly -and !$skill.State) {
                    $lost = if ($skill.Problem) { 'its manifest is not from this installation' }
                            elseif ([IO.Directory]::Exists($target)) { 'its manifest is gone' }
                            else { 'the folder is gone' }
                }
                if (!$lost) {
                    if ($skill.Problem) { throw $skill.Problem }
                    $plan = New-InstallPlan $skill $skillSource $skillFiles @()
                }
            } catch {
                $problem = $_.Exception.GetBaseException().Message.TrimEnd('.')
                if (!$recordOnly) {
                    if ($problem -notmatch '-AppOnly') { $problem += '. Pass -AppOnly to install the helper only' }
                    throw "$problem."
                }
                # Without a manifest read, a link or a file is no longer ours.
                # Anything else can be temporary, so the uninstaller keeps it.
                if (!$skill -and $problem -match '^(?:Linked path|Unexpected file or directory)') { $lost = $problem }
                else {
                    $notes += "Skipped a recorded skill folder ($problem): $target"
                    continue
                }
            }
            if ($lost) {
                $notes += "No longer updating a recorded skill folder ($lost): $target"
                $record = @($record | Where-Object { $_ -ne $target })
                continue
            }
            if ($plan.Conflict -and $explicit) {
                throw ("Existing or locally edited file requires manual review: $($plan.Conflict). " +
                       'Pass -AppOnly to install the helper only.')
            }
            if ($plan.Conflict) {
                $why = if ($skill.State) { 'edited locally' } else { 'not installed by this installer' }
                $notes += "Skipped a skill folder ($why): $($plan.Conflict)"
                # An edited skill is still ours to uninstall; a foreign one never is.
                if (!$skill.State) { $record = @($record | Where-Object { $_ -ne $target }) }
                elseif ($skill.State.format -clike '*/2') { $record += $target }
                continue
            }
            $record += $target
            $skillPlans += $plan
        }
    }
    $record = @($record | Sort-Object -Unique)

    $appPlan = New-InstallPlan $installed $PSScriptRoot $appFiles $record -MoveExisting:($Repair -and !$installed.State)
    if ($appPlan.Conflict) {
        $hint = if ($installed.State) { '. Restore that file or move it away, then run install.cmd again.' }
                else { '. The install manifest is missing.' + $repairHint }
        throw "Existing or locally edited file requires manual review: $($appPlan.Conflict)$hint"
    }
    $plans = @($appPlan) + $skillPlans

    if ($Restart) {
        $helper = Get-RunningHelper $app
        if ($helper -and !$helper.IsOwn) {
            throw "The running helper belongs to another folder: $($helper.Script). Exit it or omit -Restart."
        }
        if ($helper) {
            Stop-BundleHelper $helper
            $stopped = $true
        }
    }

    # Check even unchanged files after a potentially long restart wait.
    foreach ($plan in $plans) { Assert-InstallPlan $plan }
    foreach ($note in $notes) { Write-Host $note }
    Save-OldRestartDefault $appPlan
    if ($appPlan.MoveExisting) { Move-ExistingFiles $appPlan }
    foreach ($plan in $plans) { Install-Plan $plan }

    if ($Restart) {
        $vbs = Join-Path $app 'close-to-tray-launch.vbs'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\wscript.exe') -ArgumentList ('//B //Nologo "{0}"' -f $vbs) -WindowStyle Hidden
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while ($true) {
            $helper = if (Test-HelperRunning) { Get-HelperListener $app } else { $null }
            if ($helper -and $helper.IsOwn) { break }
            if ($helper) { throw "Files installed, but a helper from another folder is running: $($helper.Script)" }
            if ($timer.Elapsed.TotalSeconds -ge 20) {
                throw 'Files installed, but the updated helper did not become ready within 20 s. Check it and relaunch manually.'
            }
            Start-Sleep -Milliseconds 200
        }
        if ($stopped) { Write-Host 'Restarted Close to Tray Helper with the updated files.' }
        else { Write-Host 'Started Close to Tray Helper.' }
    } elseif (Test-HelperRunning) {
        # The files are in place. A helper that cannot be identified is no reason to fail now.
        $helper = $null
        try { $helper = Get-HelperListener $app } catch { Write-Verbose $_.Exception.Message }
        if ($helper -and !$helper.IsOwn) {
            Write-Host "Notice: the helper that is currently running belongs to another folder. End it in its tray menu before you start this one: $($helper.Script)"
        } else {
            Write-Host 'Notice: Close to Tray Helper is currently running. To load the installed files, run install.cmd -Restart, or end it in its tray menu and start it again.'
        }
    }

    foreach ($plan in $skillPlans) { Write-Host "Installed skill: $($plan.Dir)" }
    if ($skipSkillInstall) {
        Write-Host 'Skipped aside-repl skill installation (-AppOnly / -SkipSkills).'
    } elseif (!$skillPlans.Count -and !$notes.Count) {
        Write-Host 'No Antigravity, Claude Code, or Codex config folder found; installed tray helper only. Pass -AllHosts or -SkillsDir <path> to install aside-repl skills.'
    }
    Write-Host ('Installed helper: {0}' -f $app)
    Write-Host ('Launch the tray helper: wscript.exe "{0}"' -f (Join-Path $app 'close-to-tray-launch.vbs'))
} catch {
    [Console]::Error.WriteLine("Installation failed: " + $_.Exception.Message)
    $advice = Get-Advice $_.Exception.Message
    if ($advice) { [Console]::Error.WriteLine($advice) }
    if ($stopped -and !(Test-HelperRunning)) { [Console]::Error.WriteLine('The helper was stopped and is not running now. Start it again yourself.') }
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
    $env:PSModulePath = $callerModulePath
}
exit 0
