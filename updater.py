"""Self-update from the GitHub repo, then relaunch.

Prefers the latest Release asset; falls back to the main branch zipball when
the repo has no releases yet (which is the case today). Only files the app
actually owns are replaced — settings.json and the venv are never touched, so
a user's room/region/appearance survive an update.

Run on a background thread; report progress through the `status` callback.
"""

import io
import os
import re
import sys
import json
import zipfile
import subprocess
import urllib.request
import urllib.error

REPO = "lordgemi/gemioppa"
_RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
_BRANCH_ZIP = f"https://github.com/{REPO}/archive/refs/heads/main.zip"
_UA = {"User-Agent": "GemiOppa-Updater"}

# Files an update may replace. settings.json is deliberately absent.
# Keep this in sync when adding a module, or a source update will silently
# ship a half-updated app (the new file simply never arrives).
_APP_FILES = {
    "config.py", "settings.py", "translator.py", "ocr.py", "gui.py",
    "main.py", "updater.py", "bootstrap.py", "setup_window.py",
    "review_log.py", "ko_testset.py", "languages.py", "spacing.py",
    "gtranslate.py", "foreign.py",
    "requirements.txt", "README.md",
}
# The zip must contain these to count as a real build of this app.
# languages.py is REQUIRED, not optional: ocr.py, main.py and gui.py all
# import it, so a zip without it installs an app that dies on startup.
_REQUIRED = {"main.py", "gui.py", "translator.py", "ocr.py", "languages.py",
             "spacing.py", "gtranslate.py", "foreign.py"}

# Bundled OCR weights live in a subfolder, so they can't be matched by
# basename like the modules above. Members under this prefix are copied with
# their relative path intact. (The frozen path doesn't need this — it
# robocopies the whole extracted folder.)
_APP_DIRS = ("models/",)


def _get(url, timeout=45):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _latest_release_zip():
    """(url, version) of the newest release asset, or (None, None)."""
    try:
        data = json.loads(_get(_RELEASES_API, timeout=20).decode("utf-8"))
    except Exception:
        return None, None
    tag = data.get("tag_name") or data.get("name")
    # Pick the HIGHEST VERSION asset, not the first one listed. A release can
    # legitimately carry several builds — ours briefly had v1.8.0 and v1.12.0
    # side by side — and "first in the JSON" is upload order, which would have
    # installed whichever happened to be listed first. Falls back to the most
    # recently updated asset when no version is parseable from the name.
    zips = [a for a in data.get("assets", [])
            if str(a.get("name", "")).lower().endswith(".zip")]
    if zips:
        def rank(a):
            m = re.search(r"(\d+(?:\.\d+)*)", str(a.get("name", "")))
            ver = tuple(int(x) for x in m.group(1).split(".")) if m else ()
            return (ver, str(a.get("updated_at") or ""))
        best = max(zips, key=rank)
        m = re.search(r"(\d+(?:\.\d+)*)", str(best.get("name", "")))
        # Report the version from the FILENAME when there is one: the tag is
        # hand-typed and drifts (ours read "v1.0" while holding v1.12.0).
        return best.get("browser_download_url"), (m.group(1) if m else tag)
    if data.get("zipball_url"):
        return data["zipball_url"], tag
    return None, None


# GemiOppagentic is a separate copy of GemiOppa. Its repo/release feed would
# be GemiOppa's, and "updating" from there would overwrite every agentic file
# with the original app. Until this copy has its own release feed, updating is
# switched off at the one entry point the Update button uses.
UPDATES_DISABLED = True


def check_only():
    """Report what an update would install, without changing anything."""
    if UPDATES_DISABLED:
        return "updates are off in GemiOppagentic (separate copy of GemiOppa)"
    url, tag = _latest_release_zip()
    if url:
        return f"latest release: {tag}"
    return "no releases yet — will update from the main branch"


_STAGING = "_update_staging"
_SWAP_BAT = "_apply_update.bat"


def _is_frozen():
    return getattr(sys, "frozen", False)


