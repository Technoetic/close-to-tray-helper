# The hosted Windows 11 image shows the privacy page of the first sign-in above everything else. This turns the page off
# and ends its host process. The sign-in then goes on: Windows opens the Start menu, and up to some minutes later a
# console of wsl.exe that asks a question comes to the front, sometimes twice. The Start menu is closed here; the
# console is ended by a second process that watches for it until the job is over. Only for a throw-away machine.
param([switch] $Watch)
if ($Watch) {
    while ($true) {
        Get-Process wsl -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Get-Process WindowsTerminal -ErrorAction SilentlyContinue | Where-Object MainWindowTitle -like '*wsl.exe*' |
            Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 250
    }
}
$ErrorActionPreference = 'Stop'
$key = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE'
$null = New-Item -Path $key -Force
Set-ItemProperty -Path $key -Name DisablePrivacyExperience -Value 1 -Type DWord
Get-Process WWAHost -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile', '-File', "`"$PSCommandPath`"", '-Watch'
Start-Sleep -Seconds 10
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Seconds 2
