"""Second real screenshot: the StreamElements message has an animated emote
at the end of its 2nd line. It must be ONE message, and the emote changing
frame to frame must not make it (or anything) read again. No windows."""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image, ImageDraw
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline


class ColorOverlay(StubOverlay):
    def enqueue(self, ev):
        print(f'SHOW  #{ev["id"]:<3} [{ev.get("color") or "default"}] {ev.get("user") or "?"}: '
              f'{ev["original"]}  =>  {ev["text"]}', flush=True)


chat = Image.open(os.path.join(HERE, "real", "twitch_de_02.png")).convert("RGB").crop((0, 0, 324, 512))
app = types.SimpleNamespace(settings=StubSettings(), overlay=ColorOverlay(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
frames = [chat]
for colour in [(220, 40, 40), (40, 200, 60), (250, 220, 30)]:      # the GIF animating
    f = chat.copy()
    ImageDraw.Draw(f).rectangle((263, 390, 286, 412), fill=colour)
    frames.append(f)
for i, f in enumerate(frames, 1):
    t = time.perf_counter()
    out = p.process_frame(f)
    while p._pending:          # translations finish in the background
        time.sleep(0.05)
    print(f"---- frame {i}: {len(out)} new message(s) in {time.perf_counter() - t:.2f}s", flush=True)
