"""Each real screenshot as one frame through the whole pipeline (fresh
pipeline per screenshot): what the overlay would show. No windows.
usage: python bench/real_frame_test.py [image ...]   (default: bench/real/*.png)"""
import glob, os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline


class ColorOverlay(StubOverlay):
    def enqueue(self, ev):
        self.rows[ev["order"]] = ev

    def set_status(self, *a, **k):
        pass

    def set_row_color(self, rid, color):
        for ev in self.rows.values():
            if ev["id"] == rid:
                ev["color"] = color


for path in sys.argv[1:] or sorted(glob.glob(os.path.join(HERE, "real", "*.png"))):
    app = types.SimpleNamespace(settings=StubSettings(), overlay=ColorOverlay(), stop_evt=threading.Event())
    p = AgenticPipeline(app)
    p.warm_up()
    t = time.perf_counter()
    p.process_frame(Image.open(path).convert("RGB"))
    while p._pending:          # translations finish in the background
        time.sleep(0.05)
    print(f"== {os.path.basename(path)}  ({time.perf_counter() - t:.1f}s)")
    for _o, ev in sorted(app.overlay.rows.items()):          # chat order, as on screen
        print(f'  [{ev.get("color") or "default":7}] {ev.get("user") or "?"}: {ev["original"]}  =>  {ev["text"]}')
