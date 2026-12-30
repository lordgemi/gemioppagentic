"""Headless end-to-end run of the agentic pipeline: no windows, no screen
capture. Three Twitch screenshots are stacked into one tall chat and scrolled
past a 250 px "capture region", like live chat. A stub overlay prints what the
viewer would see, every in-place fix and the agent trace.

usage: .venv/Scripts/python.exe bench/pipeline_demo.py [--frames N]
"""
import os
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402
from PIL import Image  # noqa: E402


class StubSettings:
    # Tests keep their learned slang in their own channel file, never the
    # user's real one (they used to share "default").
    CHANNEL = "_bench_test"

    def __getattr__(self, k):
        return getattr(config, k)


class StubOverlay:
    def __init__(self):
        self.rows, self.lock = {}, threading.Lock()

    def enqueue(self, ev):
        self.rows[ev["id"]] = ev
        print(f'SHOW  #{ev["id"]:<3} {ev.get("user") or "?"}: {ev["original"]}  =>  {ev["text"]}', flush=True)

    def update_row(self, rid, text, note="", original=None):
        if original is not None:
            print(f'DONE  #{rid:<3} now complete: {original}  =>  {text}', flush=True)
            return
        print(f'FIX   #{rid:<3} ✎ {text}   ({note})', flush=True)

    def set_row_color(self, rid, color):
        print(f'COLOR #{rid:<3} {color}', flush=True)

    def trace(self, rid, kind, text):
        print(f'      #{rid:<3} [{kind}] {text}', flush=True)

    def set_status(self, text, ok=None):
        print(f'STAT  {text}', flush=True)

    def set_progress(self, kind, title="", detail=""):
        print(f'BANNER [{kind or "hidden"}] {title}', flush=True)

    def set_agent_stats(self, text):
        self.stats = text


def main():
    from agentic.pipeline import AgenticPipeline
    names = ["twitch_00", "twitch_03", "twitch_09"]
    ims = [Image.open(os.path.join(HERE, "screens2", n + ".png")).convert("RGB") for n in names]
    tall = Image.new("RGB", (500, sum(i.height for i in ims)), "#18181b")
    y = 0
    for i in ims:
        tall.paste(i, (0, y))
        y += i.height
    app = types.SimpleNamespace(settings=StubSettings(), overlay=StubOverlay(),
                                stop_evt=threading.Event())
    p = AgenticPipeline(app)
    threading.Thread(target=p._agent_worker, daemon=True).start()
    n = int(sys.argv[sys.argv.index("--frames") + 1]) if "--frames" in sys.argv else 8
    win = 250
    step = (tall.height - win) // max(1, n - 1)
    t_all = time.perf_counter()
    for k in range(n):
        top = min(k * step, tall.height - win)
        t0 = time.perf_counter()
        out = p.process_frame(tall.crop((0, top, 500, top + win)))
        print(f"----- frame {k}: {len(out)} new line(s) shown in {time.perf_counter() - t0:.2f}s", flush=True)
        time.sleep(0.5)
    # let the agent lane and the learner finish
    deadline = time.time() + 120
    while (not p.agent_q.empty() or not p.learner.q.empty()) and time.time() < deadline:
        time.sleep(1)
    time.sleep(8)
    p._stats()
    print("STATS", app.overlay.stats)
    print(f"total {time.perf_counter() - t_all:.1f}s")


if __name__ == "__main__":
    main()
