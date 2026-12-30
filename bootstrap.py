"""First-run setup: get Ollama and the translation model in place, unattended.

The app needs three things that aren't in the .exe: the Ollama runtime, the
base model, and a locally re-tagged copy of it (the published tag ships a
broken chat template — see ocr.py/config.py). This module checks each, fixes
what's missing, and reports progress through a callback so the UI can show it.

Everything here is idempotent: on an already-set-up machine every step is a
fast no-op, so it's safe to run at every launch.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
import urllib.error

# 127.0.0.1 rather than "localhost": the latter resolves to IPv6 ::1 first,
# which Ollama doesn't listen on, costing ~2s per request. See config.py.
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_INSTALLER = "https://ollama.com/download/OllamaSetup.exe"

# What we need present, and how to build it if it isn't.
BASE_MODEL = "maternion/hy-mt2:7b"
FIXED_MODEL = "hy-mt2-fixed:7b"

# The HY template, built from code points so this file stays ASCII-safe.
_VBAR = chr(0xFF5C)
_USC = chr(0x2581)
HY_TEMPLATE = (
    f"<{_VBAR}hy_begin{_USC}of{_USC}sentence{_VBAR}>"
    "{{ if .System }}{{ .System }}"
    f"<{_VBAR}hy_place{_USC}holder{_USC}no{_USC}3{_VBAR}>"
    "{{ end }}{{ if .Prompt }}"
    f"<{_VBAR}hy_User{_VBAR}>"
    "{{ .Prompt }}{{ end }}"
    f"<{_VBAR}hy_Assistant{_VBAR}>"
)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class SetupError(Exception):
    pass


def _api(path, payload=None, timeout=10):
    url = f"{OLLAMA_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def server_up(timeout=3):
    try:
        _api("/api/tags", timeout=timeout)
        return True
    except Exception:
        return False


def find_ollama():
    """Path to ollama.exe, or None. Checks PATH then the default install dir —
    right after a fresh install it is NOT yet on this process's PATH."""
    from shutil import which
    found = which("ollama")
    if found:
        return found
    candidates = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Ollama", "ollama.exe"),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return None


