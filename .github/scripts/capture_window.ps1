param(
    [Parameter(Mandatory=$true)][string]$Title,
    [Parameter(Mandatory=$true)][string]$File
)

Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class CsWindow {
    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@

$found = [IntPtr]::Zero
$callback = {
    param([IntPtr]$hWnd, [IntPtr]$lParam)
    $script:found = [IntPtr]::Zero
    if (-not [CsWindow]::IsWindowVisible($hWnd)) { return $true }
    $builder = New-Object System.Text.StringBuilder 512
    [CsWindow]::GetWindowText($hWnd, $builder, $builder.Capacity) | Out-Null
    if ($builder.ToString().StartsWith($Title)) {
        $script:found = $hWnd
        return $false
    }
    return $true
}
[CsWindow]::EnumWindows($callback, [IntPtr]::Zero) | Out-Null
if ($script:found -eq [IntPtr]::Zero) { exit 2 }

$rect = New-Object CsWindow+RECT
[CsWindow]::GetWindowRect($script:found, [ref]$rect) | Out-Null
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
if ($width -le 0 -or $height -le 0) { exit 3 }

$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size)
$bitmap.Save($File, [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose()
$bitmap.Dispose()
exit 0
