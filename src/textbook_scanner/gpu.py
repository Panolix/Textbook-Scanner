"""Runtime GPU / ONNX Execution Provider discovery and acceleration helpers."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from functools import lru_cache
from pathlib import Path

# DirectML shares a single D3D12 device queue per process; concurrent InferenceSession.run()
# calls across threads (e.g. layout + OCR workers) can trigger access violations unless serialized.
# CoreML sessions are serialized through the same lock so UVDoc, layout and RapidOCR never
# compete for unified memory, GPU or the Neural Engine at the same time.
_EXECUTION_LOCK = threading.RLock()
# Legacy first-fallback note (diagnostics only; no longer disables other models).
_RUNTIME_CPU_FALLBACK: str | None = None
# Per-model CPU fallback notes keyed by model path: one incompatible model must
# not force every other model (RapidOCR, UVDoc, layout) onto the CPU.
_MODEL_CPU_FALLBACK: dict[str, str] = {}
_COREML_COMPUTE_UNITS = {
    "ALL": "ALL",
    "CPUANDGPU": "CPUAndGPU",
    "CPUANDNEURALENGINE": "CPUAndNeuralEngine",
    "CPUONLY": "CPUOnly",
}


def execution_lock() -> threading.RLock:
    """Return a shared reentrant lock serializing GPU ONNX dispatches within the process."""
    return _EXECUTION_LOCK


def force_cpu_requested() -> bool:
    return os.environ.get("TEXTBOOK_SCANNER_FORCE_CPU", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


@lru_cache(maxsize=1)
def _preload_cuda_dlls() -> bool:
    """Preload pip-installed NVIDIA CUDA/cuDNN DLLs when onnxruntime-gpu is present."""
    try:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        return True
    except Exception:
        return False


@lru_cache(maxsize=1)
def available_onnx_providers() -> tuple[str, ...]:
    try:
        import onnxruntime as ort

        _preload_cuda_dlls()
        return tuple(ort.get_available_providers())
    except Exception:
        return ()


@lru_cache(maxsize=1)
def _cuda_runtime_usable() -> bool:
    """Confirm CUDAExecutionProvider actually has CUDA/cuDNN DLLs loadable."""
    if "CUDAExecutionProvider" not in available_onnx_providers():
        return False
    if sys.platform != "win32":
        # WinDLL is Windows-only; on Linux/macOS a present CUDAExecutionProvider
        # is enough here (session creation still falls back to CPU on failure).
        try:
            _preload_cuda_dlls()
        except Exception:
            pass
        return True
    try:
        _preload_cuda_dlls()
        import ctypes

        for dll_name in ("cublasLt64_13.dll", "cublasLt64_12.dll"):
            try:
                ctypes.WinDLL(dll_name)
                return True
            except OSError:
                continue
    except Exception:
        return False
    return False


def _coreml_available() -> bool:
    """CoreML acceleration is enabled on macOS (Apple Silicon only)."""
    return (
        sys.platform == "darwin"
        and "CoreMLExecutionProvider" in available_onnx_providers()
    )


DEFAULT_COREML_COMPUTE_UNITS = "CPUAndGPU"


def coreml_compute_units() -> str:
    """Validated MLComputeUnits setting for CoreML (default CPUAndGPU).

    On Apple Silicon (measured on an M1 Pro, macOS 27, ONNX Runtime 1.32)
    CPUAndGPU matches ALL for SyntheticDoc (0.143 s vs 0.143 s warm, identical
    grid) and is faster for the RapidOCR PP-OCRv6 models used by OCR and
    orientation verification (no Neural Engine dispatch overhead there).
    Override with TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS=ALL|CPUAndGPU|
    CPUAndNeuralEngine|CPUOnly.
    """
    raw = os.environ.get("TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS", "").strip().upper()
    return _COREML_COMPUTE_UNITS.get(raw, DEFAULT_COREML_COMPUTE_UNITS)


def coreml_cache_dir() -> Path:
    """Writable cache for CoreML-compiled subgraphs (avoids slow recompiles)."""
    override = os.environ.get("TEXTBOOK_SCANNER_COREML_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    from . import settings

    return settings.DATA_DIR / "ml-cache" / "coreml"


def coreml_provider_options() -> dict[str, str]:
    """Provider options for CoreMLExecutionProvider.

    MLProgram + flexible input shapes lets ONNX Runtime partition supported
    Conv/Gelu/LayerNorm/GridSample nodes to CoreML (GPU/ANE) and keep any
    unsupported nodes on the CPU EP. Float32 accumulation is kept for OCR and
    grid-prediction accuracy; a persistent cache avoids recompiling models.
    """
    cache = coreml_cache_dir()
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return {
        "ModelFormat": "MLProgram",
        "MLComputeUnits": coreml_compute_units(),
        "RequireStaticInputShapes": "0",
        "EnableOnSubgraphs": "0",
        "SpecializationStrategy": "FastPrediction",
        "AllowLowPrecisionAccumulationOnGPU": "0",
        "ModelCacheDirectory": str(cache),
    }


def onnx_providers() -> list[str]:
    """Return prioritized ONNX Runtime execution providers for inference."""
    if force_cpu_requested():
        return ["CPUExecutionProvider"]
    available = available_onnx_providers()
    providers: list[str] = []
    if _cuda_runtime_usable():
        providers.append("CUDAExecutionProvider")
    elif "DmlExecutionProvider" in available:
        providers.append("DmlExecutionProvider")
    elif _coreml_available():
        providers.append("CoreMLExecutionProvider")
    providers.append("CPUExecutionProvider")
    return providers


def onnx_provider_args() -> list[object]:
    """Provider sequence for InferenceSession, with options attached to CoreML."""
    args: list[object] = []
    for provider in onnx_providers():
        if provider == "CoreMLExecutionProvider":
            args.append((provider, coreml_provider_options()))
        else:
            args.append(provider)
    return args


def is_gpu_onnx_active() -> bool:
    providers = onnx_providers()
    return bool(providers and providers[0] != "CPUExecutionProvider")


def create_inference_session(model_path, sess_options=None):
    """Create an ONNX InferenceSession with per-model CPU fallback if GPU EP fails."""
    global _RUNTIME_CPU_FALLBACK
    import onnxruntime as ort

    key = str(model_path)
    with _EXECUTION_LOCK:
        known_fallback = _MODEL_CPU_FALLBACK.get(key)
    if known_fallback is not None:
        return ort.InferenceSession(
            key,
            sess_options=sess_options,
            providers=["CPUExecutionProvider"],
        )
    providers = onnx_providers()
    try:
        return ort.InferenceSession(
            key,
            sess_options=sess_options,
            providers=onnx_provider_args(),
        )
    except Exception as exc:
        if providers == ["CPUExecutionProvider"]:
            raise
        session = ort.InferenceSession(
            key,
            sess_options=sess_options,
            providers=["CPUExecutionProvider"],
        )
        note = (
            f"CPU ({providers[0]} failed at init: {type(exc).__name__}; "
            "using CPU fallback)"
        )
        with _EXECUTION_LOCK:
            _MODEL_CPU_FALLBACK[key] = note
            if _RUNTIME_CPU_FALLBACK is None:
                _RUNTIME_CPU_FALLBACK = note
        return session


@lru_cache(maxsize=1)
def nvidia_gpu_name() -> str | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if out.returncode == 0:
            lines = [line.strip() for line in out.stdout.splitlines() if line.strip()]
            return lines[0] if lines else None
    except Exception:
        return None
    return None


@lru_cache(maxsize=1)
def apple_gpu_name() -> str | None:
    """Return the Apple Silicon chip name (e.g. 'Apple M3 Pro') on macOS."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0:
            lines = [line.strip() for line in out.stdout.splitlines() if line.strip()]
            if lines:
                return lines[0]
    except Exception:
        return None
    return None


