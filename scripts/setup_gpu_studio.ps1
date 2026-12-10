<#
.SYNOPSIS
Optional: Create an isolated .venv-gpu environment with CUDA-accelerated ONNX Runtime.
Note: DirectML GPU acceleration is already enabled by default in .venv and Windows builds.
Use this script only if you explicitly want an experimental NVIDIA CUDA runtime alongside it.
#>
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $Root ".venv-gpu"

Write-Host "Creating GPU Studio virtual environment at $VenvDir ..."
uv venv --python 3.12 $VenvDir

$Py = Join-Path $VenvDir "Scripts\python.exe"
uv pip install --python $Py -e $Root
uv pip uninstall --python $Py onnxruntime
uv pip install --python $Py "onnxruntime-gpu[cuda,cudnn]<1.25"

Write-Host "Verifying GPU acceleration..."
& $Py -c "from textbook_scanner import gpu; print(gpu.acceleration_summary())"
Write-Host ""
Write-Host "Done! Launch GPU Studio Mode with:"
Write-Host "  .venv-gpu\Scripts\python.exe desktop.py"
