"""READER ROUTING bake-off on the multilingual screenshots (bench/screens2).

Step 1 (collect, cached): every reader reads every line once.
  paddle   detector + Korean recognizer on the whole frame (today's app), and the
           same detected boxes re-read by every other fast Paddle recognizer
           (latin, eslav, thai, arabic, devanagari, zh/ja/en) -> text + score each
  vlm:<m>  a vision model reads each line crop, with token logprobs -> text +
           confidence (min token probability)
Step 2 (strategies): combine the cached reads in different ways and report
  accuracy, lines sent to the vision model, and estimated ms per new line.
  No language is hard-coded anywhere: routing uses only confidences/agreement.

usage: python bench/reader_route.py collect paddle
       python bench/reader_route.py collect vlm qwen3.5:4b
       python bench/reader_route.py report
"""
import base64
import io
import json
import math
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from reader_bench import edit, norm  # noqa: E402

SCREENS = os.path.join(HERE, "screens2")
RES = os.path.join(HERE, "results")
URL = "http://127.0.0.1:11434"
RECS = ["korean_PP-OCRv5_mobile_rec", "latin_PP-OCRv5_mobile_rec", "PP-OCRv5_mobile_rec",
        "eslav_PP-OCRv5_mobile_rec", "th_PP-OCRv5_mobile_rec", "arabic_PP-OCRv5_mobile_rec",
        "devanagari_PP-OCRv5_mobile_rec"]
PROMPT = "Transcribe the chat text in this image exactly. Output only the text."


def truth():
    return json.load(open(os.path.join(SCREENS, "truth.json"), encoding="utf-8"))


def sim(gold, read):
    g, r = norm(gold), norm(read)
    return 1 - min(edit(g, r), len(g)) / max(1, len(g))


def sub_sim(gold, read):
    """How well `gold` appears INSIDE `read` (free skip before/after): used to
    score the message alone, whatever the reader did with the username."""
    g, r = norm(gold), norm(read)
    if not g:
        return 1.0
    prev = [0] * (len(r) + 1)
    for i, cg in enumerate(g, 1):
        cur = [i] + [0] * len(r)
        for j, cr in enumerate(r, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (cg != cr))
        prev = cur
    # penalise junk after the message only lightly; junk is caught by full sim
    return 1 - min(min(prev), len(g)) / len(g)


# ------------------------------------------------------------------ collect
def collect_paddle():
    import numpy as np
    from PIL import Image
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    import languages
    import ocr
    from paddleocr import TextRecognition
    pipe = ocr._get_ocr(languages.DEFAULT)
    recs = {n: TextRecognition(model_name=n, engine="onnxruntime") for n in RECS[1:]}
    out, frame_s, extra_s, nboxes = {}, [], {n: 0.0 for n in RECS[1:]}, 0
    for k, (sid, rows) in enumerate(sorted(truth().items())):
        img = Image.open(os.path.join(SCREENS, sid + ".png")).convert("RGB")
        big = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        arr = np.array(big)
        t0 = time.perf_counter()
        res = list(pipe.predict(arr))[0]
        dt = time.perf_counter() - t0
        if k:
            frame_s.append(dt)
        boxes = []
        for text, sc, b in zip(res["rec_texts"], res["rec_scores"], res["rec_boxes"]):
            x1, y1, x2, y2 = [int(v) for v in b]
            boxes.append({"x": x1 / 2, "x2": x2 / 2, "yc": (y1 + y2) / 4,
                          "reads": {RECS[0]: [text, float(sc)]},
                          "crop": arr[max(0, y1 - 2):y2 + 2, max(0, x1 - 2):x2 + 2]})
        crops = [b["crop"] for b in boxes]
        nboxes += len(crops)
        for n, m in recs.items():
            t0 = time.perf_counter()
            preds = list(m.predict(crops)) if crops else []
            if k:
                extra_s[n] += time.perf_counter() - t0
            for b, p in zip(boxes, preds):
                b["reads"][n] = [p["rec_text"], float(p["rec_score"])]
        lines = []
        small = np.array(img).astype(int)
        bg = small[0, -1]
        for u, msg, lang, top, bot in rows:
            mine = sorted([b for b in boxes if top <= b["yc"] < bot], key=lambda b: b["x"])
            band = np.abs(small[top:bot] - bg).sum(axis=2).max(axis=0) > 60
            cols = np.nonzero(band)[0]
            ink_right = float(cols.max()) if len(cols) else 0.0
            read_right = max([b["x2"] for b in mine if b["reads"][RECS[0]][0].strip()] or [0.0])
            lines.append({"boxes": [b["reads"] for b in mine],
                          "ink_right": ink_right, "read_right": read_right})
        out[sid] = lines
        print(sid, f"{dt:.3f}s", len(boxes), "boxes", flush=True)
    n = max(1, len(frame_s))
    meta = {"frame_s": sum(frame_s) / n, "boxes_per_frame": nboxes / len(out),
            "extra_rec_s_per_frame": {k: v / n for k, v in extra_s.items()}}
    json.dump({"meta": meta, "lines": out}, open(os.path.join(RES, "route_paddle.json"), "w",
              encoding="utf-8"), ensure_ascii=False)
    print(json.dumps(meta, indent=1))


