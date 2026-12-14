"""A capture box that includes something that never changes at the bottom
(Twitch's "Followers-Only Chat" bar). It must not stop new chat from being
read: frames 2 and 3 have to show new messages. No windows."""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
from PIL import Image, ImageDraw, ImageFont
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline


class Overlay(StubOverlay):
    def enqueue(self, ev):
        print(f'SHOW  #{ev["id"]:<3} {ev.get("user") or "?"}: {ev["original"]}  =>  {ev["text"]}', flush=True)


chat = Image.open(os.path.join(HERE, "real", "twitch_de_01.png")).convert("RGB")
font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 13)


def with_footer(img):
    out = Image.new("RGB", (img.width, img.height + 40), "#18181b")
    out.paste(img, (0, 0))
    d = ImageDraw.Draw(out)
    d.rectangle((0, img.height + 6, img.width, img.height + 34), fill="#26262c")
    d.text((30, img.height + 12), "Followers-Only Chat", fill=(230, 230, 235), font=font)
    return out


app = types.SimpleNamespace(settings=StubSettings(), overlay=Overlay(), stop_evt=threading.Event())
p = AgenticPipeline(app)
p.warm_up()
for i, (a, b) in enumerate([(0, 340), (120, 460), (288, 628)], 1):
    t = time.perf_counter()
    out = p.process_frame(with_footer(chat.crop((0, a, chat.width, b))))
    while p._pending:
        time.sleep(0.05)
    print(f"---- frame {i}: {len(out)} new in {time.perf_counter() - t:.2f}s", flush=True)
