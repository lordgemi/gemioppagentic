"""Records the lines the pipeline probably got wrong, for later review.

Why: every real accuracy win in this project came from REAL data — a single
screenshot of live chat exposed that ㄱㅅ ("thanks") was being translated as
"BS. Stop talking nonsense.", which no amount of inventing test cases would
have found. This makes that loop repeatable: play a session, then look at
what it flagged and fix the glossary against actual failures instead of
guesses.

Deliberately cheap and boring — one JSON object per line, appended, capped by
line count. It is a diagnostic aid, not app state: if anything here fails it
must never disturb translation, so every entry point swallows its own errors.
"""

import json
import os
import time

from settings import app_dir

_MAX_LINES = 2000          # keep the file reviewable, and bounded on disk
_PATH = None


def path():
    global _PATH
    if _PATH is None:
        _PATH = os.path.join(app_dir(), "review_log.jsonl")
    return _PATH


def _trim_if_needed(p):
    try:
        if not os.path.exists(p):
            return
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) <= _MAX_LINES:
            return
        with open(p, "w", encoding="utf-8") as f:
            f.writelines(lines[-_MAX_LINES // 2:])   # keep the recent half
    except Exception:
        pass


def record(kind, **fields):
    """kind: 'low_ocr_confidence' | 'untranslated' | 'echoed'."""
    try:
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind}
        entry.update(fields)
        p = path()
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _trim_if_needed(p)
    except Exception:
        pass       # diagnostics must never break translation


def summarise(limit=40):
    """Human-readable digest, newest last. Returns '' when there's nothing."""
    p = path()
    if not os.path.exists(p):
        return ""
    try:
        with open(p, "r", encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except Exception:
        return ""
    if not rows:
        return ""
    counts = {}
    for r in rows:
        counts[r.get("kind", "?")] = counts.get(r.get("kind", "?"), 0) + 1
    out = ["counts: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())), ""]
    for r in rows[-limit:]:
        kind = r.get("kind")
        if kind == "low_ocr_confidence":
            out.append(f"[{r.get('t')}] OCR {r.get('confidence')}: {r.get('text')!r}")
        elif kind == "untranslated":
            out.append(f"[{r.get('t')}] {r.get('direction')} left untranslated: "
                       f"{r.get('source')!r} -> {r.get('output')!r}")
        else:
            out.append(f"[{r.get('t')}] {kind}: {r}")
    return "\n".join(out)
