# Windows x64, .NET SDK 8. Build in an empty staging directory to exclude stale binaries.
[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = '1.0.0',
    [switch]$NoRestore,
    [switch]$PortableOnly
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$stage = Join-Path $root ('.build\publish-' + [guid]::NewGuid().ToString('N'))
$destination = Join-Path $root 'dist'
$publish = Join-Path $stage 'The Progress Bar'
$project = Join-Path $PSScriptRoot 'ProgressBar\ProgressBar.csproj'
$icon = Join-Path $PSScriptRoot 'ProgressBar\Progress.ico'
$wix = Join-Path $root '.build\wix\wix.exe'
$baseName = "TheProgressBar-$Version-win-x64"
New-Item -ItemType Directory -Force -Path $publish, $destination | Out-Null
$options = @('-c','Release','-o',$publish,"-p:Version=$Version",'-p:UseSharedCompilation=false','-p:DebugType=None')
if ($NoRestore) { $options += '--no-restore' }
dotnet publish $project @options
if ($LASTEXITCODE) { throw 'Desktop build failed.' }
foreach ($resource in @('App.xbf', 'TheProgressBar.pri')) {
    if (!(Test-Path -LiteralPath (Join-Path $publish $resource))) { throw "Missing WinUI resource: $resource" }
}

$cli = New-Item -ItemType Directory -Path (Join-Path $publish 'cli')
foreach ($name in @('progress.py','progress_store.py','progress_sync.py')) {
    Copy-Item -LiteralPath (Join-Path $root $name) -Destination $cli.FullName
}
Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination (Join-Path $publish 'LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination (Join-Path $publish 'README.md')
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'tests\desktop.json') -Destination (Join-Path $publish 'demo.json')
Copy-Item -LiteralPath (Join-Path $root 'skills\the-progress-bar\references\delivery.md') -Destination $cli.FullName
Compress-Archive -LiteralPath $publish -DestinationPath (Join-Path $destination "$baseName.zip") -Force
if (!$PortableOnly) {
    if (!(Test-Path -LiteralPath $wix)) {
        dotnet tool install wix --version 5.0.2 --tool-path (Split-Path -Parent $wix)
        if ($LASTEXITCODE) { throw 'WiX tool installation failed.' }
    }
    & $wix build (Join-Path $PSScriptRoot 'Installer.wxs') -arch x64 -d "PublishDir=$publish" -d "Version=$Version" -d "ProductIcon=$icon" -pdbtype none -out (Join-Path $destination "$baseName.msi")
    if ($LASTEXITCODE) { throw 'MSI build failed.' }
}
Write-Output "Published application: $publish"
Get-ChildItem -LiteralPath $destination -File -Filter "$baseName.*" | Get-FileHash -Algorithm SHA256
