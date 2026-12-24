# The hosted Windows 11 image shows the privacy page of the first sign-in above everything else. This turns the page off,
# ends its host process and closes the Start menu that Windows opens instead. Only for a throw-away machine.
$ErrorActionPreference = 'Stop'
$key = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE'
$null = New-Item -Path $key -Force
Set-ItemProperty -Path $key -Name DisablePrivacyExperience -Value 1 -Type DWord
Get-Process WWAHost -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 10
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.SendKeys]::SendWait('{ESC}')
Start-Sleep -Seconds 2
