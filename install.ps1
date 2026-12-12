#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()][string] $AppDir = (Join-Path $env:LOCALAPPDATA 'CloseToTrayHelper\app'),
    [ValidateNotNullOrEmpty()][string[]] $SkillsDir,
    [switch] $AppOnly,
    [switch] $SkipSkills,
    [switch] $AllHosts,
    [switch] $Restart
)

$ErrorActionPreference = 'Stop'
# A mixed package containing a legacy uninstaller must fail parameter
# binding before it can execute any code.
. (Join-Path $PSScriptRoot 'uninstall.ps1') -BundleLibrary -AppDir $AppDir -SkillsDir $SkillsDir -AppOnly:$AppOnly -SkipSkills:$SkipSkills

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
    $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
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
            [IO.File]::Replace($temp, $Path, [NullString]::Value)
        } else {
            [IO.File]::Move($temp, $Path)
        }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

function New-InstallPlan($Kind, $SourceDir, $TargetDir, $Names) {
    $stopAt = [IO.Path]::GetDirectoryName($TargetDir)
    $null = Get-CheckedAttributes -Path $TargetDir -Directory -StopAt $stopAt
    $manifest = Join-Path $TargetDir $manifestName
    $manifestHash = Get-Digest $manifest $stopAt
    $oldText = $null
    $state = $null
    if ($manifestHash) {
        $oldText = [IO.File]::ReadAllText($manifest)
        $state = Read-BundleState $oldText $manifest $Kind $app
    }
    $registered = @()
    if ($Kind -eq 'app') {
        $registered = @(@($skillTargets) + @($state.skillTargets) | Where-Object { $_ } | Sort-Object -Unique)
    }
    $snapshots = @()
    $pending = [ordered]@{}
    $final = [ordered]@{}
    $copies = @(foreach ($name in $Names) {
        $source = Join-Path $SourceDir $name
        $target = Join-Path $TargetDir $name
        $after = Get-Digest $source $SourceDir
        if (!$after) { throw "Missing bundle file: $source" }
        $before = Get-Digest $target $stopAt
        $snapshots += [pscustomobject]@{ Path = $target; Before = $before; Source = $source; After = $after }
        $known = @()
        if ($state -and ($state.files.psobject.Properties.Name -contains $name)) {
            $known = @($state.files.$name)
        }
        if ($before -and $before -notin $known) {
            throw "Existing or locally edited file requires manual review: $target"
        }
        $pending[$name] = @($after)
        $final[$name] = @($after)
        if ($before -ne $after) {
            if ($before) {
                if ([IO.File]::GetAttributes($target) -band [IO.FileAttributes]::ReadOnly) {
                    throw "Read-only file requires manual review: $target"
                }
                $pending[$name] += $before
            }
            $snapshots[-1]
        }
    })
    $pendingText = Get-StateText $Kind $pending $registered
    $finalText = Get-StateText $Kind $final $registered
    $null = Read-BundleState $finalText $manifest $Kind $app
    if ($manifestHash -and ($oldText -cne $pendingText -or $oldText -cne $finalText) -and
        ([IO.File]::GetAttributes($manifest) -band [IO.FileAttributes]::ReadOnly)) {
        throw "Read-only install manifest requires manual review: $manifest"
    }
    return [pscustomobject]@{
        Manifest = $manifest; ManifestHash = $manifestHash; Snapshots = $snapshots; Old = $oldText
        Pending = $pendingText; Final = $finalText; Copies = $copies; StopAt = $stopAt
    }
}

