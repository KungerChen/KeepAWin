"""Local telemetry. Missing measurements are explicitly unknown."""
from collections import deque
import os
import platform
import subprocess
import threading
import time
from pathlib import Path

import psutil


def _gpu():
    program = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe"
    try:
        line = subprocess.check_output(
            [str(program), "--id=0",
             "--query-gpu=name,compute_cap,driver_version,memory.total,memory.free,temperature.gpu",
             "--format=csv,noheader,nounits"],
            timeout=3, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).decode().strip().split(", ")
        return dict(gpu=line[0], compute=line[1], driver=line[2], vram_total_mb=int(line[3]),
                    vram_free_mb=int(line[4]), temperature_c=int(line[5]) if line[5].isdigit() else None)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return dict(gpu=None, vram_free_mb=None, vram_total_mb=None)


def _cpu():
    info = dict(cpu=platform.processor(), cores=psutil.cpu_count(logical=False),
                threads=psutil.cpu_count(), instructions=None)
    if os.name == "nt":
        import winreg
        import ctypes
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                info["cpu"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
        info["instructions"] = [name for name, flag in (("SSE2", 10), ("AVX", 39), ("AVX2", 40))
                                if ctypes.windll.kernel32.IsProcessorFeaturePresent(flag)]
    return info


# Windows psutil.swap_memory().sin/sout are always zero. Compare successive
# system page-outs via PDH instead. Never infer paging from commit size.
_pressure_lock = threading.Lock()
_samples = deque(maxlen=3)


def _page_output():
    if os.name != "nt":
        return psutil.swap_memory().sout // 4096
    import ctypes as ct

    class Counter(ct.Structure):
        _fields_ = [("status", ct.c_uint32), ("timestamp", ct.c_uint32 * 2),
                    ("value", ct.c_int64), ("base", ct.c_int64), ("count", ct.c_uint32)]

    pdh = ct.windll.pdh
    query, counter, raw = ct.c_void_p(), ct.c_void_p(), Counter()
    if pdh.PdhOpenQueryW(None, None, ct.byref(query)):
        return None
    try:
        if not (pdh.PdhAddEnglishCounterW(query, r"\Memory\Pages Output/sec", None, ct.byref(counter))
                or pdh.PdhCollectQueryData(query)
                or pdh.PdhGetRawCounterValue(counter, None, ct.byref(raw))
                or raw.status not in (0, 1)):
            return raw.value
    finally:
        pdh.PdhCloseQuery(query)
    return None


def _pressure(now, pages, cpu):
    with _pressure_lock:
        if _samples and now - _samples[-1][0] > 90:
            _samples.clear()
        if not _samples or now - _samples[-1][0] >= 0.35:
            _samples.append((now, pages, cpu))
        intervals = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(_samples, list(_samples)[1:])
                     if a[1] is not None and b[1] is not None]
        return dict(page_out_per_s=round(intervals[-1], 1) if intervals else None,
                    sustained_paging=len(intervals) == 2 and min(intervals) >= 2048,
                    sustained_cpu=len(_samples) == 3 and min(s[2] for s in _samples) >= 95)


def snapshot(root: Path, *, detailed=False) -> dict:
    gpu = _gpu()
    ram = psutil.virtual_memory()
    result = dict(gpu, time=time.time(), ram_free_mb=ram.available >> 20, ram_total_mb=ram.total >> 20,
                  swap_used_mb=psutil.swap_memory().used >> 20,
                  disk_free_mb=psutil.disk_usage(str(root)).free >> 20, cpu_pct=psutil.cpu_percent())
    result.update(_pressure(time.monotonic(), _page_output(), result["cpu_pct"]))
    if detailed:
        result.update(_cpu(), cached_read_mib_s=None)
        for file in (Path(root) / ".local/models").glob("*.gguf"):
            try:
                with file.open("rb") as f:
                    start = time.perf_counter()
                    size = sum(len(f.read(1 << 20)) for _ in range(32))
                    if size:
                        result["cached_read_mib_s"] = round(size / 2**20 / (time.perf_counter() - start), 1)
                        break
            except OSError:
                continue
    return result


def budget(config, *, loaded=False):
    # Provisional floors, not measurements. The 35B lookup table stays memory mapped.
    if loaded:
        return {"ram_free_mb": 1024, "vram_free_mb": 384 if config["gpu_layers"] else 0}
    layers = config["gpu_layers"]
    ratio = min(1, layers / (32 if config["model"] == "9b" else 40))
    weights = 6400 if config["model"] == "9b" else 11300
    # MiB of routed experts in the first 40 blocks of Ora 2.6 bpw, derived
    # from GGUF tensor offsets. CPU layers already include their experts.
    experts = [206, 214, 206, 238, 246, 246, 230, 214]
    offload = sum(experts[i // 5] for i in range(max(0, 40 - layers), min(40, config["cpu_moe"])))
    gpu = weights * ratio - offload
    return {"ram_free_mb": int(2048 + weights - gpu),
            "vram_free_mb": int((1152 + config["context"] // 8 + gpu) if layers else 0)}


def assess(metrics, config, *, loaded=False):
    floors = budget(config, loaded=loaded)
    reasons = [key for key, minimum in floors.items()
               if minimum and (metrics.get(key) is None or metrics[key] < minimum)]
    reasons.extend(key for key in ("sustained_paging", "sustained_cpu") if metrics.get(key))
    return dict(required_mb=floors, reasons=reasons, action="defer" if reasons else "ready")


def wizard(root: Path, config: dict) -> dict:
    from .llm import LocalAI, normalize_config
    config = normalize_config(config)
    metrics = snapshot(root, detailed=True)
    capabilities = LocalAI(root).capabilities(config)
    result = assess(metrics, config)
    if not capabilities["available"]:
        result["reasons"].append("missing_files")
        result["action"] = "defer"
    return dict(result, metrics=metrics, capabilities=capabilities, config=config)