def rapidocr_provider_params() -> dict[str, object]:
    """Return RapidOCR EngineConfig ONNX Runtime parameters for active hardware."""
    providers = onnx_providers()
    if providers[0] == "CUDAExecutionProvider":
        # kSameAsRequested + HEURISTIC avoids cuDNN 9 / CUDA 13 memory-access failures
        # seen with RapidOCR's default kNextPowerOfTwo + EXHAUSTIVE configuration.
        return {
            "EngineConfig.onnxruntime.use_cuda": True,
            "EngineConfig.onnxruntime.cuda_ep_cfg.arena_extend_strategy": "kSameAsRequested",
            "EngineConfig.onnxruntime.cuda_ep_cfg.cudnn_conv_algo_search": "HEURISTIC",
        }
    if providers[0] == "DmlExecutionProvider":
        return {"EngineConfig.onnxruntime.use_dml": True}
    if providers[0] == "CoreMLExecutionProvider":
        options = coreml_provider_options()
        return {
            "EngineConfig.onnxruntime.use_coreml": True,
            "EngineConfig.onnxruntime.coreml_ep_cfg.ModelFormat": options[
                "ModelFormat"
            ],
            "EngineConfig.onnxruntime.coreml_ep_cfg.MLComputeUnits": options[
                "MLComputeUnits"
            ],
            "EngineConfig.onnxruntime.coreml_ep_cfg.RequireStaticInputShapes": 0,
            "EngineConfig.onnxruntime.coreml_ep_cfg.EnableOnSubgraphs": 0,
            "EngineConfig.onnxruntime.coreml_ep_cfg.SpecializationStrategy": options[
                "SpecializationStrategy"
            ],
            "EngineConfig.onnxruntime.coreml_ep_cfg.AllowLowPrecisionAccumulationOnGPU": 0,
            "EngineConfig.onnxruntime.coreml_ep_cfg.ModelCacheDirectory": options[
                "ModelCacheDirectory"
            ],
        }
    return {
        "EngineConfig.onnxruntime.intra_op_num_threads": 1,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }


