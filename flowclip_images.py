"""Decode local PNG and JPEG preview images with Windows' image codecs."""

import os
import subprocess


PREVIEWS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$source = [System.Drawing.Image]::FromFile($env:FLOWCLIP_PREVIEW_SOURCE)
try {
    foreach ($size in @(@(74, 60), @(420, 250))) {
        $width = [int]$size[0]
        $height = [int]$size[1]
        $isThumbnail = $width -eq 74
        $scaleX = $width / $source.Width
        $scaleY = $height / $source.Height
        $scale = if ($isThumbnail) { [Math]::Max($scaleX, $scaleY) } else { [Math]::Min(1.0, [Math]::Min($scaleX, $scaleY)) }
        $drawingWidth = [Math]::Max(1, [int]($source.Width * $scale))
        $drawingHeight = [Math]::Max(1, [int]($source.Height * $scale))
        if (-not $isThumbnail) {
            $width = $drawingWidth
            $height = $drawingHeight
        }
        $bitmap = [System.Drawing.Bitmap]::new($width, $height)
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        $stream = [IO.MemoryStream]::new()
        try {
            $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $left = [int](($width - $drawingWidth) / 2)
            $top = [int](($height - $drawingHeight) / 2)
            $graphics.DrawImage($source, $left, $top, $drawingWidth, $drawingHeight)
            $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
            [Convert]::ToBase64String($stream.ToArray())
        } finally {
            $stream.Dispose()
            $graphics.Dispose()
            $bitmap.Dispose()
        }
    }
} finally {
    $source.Dispose()
}
"""


def image_previews(path):
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PREVIEWS],
            env={**os.environ, "FLOWCLIP_PREVIEW_SOURCE": str(path)},
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True, text=True, timeout=12,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("Windows timed out while decoding the image.") from error
    images = result.stdout.splitlines()
    if result.returncode or len(images) != 2:
        raise ValueError("Windows could not decode this image as PNG or JPEG.")
    return images[0], images[1]
