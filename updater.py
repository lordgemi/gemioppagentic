"""NAG-Translate self-update from github.com/lordgemi/gemioppagentic.

- An installed copy (Setup.exe / install.ps1) downloads the newest main
  branch and replaces the app's files. Never touched: settings.json, the
  learned slang (channels/), the Python environment (.venv, runtime/), logs,
  and the AI models (those live in Ollama, not in the app folder).
- A git checkout (the developer's working copy) updates with
  `git pull --ff-only`, and refuses when local changes would be overwritten.

Run update() on a background thread; progress goes to the `status` callback.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

REPO = "lordgemi/gemioppagentic"
_API = f"https://api.github.com/repos/{REPO}/commits/main"
_ZIP = "https://github.com/" + REPO + "/archive/{sha}.zip"
_UA = {"User-Agent": "NAG-Translate-Updater", "Accept": "application/vnd.github+json"}
_STAMP = "installed_version.json"

# Never replaced by an update (top-level names in the app folder).
_KEEP = {".venv", "runtime", "channels", "settings.json", "review_log.jsonl",
         "install.log", "agentic_hang.log", "problem_report.txt", "ollama_server.log", _STAMP, ".git", "__pycache__"}
_KEEP_PATHS = ("bench/real/", "bench/results/")


def _get(url, timeout=45, headers=_UA):
    """Python's download first; if its certificate check fails (some PCs'
    Python can't verify GitHub's certificate chain), Windows' own curl.exe,
    which uses the Windows certificate store."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:
        if "CERTIFICATE" not in str(e).upper() and "SSL" not in str(e).upper():
            raise
    cmd = ["curl.exe", "-fsSL", "--max-time", str(int(timeout))]
    for k, v in headers.items():
        cmd += ["-H", f"{k}: {v}"]
    r = subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 15, **_no_window())
    if r.returncode != 0:
        raise RuntimeError("download failed: " + r.stderr.decode("utf-8", "replace")[-200:])
    return r.stdout


def _no_window():
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}   # CREATE_NO_WINDOW


def _git(app_dir, *args):
    return subprocess.run(["git", "-C", app_dir, *args], capture_output=True, text=True,
                          timeout=120, **_no_window())


def _is_checkout(app_dir):
    return os.path.isdir(os.path.join(app_dir, ".git"))


def latest():
    """(sha, date, title) of the newest version on GitHub."""
    data = json.loads(_get(_API, timeout=20).decode("utf-8"))
    c = data.get("commit") or {}
    return (data["sha"], (c.get("committer") or {}).get("date", "")[:10],
            (c.get("message") or "").splitlines()[0][:80])


def installed(app_dir):
    """sha of what is installed here, or None when unknown."""
    if _is_checkout(app_dir):
        r = _git(app_dir, "rev-parse", "HEAD")
        return r.stdout.strip() or None
    try:
        return json.load(open(os.path.join(app_dir, _STAMP), encoding="utf-8")).get("sha")
    except (OSError, ValueError):
        return None


def check(app_dir):
    """(update_available, message) without changing anything."""
    sha, date, title = latest()
    mine = installed(app_dir)
    if mine == sha:
        return False, f"up to date ({sha[:7]}, {date})"
    return True, f"update available: {title} ({date})"


def _apply_zip(app_dir, sha, status):
    status("downloading the new version…")
    blob = _get(_ZIP.format(sha=sha), timeout=120, headers={"User-Agent": _UA["User-Agent"]})
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = [n for n in zf.namelist() if not n.endswith("/")]
    prefix = names[0].split("/", 1)[0] + "/"                 # GitHub's <repo>-<sha>/ folder
    if prefix + "main.py" not in names or prefix + "agentic/pipeline.py" not in names:
        raise RuntimeError("the download isn't a NAG-Translate build (main.py missing)")
    old_req = _read(os.path.join(app_dir, "requirements.txt"))
    status("installing the new version…")
    for n in names:
        rel = n[len(prefix):]
        top = rel.split("/", 1)[0]
        if top in _KEEP or rel.startswith(_KEEP_PATHS):
            continue
        dest = os.path.join(app_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with zf.open(n) as src, open(dest + ".new", "wb") as out:
            shutil.copyfileobj(src, out)
        os.replace(dest + ".new", dest)
    if _read(os.path.join(app_dir, "requirements.txt")) != old_req:
        status("updating Python packages…")
        py = os.path.join(app_dir, ".venv", "Scripts", "python.exe")
        if os.path.exists(py):
            r = subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                                "-r", os.path.join(app_dir, "requirements.txt")],
                               capture_output=True, text=True, timeout=1800, **_no_window())
            if r.returncode != 0:
                raise RuntimeError("Python packages failed to update: " + r.stderr[-300:])
    with open(os.path.join(app_dir, _STAMP), "w", encoding="utf-8") as f:
        json.dump({"sha": sha}, f)


def _read(path):
    try:
        return open(path, encoding="utf-8").read()
    except OSError:
        return None


def update(app_dir, status=lambda m: None):
    """Install the newest version. Returns a short description, or raises
    with a plain-language reason (nothing is half-changed on a failed download)."""
    status("checking GitHub…")
    sha, date, title = latest()
    if installed(app_dir) == sha:
        raise RuntimeError(f"already up to date ({date})")
    if _is_checkout(app_dir):
        dirty = _git(app_dir, "status", "--porcelain", "--untracked-files=no").stdout.strip()
        if dirty:
            raise RuntimeError("this is a working copy with local changes; update it with git")
        status("pulling the new version…")
        r = _git(app_dir, "pull", "--ff-only", "origin", "main")
        if r.returncode != 0:
            raise RuntimeError("git pull failed: " + (r.stderr or r.stdout)[-200:])
    else:
        _apply_zip(app_dir, sha, status)
    return f"{title} ({date})"


def relaunch(app_dir):
    """Start a fresh copy of the app (the caller then closes this one)."""
    kwargs = {"cwd": app_dir, "close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008          # DETACHED_PROCESS
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        w = exe[:-len("python.exe")] + "pythonw.exe"   # no console window
        exe = w if os.path.exists(w) else exe
    subprocess.Popen([exe, os.path.join(app_dir, "main.py"), "--restarted"], **kwargs)