function Install-Plan($Plan) {
    # Both the old and new hash are valid while an update is in progress.
    # After interruption, the next run can finish or apply a newer bundle.
    $hash = $Plan.ManifestHash
    if ($Plan.Old -cne $Plan.Pending) {
        Publish-File $Plan.Manifest $hash $null $null $Plan.Pending $Plan.StopAt
        $hash = Get-Digest $Plan.Manifest $Plan.StopAt
    }
    foreach ($copy in $Plan.Copies) {
        Publish-File $copy.Path $copy.Before $copy.Source $copy.After $null $Plan.StopAt
    }
    if ($Plan.Pending -cne $Plan.Final) {
        Publish-File $Plan.Manifest $hash $null $null $Plan.Final $Plan.StopAt
    }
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
try {
    $mutex = [Threading.Mutex]::new($false, 'Local\CloseToTrayHelper.Bundle.Install')
    try { $locked = $mutex.WaitOne(30000) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Another bundle installation is already running.' }

    $skipSkillInstall = $AppOnly.IsPresent -or $SkipSkills.IsPresent
    $skillTargets = @()
    if (-not $skipSkillInstall) {
        $resolvedSkillDirs = if ($SkillsDir) { @($SkillsDir) } else { @(Resolve-DefaultSkillDirs -IncludeAll:$AllHosts.IsPresent) }
        $skillTargets = @($resolvedSkillDirs | Where-Object { $_ } | ForEach-Object {
            Join-Path (Get-FullPath $_) 'aside-repl'
        } | Sort-Object -Unique)
    }

    $app = Get-FullPath $AppDir
    if ($app -in $skillTargets) { throw "The application and skill cannot share a directory: $app" }

    $plans = @(
        New-InstallPlan 'app' $PSScriptRoot $app $appFiles
        foreach ($target in $skillTargets) {
            New-InstallPlan 'aside-repl' (Join-Path $PSScriptRoot '.agents\skills\aside-repl') $target $skillFiles
        }
    )

    $wasRunning = Test-HelperRunning
    if ($wasRunning -and $Restart) {
        if (!$plans[0].ManifestHash) {
            throw 'No existing installation here to restart. Exit the running helper or omit -Restart.'
        }
        Stop-BundleHelper $app
    }

    # Check even unchanged files after a potentially long restart wait.
    foreach ($plan in $plans) {
        if ((Get-Digest $plan.Manifest $plan.StopAt) -ne $plan.ManifestHash) {
            throw "Manifest changed during installation: $($plan.Manifest)"
        }
        foreach ($file in $plan.Snapshots) {
            if ((Get-Digest $file.Path $plan.StopAt) -ne $file.Before) {
                throw "File changed during installation: $($file.Path)"
            }
        }
    }
    foreach ($plan in $plans) { Install-Plan $plan }

    if ($wasRunning -and $Restart) {
        $vbs = Join-Path $app 'close-to-tray-launch.vbs'
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\wscript.exe') -ArgumentList ('//B //Nologo "{0}"' -f $vbs) -WindowStyle Hidden
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while (!(Test-HelperRunning) -or !(Get-HelperListener $app)) {
            if ($timer.Elapsed.TotalSeconds -ge 20) {
                throw 'Files installed, but the updated helper did not become ready within 20 s. Check it and relaunch manually.'
            }
            Start-Sleep -Milliseconds 200
        }
        Write-Host 'Restarted Close to Tray Helper with the updated files.'
    } elseif ($wasRunning) {
        Write-Host 'Notice: Close to Tray Helper is currently running; restart it to load the updated files.'
    }

    if ($skillTargets.Count -gt 0) {
        foreach ($target in $skillTargets) { Write-Host "Installed skill: $target" }
    } elseif ($skipSkillInstall) {
        Write-Host 'Skipped aside-repl skill installation (-AppOnly / -SkipSkills).'
    } else {
        Write-Host 'No Antigravity, Claude Code, or Codex config folder found; installed tray helper only. Pass -AllHosts or -SkillsDir <path> to install aside-repl skills.'
    }
    Write-Host ('Installed helper: {0}' -f $app)
    Write-Host ('Launch the tray helper: wscript.exe "{0}"' -f (Join-Path $app 'close-to-tray-launch.vbs'))
} catch {
    [Console]::Error.WriteLine("Installation failed: " + $_.Exception.Message)
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
exit 0
