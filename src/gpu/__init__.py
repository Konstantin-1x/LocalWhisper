"""Read-only NVML telemetry. All counters refer to the entire physical device."""

import atexit
from threading import Lock

_lock = Lock()
_device = None


def _handle(nv):
    global _device
    with _lock:
        if _device is None:
            nv.nvmlInit()
            try:
                _device = nv.nvmlDeviceGetHandleByIndex(0)
            except nv.NVMLError:
                nv.nvmlShutdown()
                raise
            atexit.register(nv.nvmlShutdown)
        return _device


def snapshot() -> dict:
    """Keep unavailable readings distinct from genuine zero utilization."""
    data = dict(name=None, util=None, temp=None, used=None, total=None)
    try:
        import pynvml as nv
        device = _handle(nv)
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
