# Rebuild the three checked-in ICO resources from the four strokes in the gallery.
# This is a design-time tool. The app and installer only need the resulting files.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

function Write-ProgressIcon([string]$Name, [string]$Color, [int[]]$Sizes) {
    $stream = [IO.MemoryStream]::new()
    $writer = [IO.BinaryWriter]::new($stream)
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$Sizes.Count)
    $offset = 6 + 16 * $Sizes.Count
    foreach ($size in $Sizes) {
        $bitmap = [Drawing.Bitmap]::new($size, $size)
        $canvas = [Drawing.Graphics]::FromImage($bitmap)
        $canvas.SmoothingMode = 'AntiAlias'
        $canvas.PixelOffsetMode = 'Half'
        # At small sizes, keep enough space for a full pixel between strokes.
        $width = if ($size -le 20) { $size * 0.125 } else { $size * 0.138 }
        $pen = [Drawing.Pen]::new([Drawing.ColorTranslator]::FromHtml($Color), $width)
        $pen.StartCap = $pen.EndCap = 'Round'
        for ($i = 0; $i -lt 4; $i++) {
            $x = $size * (0.5 + ($i - 1.5) * 0.21875)
            $canvas.DrawLine($pen, [single]($x - 0.09 * $size), [single]($size * 0.73),
                                   [single]($x + 0.09 * $size), [single]($size * 0.27))
        }
        $pen.Dispose()
        $canvas.Dispose()
        $png = [IO.MemoryStream]::new()
        $bitmap.Save($png, [Drawing.Imaging.ImageFormat]::Png)
        $bitmap.Dispose()

        # ICONDIRENTRY. Zero denotes a 256-pixel dimension.
        $writer.Write([byte]($size % 256))
        $writer.Write([byte]($size % 256))
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([uint32]$png.Length)
        $writer.Write([uint32]$offset)
        $next = $stream.Position
        $stream.Position = $offset
        $writer.Write($png.ToArray())
        $offset = $stream.Position
        $stream.Position = $next
        $png.Dispose()
    }
    [IO.File]::WriteAllBytes((Join-Path $PSScriptRoot "ProgressBar\$Name.ico"), $stream.ToArray())
    $writer.Dispose()
}

Write-ProgressIcon Progress '#267DE0' @(16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256)
Write-ProgressIcon TrayBlack '#191B1E' @(16, 20, 24, 28, 32, 40, 48, 64)
Write-ProgressIcon TrayWhite '#FAFBFE' @(16, 20, 24, 28, 32, 40, 48, 64)
