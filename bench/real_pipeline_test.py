"""Real Twitch screenshot through the whole agentic pipeline, then scrolled:
frame 1 = lower 420 px of the chat, frame 2 = the full chat shifted so old
messages move up and new ones appear. Lines already translated must not be
read or translated again. No windows."""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline

chat = Image.open(os.path.join(HERE, "real", "twitch_de_01.png")).convert("RGB")
app = types.SimpleNamespace(settings=StubSettings(), overlay=StubOverlay(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
threading.Thread(target=p._agent_worker, daemon=True).start()
frames = [chat.crop((0, 0, chat.width, 340)), chat.crop((0, 120, chat.width, 460)),
          chat.crop((0, 288, chat.width, 628)), chat.crop((0, 288, chat.width, 628))]
for i, f in enumerate(frames, 1):
    t = time.perf_counter()
    out = p.process_frame(f)
    print(f"---- frame {i}: {len(out)} new message(s) in {time.perf_counter() - t:.2f}s", flush=True)
time.sleep(25)                                  # let the agent finish its fixes
print("---- agent:", getattr(app.overlay, "stats", ""))
