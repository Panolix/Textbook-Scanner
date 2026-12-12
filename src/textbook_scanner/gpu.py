"""Runtime GPU / ONNX Execution Provider discovery and acceleration helpers."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from functools import lru_cache

# DirectML shares a single D3D12 device queue per process; concurrent InferenceSession.run()
# calls across threads (e.g. layout + OCR workers) can trigger access violations unless serialized.
_EXECUTION_LOCK = threading.RLock()
_RUNTIME_CPU_FALLBACK: str | None = None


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
    try:
        _preload_cuda_dlls()
        import ctypes

        for dll_name in ("cublasLt64_13.dll", "cublasLt64_12.dll"):
            try:
                ctypes.WinDLL(dll_name)
                return True
            except OSError:
                continue
        if sys.platform != "win32":
            return True
    except Exception:
        return False
    return False


def onnx_providers() -> list[str]:
    """Return prioritized ONNX Runtime execution providers for inference."""
    if force_cpu_requested() or _RUNTIME_CPU_FALLBACK is not None:
        return ["CPUExecutionProvider"]
    available = available_onnx_providers()
    providers: list[str] = []
    if _cuda_runtime_usable():
        providers.append("CUDAExecutionProvider")
    elif "DmlExecutionProvider" in available:
        providers.append("DmlExecutionProvider")
    providers.append("CPUExecutionProvider")
    return providers


def is_gpu_onnx_active() -> bool:
    providers = onnx_providers()
    return bool(providers and providers[0] != "CPUExecutionProvider")


def create_inference_session(model_path, sess_options=None):
    """Create an ONNX InferenceSession with automatic CPU fallback if GPU EP fails."""
    global _RUNTIME_CPU_FALLBACK
    import onnxruntime as ort

    providers = onnx_providers()
    try:
        return ort.InferenceSession(
            str(model_path), sess_options=sess_options, providers=providers
        )
    except Exception as exc:
        if providers == ["CPUExecutionProvider"]:
            raise
        session = ort.InferenceSession(
            str(model_path),
            sess_options=sess_options,
            providers=["CPUExecutionProvider"],
        )
        with _EXECUTION_LOCK:
            _RUNTIME_CPU_FALLBACK = (
                f"CPU ({providers[0]} failed at init: {type(exc).__name__}; using CPU fallback)"
            )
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
    return {
        "EngineConfig.onnxruntime.intra_op_num_threads": 1,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }


def acceleration_summary() -> dict[str, object]:
    providers = onnx_providers()
    active = providers[0] if providers else "CPUExecutionProvider"
    gpu_name = nvidia_gpu_name()
    if active == "CUDAExecutionProvider":
        detail = f"CUDA ({gpu_name or 'NVIDIA GPU'})"
    elif active == "DmlExecutionProvider":
        detail = f"DirectML ({gpu_name or 'GPU'})"
    elif _RUNTIME_CPU_FALLBACK is not None:
        detail = _RUNTIME_CPU_FALLBACK
    elif gpu_name:
        detail = f"CPU (GPU detected: {gpu_name}; run scripts/setup_gpu_studio.ps1 for CUDA)"
    else:
        detail = "CPU"
    return {
        "active_provider": active,
        "providers": providers,
        "gpu_active": active != "CPUExecutionProvider",
        "nvidia_gpu": gpu_name,
        "detail": detail,
    }
