"""Where the first read's time goes: load each model, then read the same real
screenshot several times. Then close and check the models are still loaded."""
import os, sys, time, json, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
import config
from agentic import ollama, lines
from agentic.reader import *
import agentic.reader as R
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
import types, threading
for m in (config.VISION_MODEL, config.AGENT_TRANSLATOR): ollama.free([m])
p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=StubOverlay(), stop_evt=threading.Event()))
t = time.time(); p._load_reader(); print(f"load reader     {time.time()-t:5.1f}s")
t = time.time(); p._load_translator(); print(f"load translator {time.time()-t:5.1f}s")
img = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "real", "twitch_es_10.png")).convert("RGB")
b = lines.find_bands(img)
for n in range(3):
    im = img.copy(); im.putpixel((0, n), (n, 1, 2)); first = []; t = time.time()
    f, s = p.reader.read_region(im, len(b), lambda i, m: first.append(time.time() - t))
    print(f"read {n+1}: first message {first[0]:.2f}s, all {len(f)} messages {time.time()-t:.2f}s")
for n in range(3):
    t = time.time(); r = p.translate("ana", ["buenas noches a todos", "que buena jugada amigo", "no me lo puedo creer"][n], "Spanish"); print(f"translate {n+1}: {time.time()-t:.2f}s {r[0]}")
print(json.dumps([(m["name"][-20:], m["expires_at"][:10]) for m in json.load(urllib.request.urlopen(ollama.URL + "/api/ps"))["models"]]))
