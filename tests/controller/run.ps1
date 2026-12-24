# Compiles the C# source inside close-to-tray.ps1 together with the test cases and runs them. One JSON line per case.
# Started by tests/test_controller.py on a desktop of its own; Cases.cs refuses to run on the user's desktop.
param(
    [Parameter(Mandatory = $true)][string]$Script,
    [Parameter(Mandatory = $true)][string]$Results,
    [string]$Cases = '',
    [switch]$StopAtFirstFailure
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) } catch { }

$tokens = $null
$errors = $null
$tree = [System.Management.Automation.Language.Parser]::ParseFile($Script, [ref]$tokens, [ref]$errors)
$source = $tree.Find({
        param($node)
        $node -is [System.Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -eq '$CSharpSource'
    }, $true).Right.Expression.Value

$work = Join-Path ([IO.Path]::GetTempPath()) ('ctth-controller-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $work)
try {
    $product = Join-Path $work 'helper.cs'
    [IO.File]::WriteAllText($product, $source)
    Add-Type -Path $product, (Join-Path $PSScriptRoot 'BrowserWindow.cs'), (Join-Path $PSScriptRoot 'Cases.cs') -ReferencedAssemblies @(
        'System.Core', 'System.Windows.Forms', 'System.Drawing', 'UIAutomationClient', 'UIAutomationTypes', 'WindowsBase'
    )
    $failed = [CloseToTrayHelper.Tests.Runner]::Run($Cases, $Results, $work, (Join-Path $PSScriptRoot 'browser-process.ps1'), [bool]$StopAtFirstFailure)
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
exit $failed
