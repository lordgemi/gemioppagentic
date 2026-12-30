"""A problem report to paste to whoever helps: is the AI on the graphics card,
how fast is it, what does Ollama say. No chat text, no user name."""
import json
import os
import platform
import re
import subprocess
import time
import urllib.request

_NO_WINDOW = 0x08000000


def _get(url, body=None, timeout=10):
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _speed(url, model):
    d = _get(url + "/api/chat", {"model": model, "stream": False, "think": False, "keep_alive": "-1m",
                                 "messages": [{"role": "user", "content": "Count from 1 to 30."}],
                                 "options": {"num_predict": 60, "temperature": 0}}, timeout=180)
    s = lambda k: d.get(k, 0) / 1e9
    return (f"{d.get('eval_count', 0) / max(1e-6, s('eval_duration')):.0f} words(tokens)/s, "
            f"load {s('load_duration'):.1f}s, total {s('total_duration'):.1f}s")


def report(settings, version, url):
    out = []

    def part(title, fn):
        try:
            out.append(f"{title}: {fn()}")
        except Exception as e:
            out.append(f"{title}: FAILED {type(e).__name__}: {e}")

    def cards():
        import gpu_profile
        return "; ".join(f'{g["name"]} {g["vram_gb"]} GB' for g in (gpu_profile._registry() or []))

    def smi():
        return subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.used,memory.total,"
                               "utilization.gpu,pstate", "--format=csv,noheader"], capture_output=True,
                              text=True, timeout=10, creationflags=_NO_WINDOW).stdout.strip()

    def loaded():
        rows = _get(url + "/api/ps").get("models", [])
        return "; ".join(f'{m["name"]} {m["size_vram"] / 2**30:.1f} of {m["size"] / 2**30:.1f} GB on the graphics card'
                         for m in rows) or "none"

    def counters():
        from agentic import vram
        card, pids = vram.Counters().sample()
        rows = []
        for p, b in pids.items():
            m = re.search(r"(?:--model|\s-m)[\s=].*?sha256-([0-9a-f]{8})", vram.command_line(p))
            if m:
                rows.append(f"model {m.group(1)} {b / 2**30:.1f} GB")
        return f"whole card {card / 2**30:.1f} GB; " + "; ".join(rows)

    def ollama_procs():
        t = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=15,
                           creationflags=_NO_WINDOW).stdout
        return ", ".join(re.findall(r'"((?:ollama|llama)[^"]*)"', t, re.I)) or "none"

    def log():
        both = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ollama_server.log"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Ollama", "server.log")]
        path = max((p for p in both if os.path.exists(p)), key=os.path.getmtime)    # the one in use
        with open(path, encoding="utf-8", errors="replace") as f:
            rows = [x.strip() for x in f if re.search(
                r"inference compute|offloaded \d|gpu memory|started in|level=(WARN|ERROR)|"
                r"unable|fail|loaded \w+ backend|buffer size", x)]
        age = (time.time() - os.path.getmtime(path)) / 60
        return f"(written {age:.0f} min ago)\n  " + "\n  ".join(x[:260] for x in rows[-45:])

    def slow():
        import review_log
        keep = []
        with open(review_log.path(), encoding="utf-8", errors="replace") as f:
            for x in f:
                try:
                    d = json.loads(x)
                except ValueError:
                    continue
                if any(k in json.dumps(d)[:200] for k in ("slow_read", "slow_translation", "model_on_cpu",
                                                         "load_failed", "agentic_error")):
                    keep.append(json.dumps({k: str(v)[-300:] for k, v in d.items()}))
        return "\n  " + "\n  ".join(keep[-15:])

    out.append(f"NAG-Translate {version}, Windows {platform.version()}, {time.strftime('%Y-%m-%d %H:%M')}")
    part("Mode", lambda: "gaming" if settings.GAMING_MODE else "normal")
    part("Hotkeys", lambda: f"lock [{settings.HOTKEY}] typing [{settings.HOTKEY_TYPE}]")
    part("Chat box", lambda: settings.CAPTURE_REGION)
    part("Graphics cards", cards)
    part("nvidia-smi", smi)
    part("Ollama version", lambda: _get(url + "/api/version")["version"])
    part("Ollama programs", ollama_procs)
    part("Ollama settings", lambda: {k: v for k, v in os.environ.items()
                                     if k.startswith(("OLLAMA", "CUDA", "HIP", "GGML"))})
    part("Loaded before the test", loaded)
    mt = settings.GAMING_TRANSLATOR if settings.GAMING_MODE else settings.AGENT_TRANSLATOR
    part("Speed, reader", lambda: _speed(url, settings.VISION_MODEL))
    part("Speed, translator", lambda: _speed(url, mt))
    part("Loaded after the test", loaded)
    part("Video memory (Windows)", counters)
    part("Slow or failed", slow)
    part("Ollama log", log)
    text = "\n".join(out)
    home = os.path.basename(os.path.expanduser("~"))
    return re.sub(r"(?i)(users[\\/]+)" + re.escape(home), r"\1me", text) if home else text
