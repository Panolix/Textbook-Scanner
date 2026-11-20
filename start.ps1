$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$env:Path = "$HOME\.local\bin;$env:Path"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$port = 8000
$url = "http://127.0.0.1:$port"
$env:UI_BASE = $url

Write-Host ""
Write-Host "  Textbook Scanner" -ForegroundColor Cyan
Write-Host "  Starting on $url" -ForegroundColor Gray
Write-Host "  Close this window to stop the app." -ForegroundColor Gray
Write-Host ""

if (-not $env:TEXTBOOK_SCANNER_NO_BROWSER) {
    Start-Job -ScriptBlock {
        param($target)
        Start-Sleep -Seconds 2
        $browsers = @(
            "$env:ProgramFiles(x86)\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
            "$env:ProgramFiles(x86)\Google\Chrome\Application\chrome.exe"
        )
        $browser = $browsers | Where-Object { Test-Path $_ } | Select-Object -First 1
        if ($browser) {
            Start-Process $browser -ArgumentList "--app=$target", "--window-size=1440,1000"
        } else {
            Start-Process $target
        }
    } -ArgumentList $url | Out-Null
}

uv run uvicorn textbook_scanner.main:app --host 127.0.0.1 --port $port
