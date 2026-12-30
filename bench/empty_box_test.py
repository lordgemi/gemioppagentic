"""A box over a game with nothing written in it must read as nothing; with one
or two lines it must read those. python bench/empty_box_test.py [first scene number] [show]"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import concurrent.futures as cf
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from agentic import reader, ollama
start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
zoom, prompt = 2, reader.PICTURE_PROMPT
def scene(seed):
    r = np.random.default_rng(seed); k = int(r.integers(4, 30))
    im = Image.fromarray(r.integers(0, 255, (k, k * 2, 3), dtype=np.uint8)).resize((338, 94), Image.BICUBIC)
    im = Image.blend(im, Image.new("RGB", (338, 94), tuple(int(x) for x in r.integers(0, 120, 3))), float(r.uniform(.2, .8)))
    d = ImageDraw.Draw(im)
    for _ in range(int(r.integers(0, 6))):          # walls, edges, a health bar
        x, y = int(r.integers(0, 300)), int(r.integers(0, 80))
        d.rectangle((x, y, x + int(r.integers(5, 120)), y + int(r.integers(2, 30))), fill=tuple(int(v) for v in r.integers(0, 255, 3)))
    return im.filter(ImageFilter.GaussianBlur(float(r.uniform(0, 1.5))))
font = ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", 15)
TEXT = [["Nuts has joined the game."], ["민수 : 안녕하세요"], ["Kira : gg"], ["하늘 : 빨리 시작해요", "Rex : one more?"], ["ana : hola a todos"],
        ["민수 : ㄹㅇ"], ["하늘 : ㅋㅋㅋㅋ"], ["Rex : 2ㅇ"], ["준호 : ㅇㅈ"], ["민수 : ㄱㄱ"], ["Kira : ㅎㅇ 형들"], ["Zed : ok"]]
def draw(seed, rows):
    im = scene(seed); d = ImageDraw.Draw(im)
    for i, t in enumerate(rows): d.text((5, 60 - 20 * (len(rows) - 1) + 20 * i), t, font=font, fill="#fff", stroke_width=1, stroke_fill="#000")
    return im
def read(im):
    im = im.resize((int(im.width * zoom), int(im.height * zoom)), Image.LANCZOS)
    t, _ = ollama.chat_lines("qwen3.5:4b", [{"role": "user", "content": prompt, "images": [ollama.png_b64(im)]}], lambda l: None, num_predict=120, url=ollama.URL)
    return reader.parse_region(t, True), t
sq = lambda s: "".join(c for c in s.lower() if c.isalnum())
jobs = [(None, Image.new("RGB", (338, 94), c)) for c in ("black", "#18181b", "white")] + [(None, scene(s)) for s in range(start, start + 45)] + [(r, draw(1000 + start + i, r)) for i, r in enumerate(TEXT)]
with cf.ThreadPoolExecutor(3) as ex: res = list(ex.map(lambda j: read(j[1]), jobs))
empty = [(r, m, t) for (r, _), (m, t) in zip(jobs, res) if r is None]; text = [(r, m, t) for (r, _), (m, t) in zip(jobs, res) if r]
good = [sq("".join(r)) == sq("".join((x["name"] or "") + x["text"] for x in m)) for r, m, _ in text]
print(f"empty box read as nothing {sum(not m for _r, m, _t in empty)} of {len(empty)} | text right {sum(good)} of {len(text)} | text lost {sum(not m for _r, m, _t in text)}")
if "show" in sys.argv:
    for _r, m, t in empty:
        if m: print("   invented:", repr(t[:110]))
    for (r, m, t), g in zip(text, good):
        if not g: print("   misread:", r, "->", repr(t[:110]))
