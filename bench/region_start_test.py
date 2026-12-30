"""Region start: capture on every monitor, the 'no text' notice, and reading
again after a new region is picked. Opens no windows."""
import ctypes, os, sys, threading, time, types
ctypes.windll.shcore.SetProcessDpiAwareness(2)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
import ocr, pipeline_demo
from agentic.pipeline import AgenticPipeline

g = ctypes.windll.user32.GetSystemMetrics
x, y, w, h = g(76), g(77), g(78), g(79)
print("monitors:", g(80), "desktop:", (x, y, w, h))
for name, box in (("left edge", (x, y, x + 300, y + 200)),
                  ("right edge", (x + w - 300, y, x + w, y + 200))):
    im = ocr.capture(box)
    print(name, im.size, "black" if not im.convert("L").getextrema()[1] else "has picture")

s = pipeline_demo.StubSettings()
s.CAPTURE_REGION, s.POLL_SECONDS = (0, 0, 10, 10), 0.3
app = types.SimpleNamespace(settings=s, overlay=pipeline_demo.StubOverlay(), stop_evt=threading.Event())
p = AgenticPipeline(app)
frame = {"im": Image.new("RGB", (400, 300))}
ocr.capture = lambda r: frame["im"]
threading.Thread(target=p._capture_worker, daemon=True).start()
def wait_for(n, limit):
    """Until the overlay has said `n` reads finished, and translations are done."""
    end = time.time() + limit
    while time.time() < end and (reads[0] < n or p._pending):
        time.sleep(0.2)


reads = [0]
_status = app.overlay.set_status


def status(text, ok=None):
    reads[0] += "message(s) read" in text
    _status(text, ok)


app.overlay.set_status = status
time.sleep(1)
print("-- chat appears")
frame["im"] = pipeline_demo.Image.open(os.path.join(pipeline_demo.HERE, "screens2", "twitch_03.png")).convert("RGB")
wait_for(1, 35)
print("-- new region over the same chat")
s.CAPTURE_REGION = (0, 0, 11, 11)
wait_for(2, 15)
print("reads finished:", reads[0], "(expected 2)")
app.stop_evt.set()