def _update_frozen(app_dir, blob, status):
    """A PyInstaller build can't be updated by dropping .py files in — the
    code is compiled into the bundle, so that would silently do nothing.
    Instead stage the new build beside the app and leave a batch file that
    swaps it in once this process has exited (Windows won't let a running
    exe overwrite itself).
    """
    import shutil
    staging = os.path.join(app_dir, _STAGING)
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    status("extracting...")
    zf = zipfile.ZipFile(io.BytesIO(blob))
    zf.extractall(staging)

    # The zip should contain the built app folder; find whatever level the
    # .exe actually sits at and treat that as the root to copy from.
    exe_root = None
    for root, _dirs, files in os.walk(staging):
        if any(f.lower().endswith(".exe") for f in files):
            exe_root = root
            break
    if exe_root is None:
        shutil.rmtree(staging, ignore_errors=True)
        raise RuntimeError(
            "that release has no .exe in it — for the app build, upload a zip "
            "of the whole GemiOppa folder as the release asset")

    target_exe = os.path.basename(sys.executable)
    bat = os.path.join(app_dir, _SWAP_BAT)
    # /E keeps subfolders, /IS overwrites same-size files. No /MIR on purpose:
    # it would delete settings.json, which the update must never touch.
    with open(bat, "w", encoding="ascii") as f:
        f.write(
            "@echo off\r\n"
            # ping, NOT `timeout`: timeout reads the console for a keypress and
            # exits instantly with "Input redirection is not supported" once
            # the batch runs windowless (which it now does). It would skip the
            # wait entirely, so robocopy would start while the old .exe is
            # still running and holding its own file open. ping -n 4 is ~3s
            # and needs no console input.
            "ping -n 4 127.0.0.1 >nul\r\n"
            # /R:10 /W:1 because robocopy's DEFAULT is a million retries 30
            # seconds apart — if anything is still locked, an update would
            # appear to hang forever instead of failing in a few seconds.
            f'robocopy "{exe_root}" "{app_dir}" /E /IS /NFL /NDL /NJH /NJS /NP'
            f' /R:10 /W:1 >nul 2>&1\r\n'
            f'rmdir /s /q "{staging}"\r\n'
            f'start "" "{os.path.join(app_dir, target_exe)}"\r\n'
            'del "%~f0"\r\n')
    return bat


def update(app_dir, status=lambda m: None):
    """Download and apply. Returns a version string (or None). Raises before
    touching any file if the download isn't a usable build."""
    if UPDATES_DISABLED:
        raise RuntimeError("updates are off in GemiOppagentic: the update feed "
                           "is the original GemiOppa's and would overwrite this copy")
    url, tag = _latest_release_zip()
    if url:
        status(f"downloading {tag or 'latest release'}...")
    else:
        status("no release found — downloading main branch...")
        url, tag = _BRANCH_ZIP, "main"

    try:
        blob = _get(url)
    except Exception as e:
        raise RuntimeError(f"download failed: {e}") from e

    if blob[:2] != b"PK":
        raise RuntimeError("that download wasn't a .zip — check the repo is public")
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as e:
        raise RuntimeError("downloaded file isn't a valid .zip") from e

    if _is_frozen():
        _update_frozen(app_dir, blob, status)
        return tag or "latest"

    # Map basename -> member, tolerating GitHub's <repo>-<sha>/ wrapper folder.
    members = {}
    for n in zf.namelist():
        if n.endswith("/"):
            continue
        base = os.path.basename(n)
        if base in _APP_FILES:
            members[base] = n
            continue
        # Strip GitHub's "<repo>-<sha>/" wrapper, then keep anything living
        # under a bundled-data folder at its own relative path.
        rel = n.split("/", 1)[1] if "/" in n else n
        for prefix in _APP_DIRS:
            if rel.startswith(prefix):
                members[rel] = n
                break
    missing = _REQUIRED - members.keys()
    if missing:
        raise RuntimeError(
            "that zip doesn't look like GemiOppa (missing " + ", ".join(sorted(missing)) + ")")

    new_version = None
    try:
        txt = zf.read(members["config.py"]).decode("utf-8", "ignore")
        m = re.search(r'^VERSION\s*=\s*["\']([^"\']+)', txt, re.M)
        if m:
            new_version = m.group(1)
    except KeyError:
        pass

    status("installing...")
    for rel, member in members.items():
        dest = os.path.join(app_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(zf.read(member))
    return new_version or tag


def relaunch(app_dir):
    """Restart the app, working both as a frozen .exe and from source.

    When a frozen update was staged, hand off to the swap batch instead: it
    waits for this process to die, copies the new build in, and starts it.
    """
    kwargs = {"cwd": app_dir, "close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008  # DETACHED_PROCESS
    bat = os.path.join(app_dir, _SWAP_BAT)
    if _is_frozen() and os.path.exists(bat):
        # CREATE_NO_WINDOW, *not* DETACHED_PROCESS. Detaching a console
        # program from its parent's console makes Windows give it a BRAND NEW
        # one — which is the black cmd window that flashed up over the game
        # during an update. CREATE_NO_WINDOW gives it a console that is never
        # displayed. The two flags are mutually exclusive, so this replaces
        # rather than adds. The batch still outlives us: a Windows child is
        # not killed when its parent exits.
        kwargs["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
        subprocess.Popen(["cmd", "/c", bat],
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kwargs)
        return
    if _is_frozen():
        subprocess.Popen([sys.executable], **kwargs)
    else:
        subprocess.Popen([sys.executable, os.path.join(app_dir, "main.py")], **kwargs)