def vlm_read(model, img, scale=1):
    from PIL import Image
    if scale != 1:
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    body = {"model": model, "stream": False, "keep_alive": "10m", "think": False,
            "logprobs": True, "options": {"temperature": 0, "num_predict": 80},
            "messages": [{"role": "user", "content": PROMPT,
                          "images": [base64.b64encode(buf.getvalue()).decode()]}]}
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read())
    wall = time.perf_counter() - t0
    text = re.sub(r"<think>.*?</think>", "", d["message"]["content"], flags=re.S)
    text = " ".join(l.strip(" `") for l in text.splitlines() if l.strip(" `"))
    lps = [t["logprob"] for t in d.get("logprobs") or [] if t["token"].strip()]
    conf = math.exp(min(lps)) if lps else 0.0
    mean = math.exp(sum(lps) / len(lps)) if lps else 0.0
    return text, conf, mean, wall


def collect_vlm(model, scale=1, trim=False):
    import numpy as np
    from PIL import Image
    out, walls = {}, []
    items = sorted(truth().items())
    first = True
    for sid, rows in items:
        img = Image.open(os.path.join(SCREENS, sid + ".png")).convert("RGB")
        lines = []
        for u, msg, lang, top, bot in rows:
            crop = img.crop((0, max(0, top - 2), img.width, min(img.height, bot + 2)))
            if trim:   # drop the empty right side: fewer image tokens
                a = np.array(crop).astype(int)
                cols = np.nonzero(np.abs(a - a[0, -1]).sum(axis=2).max(axis=0) > 60)[0]
                if len(cols):
                    crop = crop.crop((0, 0, min(crop.width, int(cols.max()) + 8), crop.height))
            if first:
                vlm_read(model, crop, scale)      # warm-up
                first = False
            text, conf, mean, wall = vlm_read(model, crop, scale)
            walls.append(wall)
            lines.append({"text": text, "conf": conf, "mean": mean, "wall": wall})
        out[sid] = lines
        print(sid, f"{sum(l['wall'] for l in lines) / len(lines):.3f}s/line", flush=True)
    tag = re.sub(r"[^\w.-]+", "_", model) + (f"_x{scale}" if scale != 1 else "") + ("_trim" if trim else "")
    json.dump({"meta": {"model": model, "scale": scale, "wall_s": sum(walls) / len(walls)},
               "lines": out}, open(os.path.join(RES, f"route_vlm_{tag}.json"), "w",
                                   encoding="utf-8"), ensure_ascii=False)
    print(model, "avg", round(sum(walls) / len(walls), 3), "s/line")


