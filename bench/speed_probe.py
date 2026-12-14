"""Where does the fast path's time go? Same scrolling chat as pipeline_demo,
with timers on every stage, agent lane OFF then ON. Per new line we report
time from frame start until the line is on the (stub) overlay."""
import os
import statistics
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from pipeline_demo import StubSettings  # noqa: E402
from PIL import Image  # noqa: E402


class TimedOverlay:
    def __init__(self):
        self.shown = []
        self.t0 = 0

    def enqueue(self, ev):
        self.shown.append(time.perf_counter() - self.t0)

    def update_row(self, *a): pass
    def trace(self, *a): pass
    def set_status(self, *a, **k): pass
    def set_agent_stats(self, *a): pass


def run(agent_on, label):
    from agentic.pipeline import AgenticPipeline
    import agentic.pipeline as ap
    ov = TimedOverlay()
    app = types.SimpleNamespace(settings=StubSettings(), overlay=ov, stop_evt=threading.Event())
    p = AgenticPipeline(app)
    p.warm_up()
    T = {"read": [], "translate": []}
    r0, t0f = p.reader.read, p.translate

    def read(c, zoom=None):
        a = time.perf_counter(); out = r0(c, zoom); T["read"].append(time.perf_counter() - a); return out

    def tr(*a):
        b = time.perf_counter(); out = t0f(*a); T["translate"].append(time.perf_counter() - b); return out
    p.reader.read, p.translate = read, tr
    if agent_on:
        threading.Thread(target=p._agent_worker, daemon=True).start()
    else:
        ap.flagger.signs = lambda *a, **k: []
    names = ["twitch_00", "twitch_03", "twitch_09"]
    ims = [Image.open(os.path.join(HERE, "screens2", n + ".png")).convert("RGB") for n in names]
    tall = Image.new("RGB", (500, sum(i.height for i in ims)), "#18181b")
    y = 0
    for i in ims:
        tall.paste(i, (0, y)); y += i.height
    per_line, frames = [], []
    n, win = 8, 250
    step = (tall.height - win) // (n - 1)
    for k in range(n):
        ov.t0 = time.perf_counter(); before = len(ov.shown)
        p.process_frame(tall.crop((0, k * step, 500, k * step + win)))
        new = ov.shown[before:]
        if k:   # frame 0 = burst of 7 lines, report separately
            per_line += new
        else:
            first = new
        frames.append(time.perf_counter() - ov.t0)
        time.sleep(0.6)
    print(f"{label}: first burst {len(first)} lines, last shown at {max(first):.2f}s | "
          f"later lines: median {statistics.median(per_line):.2f}s, max {max(per_line):.2f}s (n={len(per_line)}) | "
          f"read median {statistics.median(T['read']):.2f}s, translate median {statistics.median(T['translate']):.2f}s",
          flush=True)
    ap.flagger.signs = __import__("agentic.flagger", fromlist=["signs"]).signs


if __name__ == "__main__":
    import importlib
    run(False, "agent OFF")
    importlib.reload(__import__("agentic.flagger", fromlist=["x"]))
    run(True, "agent ON ")
