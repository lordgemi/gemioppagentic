"""Detect the graphics card and pick a settings profile for it.

Vendor and VRAM are read the reliable way: nvidia-smi on NVIDIA, the driver's
64-bit memory size in the registry otherwise. (Windows' usual WMI value,
Win32_VideoController.AdapterRAM, is a 32-bit field and reports a fake
256 MB / 4 GB on modern cards.)

A profile only changes DEFAULTS. Anything in settings.json still wins, so a
user's own choice is never overridden. Profiles are a table below: when a
setting is measured to help on one vendor (run bench/gpu_check.py on that
PC), it goes into that vendor's row.
"""
import json
import os
import re
import subprocess
import sys

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


def _nvidia():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=5, creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        name, _sep, mib = line.rpartition(",")
        if mib.strip().isdigit():
            gpus.append({"vendor": "nvidia", "name": name.strip(), "vram_gb": round(int(mib) / 1024, 1)})
    return gpus


def _registry():
    if sys.platform != "win32":
        return []
    import winreg
    gpus = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _CLASS)
    except OSError:
        return []
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        i += 1
        if not sub.isdigit():
            continue
        try:
            k = winreg.OpenKey(root, sub)
            name = winreg.QueryValueEx(k, "DriverDesc")[0]
            size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
        except OSError:
            continue
        if isinstance(size, bytes):
            size = int.from_bytes(size, "little")
        low = name.lower()
        vendor = ("nvidia" if "nvidia" in low else "amd" if re.search(r"amd|radeon", low)
                  else "intel" if "intel" in low else "other")
        gpus.append({"vendor": vendor, "name": name, "vram_gb": round(int(size) / 2**30, 1)})
    return gpus


def detect():
    """The biggest GPU: {"vendor", "name", "vram_gb"} (vendor 'none' if unknown)."""
    gpus = _nvidia() or _registry()
    if not gpus:
        return {"vendor": "none", "name": "unknown", "vram_gb": 0.0}
    return max(gpus, key=lambda g: g["vram_gb"])


# vendor -> settings defaults and Ollama server settings.
# Ollama runs the same model files on every vendor; what differs is which
# switches are worth having. Measured so far: AMD (6900 XT, 14 Dec 2026).
# NVIDIA rows are the same until bench/gpu_check.py has run on the 5080.
PROFILES = {
    "nvidia": {"ollama": {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NUM_PARALLEL": "3"},
               "settings": {}},
    "amd":    {"ollama": {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NUM_PARALLEL": "3"},
               "settings": {}},
    "other":  {"ollama": {"OLLAMA_NUM_PARALLEL": "2"}, "settings": {}},
}
NORMAL_MODE_MIN_GB = 14      # normal mode needs ~10.6 GB measured; below this, gaming mode


def choose(gpu=None):
    """-> {"name", "gpu", "ollama": {env}, "settings": {defaults}}"""
    gpu = gpu or detect()
    row = PROFILES.get(gpu["vendor"], PROFILES["other"])
    settings = dict(row["settings"])
    if 0 < gpu["vram_gb"] < NORMAL_MODE_MIN_GB:
        settings.setdefault("GAMING_MODE", True)   # 6.4 GB instead of 10.6 GB
    tier = f'{int(round(gpu["vram_gb"]))}gb' if gpu["vram_gb"] else "unknown"
    return {"name": f'{gpu["vendor"]}-{tier}', "gpu": gpu,
            "ollama": dict(row["ollama"]), "settings": settings}


_cached = None


def current():
    """The profile for this PC (detected once per run)."""
    global _cached
    if _cached is None:
        try:
            _cached = choose()
        except Exception:
            _cached = choose({"vendor": "none", "name": "unknown", "vram_gb": 0.0})
    return _cached


if __name__ == "__main__":
    print(json.dumps(current(), indent=1))
