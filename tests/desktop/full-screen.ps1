# Opens a window over the whole screen and writes what the helper's own function says before, during and after it.
# Used by test_desktop.py: it moves the clock, and it clicks the window, because Windows counts only a full-screen window
# that is in front.
param(
    [Parameter(Mandatory = $true)][string]$Script,
    [Parameter(Mandatory = $true)][string]$PrefsPath
)
$ErrorActionPreference = 'Stop'
$null = & $Script -PolicyTest -Json -PrefsPath $PrefsPath   # compiles the function and starts nothing
Add-Type -AssemblyName System.Windows.Forms

function Wait-Answer([bool]$Wanted) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        [Windows.Forms.Application]::DoEvents()
        Start-Sleep -Milliseconds 50
        $answer = [CloseToTrayHelper.NativeMethods]::UserIsBusyFullScreen()
    } while ($answer -ne $Wanted -and $timer.Elapsed.TotalSeconds -lt 15)
    return $answer
}

"before $(Wait-Answer $false)"
$form = New-Object Windows.Forms.Form
$form.FormBorderStyle = 'None'
$form.StartPosition = 'Manual'
$form.Bounds = [Windows.Forms.Screen]::PrimaryScreen.Bounds
$form.TopMost = $true
$form.Show()
"window $($form.Handle)"
"during $(Wait-Answer $true)"
$form.Close()
"after $(Wait-Answer $false)"
