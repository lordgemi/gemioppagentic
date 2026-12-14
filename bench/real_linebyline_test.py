"""Harsh replay: a real screenshot revealed ONE LINE at a time (live chat adds
whole messages, so this is worse than live). Long multi-line messages must
not turn into junk rows, and no message may go missing. No windows.
usage: python bench/real_linebyline_test.py [screenshot]   (default: twitch_es_10)"""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
from agentic import lines


class O(StubOverlay):
    def trace(self, *a):
        pass

    def set_status(self, *a, **k):
        pass

    def set_row_color(self, *a):
        pass


path = next((a for a in sys.argv[1:] if not a.startswith("--")), None) or os.path.join(HERE, "real", "twitch_es_10.png")
chat = Image.open(path).convert("RGB")
bands = lines.find_bands(chat)
app = types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
# Live-like: frames end where a new message starts (whole messages appear at
# once). --lines: one line at a time instead (harsher than live).
starts = [i for i, b in enumerate(bands) if lines.name_color(chat, b, with_start=True)[2]]
ends = range(5, len(bands) + 1) if "--lines" in sys.argv else \
    [s for s in starts if s >= 4] + [len(bands)]
for k in ends:
    p.process_frame(chat.crop((0, 0, chat.width, min(chat.height, bands[k - 1][1] + 4))))
    while p._pending:
        time.sleep(0.05)
print("---- final overlay, top to bottom:")
for e in p.session.lines:
    print(f'  {e.get("user") or "?"}: {e["source"]}  =>  {e["english"]}')
