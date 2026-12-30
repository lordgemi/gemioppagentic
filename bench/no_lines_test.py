"""Chat boxes whose lines are hard to separate: does the app say so, or does
the banner stay on "reading the chat" for ever? The model is a stub (no GPU).
python bench/no_lines_test.py"""
import os, sys, threading, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
from agentic import lines
font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 20)
W, H = 420, 400
rng = np.random.default_rng(1)
def back(kind):
    if kind == "dark": return Image.new("RGB", (W, H), "#18181b")
    if kind == "white": return Image.new("RGB", (W, H), "#ffffff")
    a = rng.integers(0, 255, (12, 12, 3), dtype=np.uint8)
    im = Image.fromarray(a).resize((W, H), Image.BICUBIC)
    return im if kind == "video" else Image.blend(im, Image.new("RGB", (W, H), "#000000"), 0.7)
def frame(kind, first, cut=False):
    im = back(kind); d = ImageDraw.Draw(im); fg = "#111111" if kind == "white" else "#f0f0f0"
    for i in range(13):
        d.text((8, 6 + 30 * i), f"유저{first + i}: 안녕하세요 오늘 방송 {first + i}", font=font, fill=fg)
    return im
class O(StubOverlay):
    said = None
    def set_progress(self, kind, title="", detail=""): self.said = (kind, title)
    def __getattribute__(self, n):
        return (lambda *a, **k: None) if n in ("enqueue", "trace", "set_status", "set_row_color", "set_agent_stats") else super().__getattribute__(n)
for kind in ("dark", "white", "dim video", "video"):
    o = O(); p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=o, stop_evt=threading.Event()))
    calls = []
    def fake(crop, n, on_message=None, zoom=None, **k):
        calls.append((crop.size, n)); return [], 0.1
    p.reader.read_region = fake
    p._banner_state = "reading"; o.said = ("busy", "Step 3 of 3: reading the chat")
    b = lines.find_bands(frame(kind, 0))
    for k in range(4): p.process_frame(frame(kind, k))
    print(f"{kind:10} lines found {len(b):2} (13 real)  first {b[:2]}  last {b[-1:]}  model reads {len(calls)}  banner: {o.said}")
