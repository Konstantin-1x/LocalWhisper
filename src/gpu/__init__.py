"""Read-only NVML telemetry. All counters refer to the entire physical device."""

import atexit
from threading import Lock

_lock = Lock()
_devices = {}


def _handle(nv, index):
    with _lock:
        if not _devices:
            nv.nvmlInit()
            try:
                _devices[index] = nv.nvmlDeviceGetHandleByIndex(index)
            except nv.NVMLError:
                nv.nvmlShutdown()
                raise
            atexit.register(nv.nvmlShutdown)
        elif index not in _devices:
            _devices[index] = nv.nvmlDeviceGetHandleByIndex(index)
        return _devices[index]


def snapshot(index=0) -> dict:
    """Keep unavailable readings distinct from genuine zero utilization."""
    data = dict(name=None, util=None, temp=None, used=None, total=None)
    try:
        import pynvml as nv

        device = _handle(nv, index)
    except (ImportError, OSError):
        return data
    except nv.NVMLError:
        return data

    try:
        name = nv.nvmlDeviceGetName(device)
        data["name"] = name.decode() if isinstance(name, bytes) else name
    except nv.NVMLError:
        pass
    try:
        mem = nv.nvmlDeviceGetMemoryInfo(device)
        data.update(used=round(mem.used / 2**20), total=round(mem.total / 2**20))
    except nv.NVMLError:
        pass
    try:
        data["util"] = nv.nvmlDeviceGetUtilizationRates(device).gpu
    except nv.NVMLError:
        pass
    try:
        data["temp"] = nv.nvmlDeviceGetTemperature(device, nv.NVML_TEMPERATURE_GPU)
    except nv.NVMLError:
        pass
    return data


def runtime():
    """Probe the exact runtime used by the worker, without loading any weights."""
    data = dict(snapshot(), cuda=False, error="", compute=[])
    try:
        import ctypes
        import os

        import ctranslate2 as ct

        data["count"] = ct.get_cuda_device_count()
        if not data["count"]:
            raise RuntimeError("Нет доступного устройства CUDA. Проверьте драйвер NVIDIA.")
        if os.name == "nt":
            for name in ("cudart64_12.dll", "cublasLt64_12.dll", "cublas64_12.dll", "cudnn64_9.dll"):
                try:
                    ctypes.WinDLL(name)
                except OSError as exc:
                    data["missing"] = True
                    raise RuntimeError(f"{name}: {exc}") from exc
        data["compute"] = sorted(ct.get_supported_compute_types("cuda", 0))
        if "float16" not in data["compute"]:
            raise RuntimeError("Устройство не поддерживает FP16")
        data["cuda"] = True
    except Exception as exc:
        data["error"] = str(exc)
    return data
