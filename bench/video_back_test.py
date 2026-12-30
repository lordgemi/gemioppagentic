"""Chat over a moving picture, real models: every message once, in order.
python bench/video_back_test.py [0.7 = how dark the picture is] [colon] [small]"""
import os, sys, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
dark = float(sys.argv[1]) if len(sys.argv) > 1 else 0.7
sep = " : " if "colon" in sys.argv else " "         # game style "name : text", or SOOP style
small = "small" in sys.argv                         # a 338x94 box: three lines
font = ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf", 20)
talk = [("민수", "안녕하세요 여러분"), ("하늘", "오늘 방송 재밌네요"), ("준호", "ㅋㅋㅋㅋ"), ("민수", "이거 어떻게 이겨요"), ("하늘", "와 대박"),
        ("지우", "다음 게임 뭐 해요?"), ("준호", "배고프다 치킨 먹고 싶다"), ("민수", "안녕하세요 여러분"), ("지우", "진짜 잘하시네요"), ("하늘", "이제 자러 갈게요")]
rng = np.random.default_rng(3); a = rng.integers(0, 255, (9, 9, 3)).astype(float)
def frame(n, t):
    pic = np.clip(a + 60 * np.sin(t + np.arange(9)[:, None, None]), 0, 255).astype(np.uint8)
    im = Image.blend(Image.fromarray(pic).resize((338, 94) if small else (400, 200), Image.BICUBIC), Image.new("RGB", (338, 94) if small else (400, 200)), dark)
    d = ImageDraw.Draw(im)
    for i, (u, m) in enumerate(talk[max(0, n - (3 if small else 6)):n]):
        w = d.textlength(u + sep, font=font)
        d.text((8, 6 + (29 if small else 31) * i), u + sep, font=font, fill="#ffd24a", stroke_width=1, stroke_fill="#000")
        d.text((8 + w, 6 + (29 if small else 31) * i), m, font=font, fill="#fff", stroke_width=1, stroke_fill="#000")
    return im
class O(StubOverlay):
    said = None
    def set_progress(self, kind, title="", detail=""): self.said = (kind, title)
    def __getattribute__(self, n):
        return (lambda *a, **k: None) if n in ("enqueue", "trace", "set_status", "set_row_color", "set_agent_stats") else super().__getattribute__(n)
o = O(); p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=o, stop_evt=threading.Event()))
p._banner_state = "reading"; o.said = ("busy", "Step 3 of 3: reading the chat"); took = []
for k, n in enumerate((3, 3, 5, 6, 8, 10) if small else (5, 5, 7, 8, 10)):
    p._whole_t = 0; t = time.time(); p.process_frame(frame(n, k)); took.append(round(time.time() - t, 1))
    while p._pending: time.sleep(0.03)
got = [(e["user"], e["source"]) for e in p.session.lines]
flatten = lambda x: "".join(((x[0] or "") + x[1]).split())     # a name inside the text still counts
print("OK" if [flatten(x) for x in got] == [flatten(x) for x in talk] else "DIFFERENT", len(got), "of", len(talk), "| seconds per read:", took, "| names", sum(bool(u) for u, _ in got), "| banner:", o.said)
for e in p.session.lines: print("  ", e["user"], "|", e["source"], "=>", e["english"])
