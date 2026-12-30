"""Repeats in a game chat, with scripted model reads (no GPU): lines that
flicker, change their name column, get glued or have a stray row above.
python bench/repeat_stub_test.py"""
import os, sys, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
from agentic.reader import parse_region
class O(StubOverlay):
    def set_progress(self, *a, **k): pass
    def __getattribute__(self, n):
        return (lambda *a, **k: None) if n in ("enqueue", "trace", "set_status", "set_row_color", "set_agent_stats") else super().__getattribute__(n)
J = "Nuts has joined the game."
CASES = {
 "one line stays": (["SYSTEM|g|" + J] * 5, 1),
 "name column changes": (["SYSTEM|g|" + J, "Nuts|g|has joined the game.", "?|g|" + J, "Nuts|g|" + J, "SYSTEM|g|" + J], 1),
 "stray row above": (["SYSTEM|g|" + J, "SYSTEM|g|HP 100\nSYSTEM|g|" + J, "SYSTEM|g|AP 57\nSYSTEM|g|" + J, "SYSTEM|g|" + J], 3),
 "one read misses it": (["SYSTEM|g|" + J + "\nana|w|hi", "ana|w|hi", "SYSTEM|g|" + J + "\nana|w|hi", "ana|w|hi"], 2),
 "read is empty once": (["SYSTEM|g|" + J, "", "SYSTEM|g|" + J], 1),
 "glued lines": (["ana|w|hi there\nSYSTEM|g|" + J, "ana|w|hi there " + J, "ana|w|hi there\nSYSTEM|g|" + J], 2),
 "joins again below": (["SYSTEM|g|" + J, "SYSTEM|g|" + J + "\nana|w|hi", "SYSTEM|g|" + J + "\nana|w|hi\nSYSTEM|g|" + J], 3),
 "said again, first one gone": (["gemi|w|hello there\nshang|w|haha", "shang|w|haha\ngemi|w|hello there"], 3),
 "gone, back much later": (["SYSTEM|g|" + J, "ana|w|hi", "ana|w|ok then", "bob|w|nice one", "SYSTEM|g|" + J], 5),
 "slang sign stays": (["준호|w|안녕하세요\n민수|w|오늘 뭐해요\n준호|w|2o"] + ["준호|w|2o"] * 3, 3),
 "notice glued on (photo)": (["Munseok1120|w|개고수네... 5141527 has joined the game.",
    "Munseok1120|w|개고수네...\nSYSTEM|-|5141527 has joined the game.\nENTRY|w|외로운 사람 발견",
    "Munseok1120|w|개고수네... 5141527 has joined the game.\nENTRY|w|외로운 사람 발견 5141527 has left the game."], 4),
 "two notices glued": (["ana|w|wow Nuts has joined the game. Zed has left the game."] * 2, 3),
 "long name misread": (["노을빛하늘바다|w|안녕하세요\nana|w|hi", "노을빛하늘비다|w|안녕하세요\nana|w|hi"], 2),
 "nothing written": (["NONE"] * 3, 0),
}
rng = np.random.default_rng(1); bad = 0
for name, (reads, want) in CASES.items():
    p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event()))
    p.translate = lambda u, m, l: (m, None)
    it = iter(reads)
    def fake(crop, n, on_message=None, zoom=None, apart=False):
        f = parse_region(next(it), apart)
        for i, m in enumerate(f): on_message(i, m)
        return f, 0.1
    p.reader.read_region = fake
    for _ in reads:
        p._whole_t = 0
        p.process_frame(Image.fromarray(rng.integers(0, 255, (6, 12, 3), dtype=np.uint8)).resize((338, 94), Image.BICUBIC))
        while p._pending: time.sleep(0.01)
    got = [f'{e["user"]}: {e["source"]}' for e in p.session.lines]; bad += len(got) != want
    print("OK   " if len(got) == want else "WRONG", name, len(got), "of", want, "" if len(got) == want else got)
print("all OK" if not bad else f"{bad} wrong")
