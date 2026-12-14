"""Reader speed: what does a vision model cost when it reads only what's needed?

Live chat only ever needs the NEW lines of a frame (usually 1-2), and only the
ones PaddleOCR can't handle (Japanese/Chinese). So instead of the whole chat
box, send a crop of N lines and measure, from Ollama's own timings:
  load    model load (should be 0 when warm)
  prompt  image encoding + prompt prefill
  gen     generating the transcription (eval_count tokens)

usage: python bench/reader_speed.py <model> [--lines 1|2] [--scale 1|2]
       [--only-cjk] [--no-think]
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
sys.path.insert(0, HERE)
from reader_bench import edit, norm  # noqa: E402

URL = "http://127.0.0.1:11434"
PROMPT = "Transcribe the chat text in this image exactly, one line per chat line. Output only the text."


def crops(n_lines, only_cjk):
    from PIL import Image
    truth = json.load(open(os.path.join(HERE, "screens", "truth.json"), encoding="utf-8"))
    for sid, lines in sorted(truth.items()):
        img = Image.open(os.path.join(HERE, "screens", sid + ".png")).convert("RGB")
        s = img.height / (16 + 22 * len(lines))      # 1.0 or 0.85
        for i in range(0, len(lines), n_lines):
            group = lines[i:i + n_lines]
            if only_cjk and not any(l[2] in ("Japanese", "Chinese") for l in group):
                continue
            top = int((8 + 22 * i - 2) * s)
            bot = int((8 + 22 * (i + len(group)) + 2) * s)
            yield sid, group, img.crop((0, max(0, top), img.width, min(img.height, bot)))


def call(model, img, scale, think):
    if scale != 1:
        from PIL import Image
        img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    body = {"model": model, "stream": False, "keep_alive": "10m",
            "options": {"temperature": 0, "num_predict": 120},
            "messages": [{"role": "user", "content": PROMPT,
                          "images": [base64.b64encode(buf.getvalue()).decode()]}]}
    if not think:
        body["think"] = False
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read())
    wall = time.perf_counter() - t0
    text = re.sub(r"<think>.*?</think>", "", d["message"]["content"], flags=re.S)
    return text, wall, d


def main():
    model = sys.argv[1]
    n = int(sys.argv[sys.argv.index("--lines") + 1]) if "--lines" in sys.argv else 1
    scale = int(sys.argv[sys.argv.index("--scale") + 1]) if "--scale" in sys.argv else 1
    only_cjk = "--only-cjk" in sys.argv
    think = "--think" in sys.argv
    items = list(crops(n, only_cjk))
    call(model, items[0][2], scale, think)          # warm-up, not timed
    walls, prom, gen, toks, ptoks = [], [], [], [], []
    edits = chars = 0
    by_lang = {}
    for sid, group, img in items:
        text, wall, d = call(model, img, scale, think)
        walls.append(wall)
        prom.append(d.get("prompt_eval_duration", 0) / 1e9)
        gen.append(d.get("eval_duration", 0) / 1e9)
        toks.append(d.get("eval_count", 0))
        ptoks.append(d.get("prompt_eval_count", 0))
        outs = [norm(l) for l in text.splitlines() if norm(l)]
        for user, msg, lang in group:
            g = norm(user + msg)
            best = min([edit(g, o) for o in outs] or [len(g)])
            # a crop may come back as one joined line: also try substring fit
            joined = "".join(outs)
            best = min(best, max(0, edit(g, joined) - max(0, len(joined) - len(g))))
            e = min(best, len(g))
            edits += e
            chars += len(g)
            b = by_lang.setdefault(lang, [0, 0])
            b[0] += e
            b[1] += len(g)
    k = len(walls)
    res = {"model": model, "lines_per_crop": n, "scale": scale, "only_cjk": only_cjk,
           "think": think, "calls": k,
           "accuracy": round(1 - edits / max(1, chars), 4),
           "by_lang": {l: round(1 - e / c, 3) for l, (e, c) in sorted(by_lang.items())},
           "wall_s": round(sum(walls) / k, 3),
           "prompt_s": round(sum(prom) / k, 3), "prompt_tokens": round(sum(ptoks) / k),
           "gen_s": round(sum(gen) / k, 3), "gen_tokens": round(sum(toks) / k, 1)}
    print(json.dumps(res, ensure_ascii=False), flush=True)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "reader_speed.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(res, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
