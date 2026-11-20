$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$localExe = Join-Path $root "Textbook Scanner.exe"
$installed = Join-Path $env:USERPROFILE "Apps\Textbook Scanner"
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

foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    $lnk = $ws.CreateShortcut((Join-Path $dir "Textbook Scanner.lnk"))
    $lnk.TargetPath = $target
    $lnk.Arguments = $arguments
    $lnk.WorkingDirectory = $workdir
    $lnk.IconLocation = $icon
    $lnk.Description = "Textbook Scanner - camera pages to searchable PDF"
    $lnk.Save()
    Write-Host "Created $($lnk.FullName)"
}
