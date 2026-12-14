$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$localExe = Join-Path $root "Textbook Scanner.exe"
$installed = Join-Path $env:LOCALAPPDATA "Programs\Textbook Scanner"
$installedExe = Join-Path $installed "Textbook Scanner.exe"
$installedIcon = Join-Path $installed "TextbookScanner.ico"

$ws = New-Object -ComObject WScript.Shell

if (Test-Path $localExe) {
    $target = $localExe
    $workdir = $root
    $icon = Join-Path $root "assets\TextbookScanner.ico"
    $arguments = ""
} elseif (Test-Path $installedExe) {
    $target = $installedExe
    $workdir = $installed
    $icon = if (Test-Path $installedIcon) { $installedIcon } else { Join-Path $root "assets\TextbookScanner.ico" }
    $arguments = ""
} else {
    $target = Join-Path $root ".venv\Scripts\pythonw.exe"
    if (-not (Test-Path $target)) { throw "pythonw.exe not found. Run .\scripts\setup.ps1 first." }
    $arguments = '"' + (Join-Path $root "desktop.py") + '"'
    $workdir = $root
    $icon = Join-Path $root "assets\TextbookScanner.ico"
}

$startDir = Join-Path ([Environment]::GetFolderPath("Programs")) "Textbook Scanner"
New-Item -ItemType Directory -Force $startDir | Out-Null
$startLink = $ws.CreateShortcut((Join-Path $startDir "Textbook Scanner.lnk"))
$startLink.TargetPath = $target
$startLink.Arguments = $arguments
$startLink.WorkingDirectory = $workdir
$startLink.IconLocation = $icon
$startLink.Description = "Textbook Scanner - camera pages to searchable PDF"
$startLink.Save()
Write-Host "Created $($startLink.FullName)"

$uninstaller = Join-Path $installed "unins000.exe"
if (Test-Path $uninstaller) {
    $uninstallLink = $ws.CreateShortcut((Join-Path $startDir "Uninstall Textbook Scanner.lnk"))
    $uninstallLink.TargetPath = $uninstaller
    $uninstallLink.WorkingDirectory = $installed
    $uninstallLink.Description = "Uninstall Textbook Scanner"
    $uninstallLink.Save()
    Write-Host "Created $($uninstallLink.FullName)"
}

$desktopDir = [Environment]::GetFolderPath("Desktop")
$desktopLink = $ws.CreateShortcut((Join-Path $desktopDir "Textbook Scanner.lnk"))
$desktopLink.TargetPath = $target
$desktopLink.Arguments = $arguments
$desktopLink.WorkingDirectory = $workdir
$desktopLink.IconLocation = $icon
$desktopLink.Description = "Textbook Scanner - camera pages to searchable PDF"
$desktopLink.Save()
Write-Host "Created $($desktopLink.FullName)"
