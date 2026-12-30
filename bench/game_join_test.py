"""Game chat over a moving picture with "X has joined the game" lines, real
models: every line once. python bench/game_join_test.py [seed] [reads]"""
import os, sys, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
from agentic import reader
seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
font = ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", 14)
J, L = " has joined the game.", " has left the game."
talk = [("Nuts", J), ("민수", "안녕하세요"), ("Kira", J), ("하늘", "빨리 시작해요"), ("Nuts", "gg"), ("Kira", L), ("Rex", J),
        ("민수", "ㅋㅋㅋㅋ"), ("Nuts", L), ("하늘", "와 대박"), ("Nuts", J), ("Zed", J)]
rng = np.random.default_rng(seed); a = rng.integers(0, 255, (9, 9, 3)).astype(float)
def frame(n, t):
    pic = np.clip(a + 70 * np.sin(t + np.arange(9)[:, None, None]), 0, 255).astype(np.uint8)
    im = Image.blend(Image.fromarray(pic).resize((338, 94), Image.BICUBIC), Image.new("RGB", (338, 94)), 0.4)
    d = ImageDraw.Draw(im)
    for i, (u, m) in enumerate(talk[max(0, n - 5):n]):
        joined = m in (J, L)
        d.text((5, 1 + 18 * i), u + m if joined else f"{u} : {m}", font=font, fill="#8fe08f" if joined else "#fff", stroke_width=1, stroke_fill="#000")
    return im
class O(StubOverlay):
    def set_progress(self, *a, **k): pass
    def __getattribute__(self, n):
        return (lambda *a, **k: None) if n in ("enqueue", "trace", "set_status", "set_row_color", "set_agent_stats") else super().__getattribute__(n)
p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event()))
real = p.reader.read_region
def spy(*a, **k):
    f = real(*a, **k)
    if "reads" in sys.argv: print("  read", [(m["kind"], m["name"], m["text"]) for m in f[0]], "| log", len(p._log))
    return f
p.reader.read_region = spy
t = 0
for n in (3, 3, 3, 5, 5, 6, 7, 7, 9, 9, 10, 12, 12, 12):
    p._whole_t = 0; t += 1.3; p.process_frame(frame(n, t + seed))
    while p._pending: time.sleep(0.03)
flat = lambda u, m: "".join(c for c in ((u or "") + m).lower() if c.isalnum())
got = [flat(e["user"], e["source"]) for e in p.session.lines]; want = [flat(u, m) for u, m in talk]
print("OK" if got == want else "DIFFERENT", len(got), "of", len(want))
if got != want: [print("  ", e["user"], "|", e["source"], "=>", e["english"]) for e in p.session.lines]
