"""READER bake-off: how accurately does each reader transcribe chat screenshots?

Readers:
  paddle            GemiOppa's current PaddleOCR (bundled Korean model, 2x upscale)
  <ollama model>    a vision model asked to transcribe the image verbatim

Scoring is per ground-truth line, on "username + message" with spaces and
colons removed (so layout differences don't count, only characters do):
  acc     1 - edit_distance / truth_chars, after matching each truth line to
          its best unused output line
  missed  truth lines whose best match is < 50% similar
  extra   output lines matched to nothing (invented, duplicated or split)
Also reports accuracy per language and seconds per screenshot.

usage: python bench/reader_bench.py <reader> [<reader> ...]
"""
import base64
import io
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
SCREENS = os.path.join(HERE, "screens")
URL = "http://127.0.0.1:11434"

PROMPT = ("This is a screenshot of a live-stream chat. Transcribe every chat "
          "message exactly as written, one per line, as `username: message`. "
          "Keep the original language and characters. Do not translate, "
          "correct, explain or skip anything. Output only the lines.")


def norm(s):
    return re.sub(r"[\s:：]+", "", s or "")


def edit(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def score(truth, lines):
    outs = [norm(l) for l in lines if norm(l)]
    used = set()
    rows = []
    for user, msg, lang in truth:
        g = norm(user + msg)
        best, bi = None, None
        for i, o in enumerate(outs):
            if i in used:
                continue
            d = edit(g, o)
            if best is None or d < best:
                best, bi = d, i
        if bi is None:
            best = len(g)
        sim = 1 - best / max(1, len(g))
        if bi is not None and sim >= 0.5:
            used.add(bi)
        rows.append({"lang": lang, "truth": user + ": " + msg, "edits": best,
                     "chars": len(g), "missed": sim < 0.5,
                     "read": outs[bi] if bi is not None and sim >= 0.5 else None})
    extra = len(outs) - len(used)
    return rows, extra


# ---------------------------------------------------------------- readers
def read_paddle(img):
    import numpy as np
    import languages
    import ocr
    from PIL import Image
    lang = languages.DEFAULT
    w, h = img.size
    big = img.resize((w * 2, h * 2), Image.LANCZOS)
    boxes = []
    for res in ocr._get_ocr(lang).predict(np.array(big)):
        for text, sc, box in zip(res.get("rec_texts", []) or [],
                                 res.get("rec_scores", []) or [],
                                 res.get("rec_boxes") if res.get("rec_boxes") is not None else []):
            if (text or "").strip() and sc >= 0.15:
                boxes.append(((float(box[1]) + float(box[3])) / 2, float(box[0]), text.strip()))
    return ocr._group_into_lines(boxes, 12)


def read_ollama(model, img, prompt=PROMPT):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    body = {"model": model, "stream": False, "keep_alive": "10m",
            "think": False,
            "options": {"temperature": 0, "num_predict": 600},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(buf.getvalue()).decode()]}]}
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        text = json.loads(r.read())["message"]["content"]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = text.replace("```", "")
    return [l.strip(" -*`") for l in text.splitlines() if l.strip()]


def run(reader):
    from PIL import Image
    truth = json.load(open(os.path.join(SCREENS, "truth.json"), encoding="utf-8"))
    all_rows, extra_total, secs, raw = [], 0, [], {}
    for i, (sid, lines) in enumerate(sorted(truth.items())):
        img = Image.open(os.path.join(SCREENS, sid + ".png")).convert("RGB")
        t0 = time.perf_counter()
        try:
            out = read_paddle(img) if reader == "paddle" else read_ollama(reader, img)
        except Exception as e:
            out = []
            print(f"  {sid}: ERROR {e}", flush=True)
        dt = time.perf_counter() - t0
        if i > 0:            # first image includes model load
            secs.append(dt)
        rows, extra = score(lines, out)
        all_rows += rows
        extra_total += extra
        raw[sid] = out
    chars = sum(r["chars"] for r in all_rows)
    edits = sum(min(r["edits"], r["chars"]) for r in all_rows)
    by_lang = {}
    for r in all_rows:
        b = by_lang.setdefault(r["lang"], [0, 0])
        b[0] += min(r["edits"], r["chars"])
        b[1] += r["chars"]
    summary = {
        "reader": reader,
        "accuracy": round(1 - edits / chars, 4),
        "missed": sum(r["missed"] for r in all_rows),
        "extra": extra_total,
        "lines": len(all_rows),
        "sec_per_image": round(sum(secs) / max(1, len(secs)), 2),
        "by_lang": {k: round(1 - e / c, 3) for k, (e, c) in sorted(by_lang.items())},
    }
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", reader)
    with open(os.path.join(HERE, "results", f"reader_{name}.json"), "w",
              encoding="utf-8") as f:
        json.dump({"summary": summary, "rows": all_rows, "raw": raw}, f,
                  ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


if __name__ == "__main__":
    for r in sys.argv[1:]:
        run(r)
