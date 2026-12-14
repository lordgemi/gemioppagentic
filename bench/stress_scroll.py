"""Long scroll through every real screenshot stacked into one tall chat,
with the agent running, like a live stream. If any frame takes over 60 s,
every thread's stack is dumped (where it hangs). No windows."""
import faulthandler, glob, os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline


class Quiet(StubOverlay):
    def __init__(self):
        super().__init__()
        self.shown = 0

    def enqueue(self, ev):
        self.shown += 1

    def trace(self, *a):
        pass

    def set_status(self, *a, **k):
        pass

    def update_row(self, *a, **k):
        pass

    def set_row_color(self, *a):
        pass


ims = [Image.open(p).convert("RGB") for p in sorted(glob.glob(os.path.join(HERE, "real", "*.png")))]
w = min(i.width for i in ims)
tall = Image.new("RGB", (w, sum(i.height for i in ims)), "#18181b")
y = 0
for i in ims:
    tall.paste(i.crop((0, 0, w, i.height)), (0, y))
    y += i.height
app = types.SimpleNamespace(settings=StubSettings(), overlay=Quiet(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
threading.Thread(target=p._agent_worker, daemon=True).start()
win, step = 420, int(sys.argv[1]) if len(sys.argv) > 1 else 37
log = open(os.path.join(HERE, "results", "stress_hang.txt"), "w")
t_all = time.perf_counter()
for n, top in enumerate(range(0, tall.height - win, step)):
    faulthandler.dump_traceback_later(60, exit=True, file=log)
    t = time.perf_counter()
    p.process_frame(tall.crop((0, top, w, top + win)))
    faulthandler.cancel_dump_traceback_later()
    print(f"frame {n:3d} y={top:5d}  {time.perf_counter() - t:5.2f}s  shown so far {app.overlay.shown}", flush=True)
print(f"done: {n + 1} frames in {time.perf_counter() - t_all:.0f}s, agent: {getattr(app.overlay, 'stats', '')}")