def _download(url, dest, report, label):
    """Download with percentage progress."""
    def hook(block, block_size, total):
        if total > 0:
            pct = min(100, block * block_size * 100 // total)
            report(f"{label} {pct}%")
    urllib.request.urlretrieve(url, dest, reporthook=hook)


def ensure_ollama(report):
    """Install Ollama if absent. Returns the exe path."""
    exe = find_ollama()
    if exe:
        report("Ollama found.")
        return exe

    report("Downloading Ollama (about 1 GB, one time only)...")
    dest = os.path.join(os.environ.get("TEMP", "."), "OllamaSetup.exe")
    try:
        _download(OLLAMA_INSTALLER, dest, report, "Downloading Ollama")
    except Exception as e:
        raise SetupError(f"couldn't download Ollama: {e}") from e

    report("Installing Ollama...")
    try:
        # /VERYSILENT is the Inno Setup silent switch Ollama's installer uses;
        # if the flag is ever dropped the installer just shows its own UI,
        # which still completes the job rather than failing outright.
        # creationflags matters even for a "/VERYSILENT" installer: without it
        # the child gets its own console, which on Windows 11 surfaces as a
        # Windows Terminal window popping up over the game. Every spawn in
        # this app passes _NO_WINDOW for that reason — see ensure_server below
        # and relaunch() in updater.py.
        subprocess.run([dest, "/VERYSILENT", "/NORESTART"], timeout=900,
                       creationflags=_NO_WINDOW)
    except Exception as e:
        raise SetupError(f"Ollama install failed: {e}") from e

    for _ in range(30):
        exe = find_ollama()
        if exe:
            return exe
        time.sleep(1)
    raise SetupError("Ollama installed but couldn't be located — restart the app.")


def _serve(exe):
    """Start Ollama's server. Its log goes next to the app: it says why a
    graphics card isn't used (see agentic/diagnose.py)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ollama_server.log")
    try:
        out = open(path, "w", encoding="utf-8")
    except OSError:
        out = subprocess.DEVNULL
    try:
        subprocess.Popen([exe, "serve"], creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL,
                         stdout=out, stderr=subprocess.STDOUT)
    finally:
        if out is not subprocess.DEVNULL:
            out.close()                       # the server keeps its own handle


def ensure_server(exe, report):
    if server_up():
        return
    report("Starting Ollama...")
    try:
        _serve(exe)
    except Exception as e:
        raise SetupError(f"couldn't start Ollama: {e}") from e
    for _ in range(40):
        if server_up():
            return
        time.sleep(1)
    raise SetupError("Ollama didn't start in time.")


def have_model(name):
    try:
        tags = _api("/api/tags")
    except Exception:
        return False
    return any(m.get("name") == name for m in tags.get("models", []))


def ensure_model(exe, report):
    """Pull the base model and build the template-corrected local tag."""
    if have_model(FIXED_MODEL):
        report("Translation model ready.")
        return

    if not have_model(BASE_MODEL):
        report("Downloading translation model (about 4.6 GB, one time only)...")
        # Stream the pull so we can show progress rather than hanging silently.
        payload = json.dumps({"name": BASE_MODEL, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/pull", data=payload,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=7200) as r:
                for raw in r:
                    if not raw.strip():
                        continue
                    try:
                        msg = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        continue
                    total, done = msg.get("total"), msg.get("completed")
                    if total and done:
                        report(f"Downloading model {done * 100 // total}%")
                    if msg.get("error"):
                        raise SetupError(msg["error"])
        except SetupError:
            raise
        except Exception as e:
            raise SetupError(f"model download failed: {e}") from e

    report("Preparing model...")
    try:
        _api("/api/create", {"model": FIXED_MODEL, "from": BASE_MODEL,
                             "template": HY_TEMPLATE, "stream": False},
             timeout=1800)
    except Exception as e:
        raise SetupError(f"couldn't prepare the model: {e}") from e

    if not have_model(FIXED_MODEL):
        raise SetupError("model preparation didn't produce the expected tag.")
    report("Translation model ready.")


# ----- GemiOppagentic -----------------------------------------------------
# Models the agentic pipeline needs (see config.py): the vision reader/agent,
# the translator, and the gaming-mode translator (built with a fixed template,
# same reason as hy-mt2 above).
AGENTIC_PULL = ["qwen3.5:4b", "hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M"]
HY3_SMALL_BASE = "hf.co/tencent/Hy-MT3-1.8B-GGUF:Q8_0"
HY3_SMALL_FIXED = "hy-mt3-fixed:1.8b"
HY3_TEMPLATE = (f"<{_VBAR}hy_begin{_USC}of{_USC}sentence{_VBAR}>"
                "{{ if .System }}{{ .System }}"
                f"<{_VBAR}hy_place{_USC}holder{_USC}no{_USC}3{_VBAR}>"
                "{{ end }}"
                f"<{_VBAR}hy_User{_VBAR}>{{{{ .Prompt }}}}<{_VBAR}hy_Assistant{_VBAR}>")
# Ollama server settings measured/argued for in AGENTIC_PLAN.md: flash
# attention (same math, faster prompt reading; ignored where unsupported) and
# 3 parallel slots so the reader, agent and learner never queue on one model.
OLLAMA_TUNING = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_NUM_PARALLEL": "3"}


def ensure_tuning(report):
    """Set the Ollama speed settings for this Windows user if they're missing.
    Returns True when something changed (Ollama must restart to use it)."""
    changed = False
    if sys.platform != "win32":
        return False
    import winreg
    tuning = dict(OLLAMA_TUNING)
    try:
        import gpu_profile                 # per-vendor Ollama settings
        prof = gpu_profile.current()
        tuning = prof["ollama"]
        report(f'Graphics card: {prof["gpu"]["name"]} ({prof["gpu"]["vram_gb"]} GB), profile {prof["name"]}')
    except Exception:
        pass
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as k:
        for name, value in tuning.items():
            try:
                cur, _t = winreg.QueryValueEx(k, name)
            except FileNotFoundError:
                cur = None
            if cur is None:              # never override a value the user chose
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
                changed = True
            os.environ.setdefault(name, value if cur is None else cur)
    if changed:
        try:   # tell running programs the environment changed
            import ctypes
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 2, 2000, None)
        except Exception:
            pass
        report("Ollama speed settings applied (flash attention, 3 parallel slots).")
    return changed


def _pull(name, report):
    if have_model(name):
        return
    report(f"Downloading {name}...")
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/pull",
                                     data=json.dumps({"model": name}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=7200) as r:
            for line in r:
                msg = json.loads(line or b"{}")
                if msg.get("error"):
                    raise SetupError(msg["error"])
                total, done = msg.get("total"), msg.get("completed")
                if total and done:
                    report(f"Downloading {name} {done * 100 // total}%")
    except SetupError:
        raise
    except Exception as e:
        raise SetupError(f"download of {name} failed: {e}") from e


def ensure_agentic_models(report):
    for name in AGENTIC_PULL:
        _pull(name, report)
    if not have_model(HY3_SMALL_FIXED):
        _pull(HY3_SMALL_BASE, report)
        _api("/api/create", {"model": HY3_SMALL_FIXED, "from": HY3_SMALL_BASE,
                             "template": HY3_TEMPLATE, "stream": False,
                             "parameters": {"stop": [f"<{_VBAR}hy_place{_USC}holder{_USC}no{_USC}2{_VBAR}>",
                                                     f"<{_VBAR}hy_place{_USC}holder{_USC}no{_USC}8{_VBAR}>"]}},
             timeout=1800)
    report("Agentic models ready.")


def _agentic():
    try:
        import config
        return str(getattr(config, "PIPELINE", "classic")).lower() == "agentic"
    except Exception:
        return False


def run(report=lambda m: None):
    """Full check/repair. Raises SetupError with a user-readable message."""
    exe = ensure_ollama(report)
    ensure_tuning(report)            # before the server starts, so it picks them up
    ensure_server(exe, report)
    ensure_model(exe, report)
    if _agentic():
        ensure_agentic_models(report)
    report("Setup complete.")


def _models_ready():
    if not have_model(FIXED_MODEL):
        return False
    if _agentic():
        return all(have_model(m) for m in AGENTIC_PULL + [HY3_SMALL_FIXED])
    return True


def is_ready():
    """Cheap check used to decide whether to show the setup screen at all."""
    return server_up() and _models_ready()


def quick_start(wait=15):
    """is_ready(), but start a STOPPED Ollama first instead of giving up.

    Ollama's server doesn't always survive a reboot or a sleep, and is_ready()
    then reported "not set up" — so a machine that had been through setup long
    ago was sent back to the setup screen just because nothing was listening
    on 11434. Launching ollama.exe is exactly what setup would have done, so
    do it silently and only show the setup screen when something is really
    MISSING (no Ollama installed, or no model pulled).
    """
    try:
        ensure_tuning(lambda m: None)   # Ollama started below inherits them
    except Exception:
        pass
    if server_up(timeout=2) and _models_ready():
        return True
    exe = find_ollama()
    if not exe:
        return False                      # genuinely not installed
    if not server_up(timeout=2):
        try:
            _serve(exe)
        except Exception:
            return False
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if server_up(timeout=1):
                break
            time.sleep(0.5)
        else:
            return False
    return _models_ready()
