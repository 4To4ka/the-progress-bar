# Inspect actual shell-sized icons, including resources embedded in the EXE.
[CmdletBinding()]
param(
    [string]$Executable = "$PSScriptRoot\..\ProgressBar\bin\Release\net8.0-windows10.0.19041.0\win-x64\TheProgressBar.exe",
    [string]$Preview
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
if (-not ('ProgressIconTest' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ProgressIconTest
{
    [DllImport("user32", CharSet=CharSet.Unicode)]
    public static extern uint PrivateExtractIcons(string file, int first, int width, int height,
        out IntPtr icon, IntPtr id, int count, uint flags);
    [DllImport("user32", CharSet=CharSet.Unicode)]
    public static extern IntPtr LoadImage(IntPtr module, string file, int type, int width, int height, int flags);
    [DllImport("user32")]
    public static extern bool DestroyIcon(IntPtr icon);
}
'@
}
$exe = (Resolve-Path -LiteralPath $Executable).Path
$dir = Split-Path -Parent $exe
$sheet = [Drawing.Bitmap]::new(560, 184)
$graphics = [Drawing.Graphics]::FromImage($sheet)
try {
    foreach ($row in 0,1) {
        $bg = if ($row) { '#F4F6FA' } else { '#22252B' }
        $fill = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml($bg))
        $graphics.FillRectangle($fill, 0, (92 * $row), 560, 92)
        $fill.Dispose()
        $tray = if ($row) { 'TrayBlack.ico' } else { 'TrayWhite.ico' }
        foreach ($scale in 100,125,150,200) {
            $x = 140 * ((100,125,150,200).IndexOf($scale))
            foreach ($base in 32,16) {
                $size = [int]($base * $scale / 100)
                $handle = [IntPtr]::Zero
                if ($base -eq 32) {
                    $count = [ProgressIconTest]::PrivateExtractIcons($exe, 0, $size, $size, [ref]$handle, 0, 1, 0)
                    if ($count -ne 1) { throw "Cannot extract $size px from $exe" }
                    $center = $x + 48
                } else {
                    $handle = [ProgressIconTest]::LoadImage(0, (Join-Path $dir $tray), 1, $size, $size, 0x10)
                    $center = $x + 108
                }
                if ($handle -eq 0) { throw "Missing $size px icon" }
                try {
                    $icon = [Drawing.Icon]::FromHandle($handle)
                    $image = $icon.ToBitmap()
                    if ($image.Width -ne $size -or $image.Height -ne $size -or $image.GetPixel(0, 0).A -ne 0) {
                        throw "Incorrect size or opaque background at $size px"
                    }
                    $strokes = 0
                    $inside = $false
                    for ($i = 0; $i -lt $size; $i++) {
                        $pixel = $image.GetPixel($i, ($size / 2))
                        if ($pixel.A -ge 128) {
                            if (!$inside) { $strokes++ }
                            if ($base -eq 16 -and (($pixel.R -lt 128) -ne [bool]$row)) {
                                throw "Wrong tray theme for $tray"
                            }
                        }
                        $inside = $pixel.A -ge 128
                    }
                    if ($strokes -ne 4) { throw "Expected 4 separate strokes at $size px, got $strokes" }
                    $graphics.DrawImageUnscaled($image, [int]($center-$size/2), [int](92*$row+46-$size/2))
                    $image.Dispose()
                    $icon.Dispose()
                } finally { [void][ProgressIconTest]::DestroyIcon($handle) }
            }
        }
    }
    if ($Preview) { $sheet.Save([IO.Path]::GetFullPath($Preview), [Drawing.Imaging.ImageFormat]::Png) }
    Write-Output 'OK. Start and tray icons, light and dark, 100/125/150/200%.'
} finally {
    $graphics.Dispose()
    $sheet.Dispose()
}