def acceleration_summary() -> dict[str, object]:
    providers = onnx_providers()
    active = providers[0] if providers else "CPUExecutionProvider"
    gpu_name = nvidia_gpu_name()
    apple_name = apple_gpu_name()
    if active == "CUDAExecutionProvider":
        detail = f"CUDA ({gpu_name or 'NVIDIA GPU'})"
    elif active == "DmlExecutionProvider":
        detail = f"DirectML ({gpu_name or 'GPU'})"
    elif active == "CoreMLExecutionProvider":
        detail = (
            f"CoreML / Metal / ANE ({apple_name or 'Apple Silicon'}, "
            f"{coreml_compute_units()})"
        )
    elif apple_name and "CoreMLExecutionProvider" not in available_onnx_providers():
        detail = f"CPU (Apple GPU detected: {apple_name}; CoreML unavailable)"
    elif gpu_name:
        detail = (
            f"CPU (GPU detected: {gpu_name}; run scripts/setup_gpu_studio.ps1 for CUDA)"
        )
    else:
        detail = "CPU"
    with _EXECUTION_LOCK:
        fallbacks = dict(_MODEL_CPU_FALLBACK)
    if fallbacks:
        names = ", ".join(Path(path).name or path for path in sorted(fallbacks))
        reasons = "; ".join(sorted(set(fallbacks.values())))
        detail = f"{detail}; CPU fallback for: {names} ({reasons})"
    return {
        "active_provider": active,
        "providers": providers,
        "gpu_active": active != "CPUExecutionProvider",
        "nvidia_gpu": gpu_name,
        "apple_gpu": apple_name,
        "detail": detail,
        "cpu_fallbacks": fallbacks,
    }
