$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv..."
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$HOME\.local\bin;$env:Path"
}

Write-Host "Installing Python dependencies..."
uv sync --locked

$tessdata = Join-Path $root "data\tessdata"
New-Item -ItemType Directory -Force $tessdata | Out-Null
New-Item -ItemType Directory -Force (Join-Path $root "projects") | Out-Null

$tesseractPath = $null
$tesseract = Get-Command tesseract -ErrorAction SilentlyContinue
if ($tesseract) {
    $tesseractPath = $tesseract.Source
} else {
    $candidate = "C:\Program Files\Tesseract-OCR\tesseract.exe"
    if (Test-Path $candidate) {
        $tesseractPath = $candidate
    }
}

if ($tesseractPath) {
    $tessDir = Join-Path (Split-Path $tesseractPath) "tessdata"
    foreach ($file in @("eng.traineddata", "osd.traineddata", "pdf.ttf")) {
        if ((Test-Path (Join-Path $tessDir $file)) -and -not (Test-Path (Join-Path $tessdata $file))) {
            Copy-Item (Join-Path $tessDir $file) (Join-Path $tessdata $file)
        }
    }
    foreach ($dir in @("configs", "tessconfigs")) {
        if ((Test-Path (Join-Path $tessDir $dir)) -and -not (Test-Path (Join-Path $tessdata $dir))) {
            Copy-Item (Join-Path $tessDir $dir) (Join-Path $tessdata $dir) -Recurse
        }
    }
} else {
    Write-Host "Tesseract not found. RapidOCR still works. To add Tesseract:"
    Write-Host "  winget install --id tesseract-ocr.tesseract -e"
}

Write-Host "Verifying/downloading the pinned model set..."
uv run --locked python scripts\models.py --download

Write-Host ""
Write-Host "Checking imports..."
uv run python -c "from textbook_scanner.main import app; print('OK:', app.title)"

Write-Host ""
Write-Host "Setup complete. Start with: .\start.ps1"
