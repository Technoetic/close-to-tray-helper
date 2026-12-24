# A separate process with one browser-like window (see BrowserWindow.cs), started by the controller tests.
param(
    [int]$SharedMB = 0,
    [int]$DelayMs = 0,
    [switch]$Asks,
    [switch]$StaysWithoutWindow,
    [switch]$Minimized,
    [Parameter(ValueFromRemainingArguments = $true)]$BrowserSwitches
)
$ErrorActionPreference = 'Stop'
Add-Type -Path (Join-Path $PSScriptRoot 'BrowserWindow.cs') -ReferencedAssemblies 'System.Core'
[CloseToTrayHelper.Tests.BrowserWindow]::RunProcess($SharedMB, $DelayMs, [bool]$Asks, [bool]$StaysWithoutWindow, [bool]$Minimized)
