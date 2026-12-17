param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments = @()
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$env:Path = "$HOME\.local\bin;$env:Path"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

if ($Arguments -contains "--browser") {
    $env:TEXTBOOK_SCANNER_BROWSER = "1"
    $Arguments = @($Arguments | Where-Object { $_ -ne "--browser" })
}

Write-Host ""
Write-Host "  Textbook Scanner" -ForegroundColor Cyan
Write-Host "  Starting desktop window..." -ForegroundColor Gray
Write-Host "  Close this window to stop the app." -ForegroundColor Gray
Write-Host ""

& uv run --locked python desktop.py @Arguments
exit $LASTEXITCODE