# ------------------------------------------------------------------ strategies
def paddle_line(boxes, mode, thresh=0.0):
    """mode 'ko': Korean recognizer only.  'best': per box, highest-scoring
    recognizer.  'ko+': Korean unless its score < thresh, then best."""
    texts, scores = [], []
    for reads in boxes:
        ko_t, ko_s = reads[RECS[0]]
        if mode == "ko" or (mode == "ko+" and ko_s >= thresh):
            t, s = ko_t, ko_s
        else:
            t, s = max(reads.values(), key=lambda v: v[1])
        texts.append(t)
        scores.append(s)
    return " ".join(texts), (min(scores) if scores else 0.0)


def report():
    T = truth()
    P = json.load(open(os.path.join(RES, "route_paddle.json"), encoding="utf-8"))
    V = {}
    for f in sorted(os.listdir(RES)):
        if f.startswith("route_vlm_"):
            d = json.load(open(os.path.join(RES, f), encoding="utf-8"))
            V[f[10:-5]] = d
    frame_ms = P["meta"]["frame_s"] * 1000 / 8          # per line share of a frame
    extra_ms = sum(P["meta"]["extra_rec_s_per_frame"].values()) * 1000 / 8
    rows = []

    def evaluate(name, pick):
        """pick(sid, i) -> (text, ms_cost, used_vlm)"""
        tot, n, vl, ms, by = 0.0, 0, 0, 0.0, {}
        ua = [0.0]
        bad = 0
        for sid, lines in T.items():
            for i, (u, m, lang, *_r) in enumerate(lines):
                text, cost, used = pick(sid, i)
                s = sub_sim(m, text)          # MESSAGE accuracy (what gets translated)
                tot += s
                un = sub_sim(u, text)
                ua[0] += un
                n += 1
                vl += used
                ms += cost
                bad += s < 0.9
                b = by.setdefault(lang, [0, 0])
                b[0] += s
                b[1] += 1
        rows.append({"strategy": name, "acc": round(tot / n, 4), "user_acc": round(ua[0] / n, 3), "lines_wrong(<90%)": bad,
                     "to_vlm": f"{100 * vl / n:.0f}%", "ms_per_line": round(ms / n),
                     "by_lang": {k: round(a / c, 3) for k, (a, c) in sorted(by.items())}})

    pl = lambda sid, i, mode, th=0: paddle_line(P["lines"][sid][i]["boxes"], mode, th)
    evaluate("paddle Korean-only (today)", lambda s, i: (pl(s, i, "ko")[0], frame_ms, 0))
    evaluate("paddle all recognizers, best score",
             lambda s, i: (pl(s, i, "best")[0], frame_ms + extra_ms, 0))
    for th in (0.8, 0.9):
        evaluate(f"paddle Korean, other recognizers if score<{th}",
                 lambda s, i, th=th: (pl(s, i, "ko+", th)[0], frame_ms + extra_ms * 0.4, 0))
    for vm, d in V.items():
        vw = d["meta"]["wall_s"] * 1000
        vline = lambda s, i, d=d: d["lines"][s][i]
        evaluate(f"VLM {vm} reads everything",
                 lambda s, i, vline=vline, vw=vw: (vline(s, i)["text"], vline(s, i)["wall"] * 1000, 1))
        for th in (0.8, 0.9, 0.95):
            def route(s, i, th=th, vline=vline):
                t, sc = pl(s, i, "best")
                if sc >= th:
                    return t, frame_ms + extra_ms, 0
                v = vline(s, i)
                return v["text"], frame_ms + extra_ms + v["wall"] * 1000, 1
            evaluate(f"paddle-best, VLM {vm} if paddle score<{th}", route)
        for th in (0.8, 0.9, 0.95):
            def route_ko(s, i, th=th, vline=vline):
                t, sc = pl(s, i, "ko")
                if sc >= th:
                    return t, frame_ms, 0
                v = vline(s, i)
                return v["text"], frame_ms + v["wall"] * 1000, 1
            evaluate(f"paddle-Korean, VLM {vm} if paddle score<{th}", route_ko)

        def cross(s, i, vline=vline):
            v = vline(s, i)
            t, sc = pl(s, i, "best")
            agree = sim(v["text"], t) >= 0.9 if norm(v["text"]) else False
            if agree:
                return v["text"], v["wall"] * 1000 + frame_ms + extra_ms, 1
            # disagree: trust whichever is more confident
            return (t if sc > v["conf"] else v["text"]), v["wall"] * 1000 + frame_ms + extra_ms, 1
        evaluate(f"VLM {vm} everything + paddle cross-check", cross)

        for pk in (0.9, 0.95):
            def arb(s, i, pk=pk, vline=vline):
                """VLM reads everything; Paddle-Korean (16 ms) reads it too.
                Agree -> done. Disagree -> the confident one wins: Paddle if its
                score >= pk, else the VLM."""
                v = vline(s, i)
                t, sc = pl(s, i, "ko")
                if sc >= pk and v["conf"] < 0.9:
                    return t, v["wall"] * 1000 + frame_ms, 1
                return v["text"], v["wall"] * 1000 + frame_ms, 1
            evaluate(f"VLM {vm} everything, Paddle-Korean wins if score>={pk} and VLM unsure", arb)
        for pk in (0.9, 0.95, 0.97):
            for vc in (0.5, 0.7, 1.01):
                def arb2(s, i, pk=pk, vc=vc, vline=vline):
                    """VLM reads everything. Paddle-Korean (CPU, in parallel) overrides
                    only when it is confident AND read the whole line AND the VLM
                    is not sure itself."""
                    v = vline(s, i)
                    L = P["lines"][s][i]
                    t, sc = pl(s, i, "ko")
                    cost = max(v["wall"] * 1000, frame_ms)
                    if sc >= pk and L["ink_right"] - L["read_right"] <= 8 and v["conf"] < vc:
                        return t, cost, 1
                    return v["text"], cost, 1
                evaluate(f"VLM {vm} everything; Paddle overrides if score>={pk}, covers line, VLM conf<{vc}", arb2)
        for pk in (0.9, 0.95):
            for gap in (6, 12):
                def covered(s, i, pk=pk, gap=gap, vline=vline):
                    """Paddle-Korean first. Accept only if confident AND its text
                    covers the line's ink (nothing it silently skipped). Else VLM."""
                    L = P["lines"][s][i]
                    t, sc = pl(s, i, "ko")
                    if sc >= pk and L["ink_right"] - L["read_right"] <= gap:
                        return t, frame_ms, 0
                    v = vline(s, i)
                    return v["text"], frame_ms + v["wall"] * 1000, 1
                evaluate(f"Paddle-Korean if score>={pk} and covers line (gap<={gap}px), else VLM {vm}", covered)
        for pk in (0.9, 0.95, 0.97):
            def paddle_first(s, i, pk=pk, vline=vline):
                """Paddle-Korean first (16 ms). Confident -> done. Else VLM."""
                t, sc = pl(s, i, "ko")
                if sc >= pk:
                    return t, frame_ms, 0
                v = vline(s, i)
                return v["text"], frame_ms + v["wall"] * 1000, 1
            evaluate(f"Paddle-Korean if score>={pk}, else VLM {vm}", paddle_first)
    rows.sort(key=lambda r: -r["acc"])
    for r in rows:
        print(f"msg {r['acc']:.4f}  nick {r['user_acc']:.3f}  wrong={r['lines_wrong(<90%)']:3d}  vlm={r['to_vlm']:>4s}  "
              f"{r['ms_per_line']:4d}ms/line  {r['strategy']}")
    json.dump(rows, open(os.path.join(RES, "route_report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return rows


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "collect" and sys.argv[2] == "paddle":
        collect_paddle()
    elif cmd == "collect":
        sc = float(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1
        collect_vlm(sys.argv[3], sc, "--trim" in sys.argv)
    else:
        report()
