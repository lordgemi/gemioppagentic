"""Reader disagreement -> let the LLM judge (the user's idea).

The vision model reads every line; PaddleOCR-Korean (16 ms, CPU) reads it too.
When they agree, done. When they disagree, a small LLM sees BOTH readings and
writes the real chat line. No language rules anywhere.

usage: python bench/reader_judge.py <vlm-cache-tag> <judge-model>
       e.g. qwen3.5_4b_x2.0 qwen3.5:4b
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from reader_route import RES, paddle_line, sim, sub_sim, truth  # noqa: E402

URL = "http://127.0.0.1:11434"
SYS = ("Two OCR engines read the same live-stream chat line (`username message`). "
       "They disagree. Reader A is a vision model: good at every script, but may turn "
       "Korean consonant chat (ㅋㅋ ㅠㅠ ㅇㅇ ㄱㄱ ㄹㅇ) into look-alike symbols and confuse "
       "similar Hangul. Reader B is a Korean OCR: precise on Korean and plain Latin, but "
       "drops accents and cannot read other scripts (it skips or garbles them). "
       "Write the most likely real line, character-exact. Output only the line.")


def judge(model, a, b, img_b64=None):
    user = {"role": "user", "content": f"Reader A: {a}\nReader B: {b}"}
    if img_b64:
        user["content"] = ("The image is the chat line. " + user["content"] +
                           "\nLook at the image and write exactly what it shows.")
        user["images"] = [img_b64]
    body = {"model": model, "stream": False, "keep_alive": "10m", "think": False,
            "options": {"temperature": 0, "num_predict": 60},
            "messages": [{"role": "system", "content": SYS},
                         user]}
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read())
    return d["message"]["content"].strip().splitlines()[0] if d["message"]["content"].strip() else a, \
        time.perf_counter() - t0


IMG = "--image" in sys.argv


def main():
    tag, model = sys.argv[1], sys.argv[2]
    T = truth()
    V = json.load(open(os.path.join(RES, f"route_vlm_{tag}.json"), encoding="utf-8"))["lines"]
    P = json.load(open(os.path.join(RES, "route_paddle.json"), encoding="utf-8"))["lines"]
    judge(model, "a", "b")                         # warm
    base = new = 0.0
    n = dis = fixed = broke = 0
    secs = []
    for sid, rows in sorted(T.items()):
        for i, (u, m, lang, *_r) in enumerate(rows):
            a = V[sid][i]["text"]
            b, _sc = paddle_line(P[sid][i]["boxes"], "ko")
            sa = sub_sim(m, a)
            out = a
            if sim(a, b) < 0.9:                    # disagreement -> judge
                dis += 1
                img64 = None
                if IMG:
                    import base64, io
                    from PIL import Image
                    im = Image.open(os.path.join(HERE, "screens2", sid + ".png")).convert("RGB")
                    top, bot = rows[i][3], rows[i][4]
                    c = im.crop((0, max(0, top - 2), im.width, min(im.height, bot + 2)))
                    c = c.resize((c.width * 2, c.height * 2), Image.LANCZOS)
                    buf = io.BytesIO()
                    c.save(buf, "PNG")
                    img64 = base64.b64encode(buf.getvalue()).decode()
                out, dt = judge(model, a, b, img64)
                secs.append(dt)
            so = sub_sim(m, out)
            base += sa
            new += so
            n += 1
            if so > sa + 0.05:
                fixed += 1
            if so < sa - 0.05:
                broke += 1
                print(f"BROKE [{lang}] {m} | A={a} | B={b} | -> {out}")
    res = {"vlm": tag, "judge": model, "image": IMG, "lines": n, "disagreements": dis,
           "acc_vlm_alone": round(base / n, 4), "acc_with_judge": round(new / n, 4),
           "fixed": fixed, "broke": broke,
           "judge_s": round(sum(secs) / max(1, len(secs)), 3)}
    print(json.dumps(res))
    with open(os.path.join(RES, "reader_judge.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(res) + "\n")


if __name__ == "__main__":
    main()
