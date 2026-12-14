"""Third real screenshot (Spanish, Twitch timestamps + 'Replying to' lines).
Frame 1 is captured while skri_x's 2-line message is scrolling in: only its
first line is visible. Frame 2 shows all of it: the line on screen must be
completed in place ('... para que veas'), not dropped and not duplicated.
Also checks timestamped names get their colour. No windows."""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline


class ColorOverlay(StubOverlay):
    def enqueue(self, ev):
        print(f'SHOW  #{ev["id"]:<3} [{ev.get("color") or "default"}] {ev.get("user") or "?"}: '
              f'{ev["original"]}  =>  {ev["text"]}', flush=True)


chat = Image.open(os.path.join(HERE, "real", "twitch_es_03.png")).convert("RGB")
app = types.SimpleNamespace(settings=StubSettings(), overlay=ColorOverlay(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
frames = [chat.crop((0, 0, chat.width, 368)),       # 'veas' still below the edge
          chat.crop((0, 0, chat.width, 400)),       # now fully visible
          chat.crop((0, 60, chat.width, 575))]      # more chat scrolls in
for i, f in enumerate(frames, 1):
    t = time.perf_counter()
    out = p.process_frame(f)
    while p._pending:          # translations finish in the background
        time.sleep(0.05)
    time.sleep(2)                                   # let a completion finish
    print(f"---- frame {i}: {len(out)} new message(s) in {time.perf_counter() - t - 2:.2f}s", flush=True)
