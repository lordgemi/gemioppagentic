"""Live video memory, read from Windows' own counters (the numbers Task
Manager shows), so it works the same on NVIDIA and AMD. GB here is 1024^3,
like Task Manager."""
import ctypes
import json
import re
import threading
import time
import urllib.request
from ctypes import wintypes as W

GB = 1024 ** 3


class _Value(ctypes.Structure):
    _fields_ = [("status", W.DWORD), ("large", ctypes.c_longlong)]


class _Item(ctypes.Structure):
    _fields_ = [("name", W.LPWSTR), ("value", _Value)]


class Counters:
    """Dedicated video memory: the whole card, and per process."""

    def __init__(self):
        self._pdh = ctypes.WinDLL("pdh")
        self._q = ctypes.c_void_p()
        self._pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._q))
        self._card = self._add(r"\GPU Adapter Memory(*)\Dedicated Usage")
        self._proc = self._add(r"\GPU Process Memory(*)\Dedicated Usage")

    def _add(self, path):
        c = ctypes.c_void_p()
        self._pdh.PdhAddEnglishCounterW(self._q, path, 0, ctypes.byref(c))
        return c

    def _read(self, counter):
        size, n = W.DWORD(0), W.DWORD(0)
        get = self._pdh.PdhGetFormattedCounterArrayW
        get(counter, 0x400, ctypes.byref(size), ctypes.byref(n), None)      # 0x400: 64-bit
        if not size.value:
            return []
        buf = ctypes.create_string_buffer(size.value)
        if get(counter, 0x400, ctypes.byref(size), ctypes.byref(n), buf):
            return []
        return [(i.name, max(0, i.value.large))
                for i in ctypes.cast(buf, ctypes.POINTER(_Item))[:n.value]]

    def sample(self):
        """-> (bytes used on the busiest card, {pid: bytes})"""
        self._pdh.PdhCollectQueryData(self._q)
        card = max((v for _n, v in self._read(self._card)), default=0)
        pids = {}
        for name, v in self._read(self._proc):
            m = re.match(r"pid_(\d+)", name or "")
            if m:
                pids[int(m.group(1))] = pids.get(int(m.group(1)), 0) + v
        return card, pids


class _UStr(ctypes.Structure):
    _fields_ = [("length", W.USHORT), ("maximum", W.USHORT), ("buffer", ctypes.c_void_p)]


def command_line(pid):
    """A process's command line, or '' (gone, or not ours to read)."""
    k, nt = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
    k.OpenProcess.restype = W.HANDLE
    h = k.OpenProcess(0x1000, False, pid)            # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, need = ctypes.create_string_buffer(65536), W.ULONG(0)
        if nt.NtQueryInformationProcess(W.HANDLE(h), 60, buf, len(buf), ctypes.byref(need)):
            return ""
        s = _UStr.from_buffer(buf)
        return ctypes.wstring_at(s.buffer, s.length // 2)
    finally:
        k.CloseHandle(W.HANDLE(h))


class Monitor:
    """Calls back(card_bytes, {model: bytes}) twice a second. Each loaded
    model runs in its own Ollama process, so its memory is read directly,
    also while it is still loading."""

    def __init__(self, url, models, back, every=0.5):
        self.url, self.models, self.back, self.every = url, list(models), back, every
        self._files, self._pids, self._ps = {}, {}, {}
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stop.set()

    def _learn_files(self):
        """Which model file (sha256) belongs to which model name."""
        for m in self.models:
            if m in self._files.values():
                continue
            try:
                req = urllib.request.Request(self.url.rstrip("/") + "/api/show",
                                             json.dumps({"model": m}).encode(),
                                             {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=3) as r:
                    text = json.loads(r.read()).get("modelfile", "")
                for sha in re.findall(r"^FROM .*sha256-([0-9a-f]{64})", text, re.M):
                    self._files.setdefault(sha, m)
            except Exception:
                pass

    def _loaded(self):
        """{model: video memory} as Ollama itself reports it."""
        try:
            with urllib.request.urlopen(self.url.rstrip("/") + "/api/ps", timeout=3) as r:
                return {m["name"].removesuffix(":latest"): int(m.get("size_vram") or 0)
                        for m in json.loads(r.read()).get("models", [])}
        except Exception:
            return {}

    def _run(self):
        try:
            c = Counters()
        except Exception:
            return
        next_learn = next_ps = 0.0
        while not self._stop.is_set():
            try:
                if len(set(self._files.values())) < len(self.models) and time.monotonic() > next_learn:
                    self._learn_files()
                    next_learn = time.monotonic() + 5
                card, pids = c.sample()
                self._pids = {p: self._pids.get(p) for p in pids}
                out = dict.fromkeys(self.models, 0)
                for p, used in pids.items():
                    if self._pids[p] is None:
                        line = command_line(p)
                        # the first file after --model; its path may have spaces in it
                        m = re.search(r"(?:--model|\s-m)[\s=].*?sha256-([0-9a-f]{64})", line)
                        # not readable yet (just started): ask again next time
                        self._pids[p] = m.group(1) if m else ("" if line else None)
                    name = self._files.get(self._pids[p])
                    if name:
                        out[name] += used
                missing = [m for m in self.models if not out[m]]
                if missing:
                    if time.monotonic() > next_ps:      # no process found for it: is it really not loaded?
                        self._ps = self._loaded()
                        next_ps = time.monotonic() + 2
                    for m in missing:
                        out[m] = self._ps.get(m, 0)
                self.back(card, out)
            except Exception:
                pass
            self._stop.wait(self.every)
