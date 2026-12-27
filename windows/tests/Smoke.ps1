[CmdletBinding()]
param(
    [string]$Executable = "$PSScriptRoot\..\ProgressBar\bin\Release\net8.0-windows10.0.19041.0\win-x64\TheProgressBar.exe",
    [ValidateSet('System', 'Light', 'Dark')][string]$Theme = 'System',
    [switch]$Solid
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$exe = (Resolve-Path -LiteralPath $Executable).Path
$fixture = (Resolve-Path -LiteralPath "$PSScriptRoot\desktop.json").Path
$directory = New-Item -ItemType Directory -Force -Path (Join-Path $root ('.build\smoke-' + [guid]::NewGuid().ToString('N')))
$arguments = @('--smoke-test','--file',('"' + $fixture + '"'))
if ($Theme -ne 'System') { $arguments += '--test-' + $Theme.ToLowerInvariant() }
if ($Solid) { $arguments += '--test-solid' }
$process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $directory.FullName -WindowStyle Hidden -PassThru
if (!$process.WaitForExit(30000)) { throw "Smoke test timed out. PID $($process.Id)" }
$resultFile = Join-Path $directory.FullName 'smoke-result.txt'
if (!(Test-Path -LiteralPath $resultFile)) { throw "No smoke test result. Process exited with code $($process.ExitCode)." }
$result = Get-Content -LiteralPath $resultFile -Raw
if ($process.ExitCode -ne 0 -or $result -ne 'OK') { throw "Smoke test failed: $result" }
Write-Output "OK. Screenshots: $($directory.FullName)"
