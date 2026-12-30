"""The same message said again must show again, in the order of the chat, and
nothing may show twice that was said once.
python bench/flow_test.py [0-6: one scenario, so they can run side by side]"""
import os, sys, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stall_test import chat
from pipeline_demo import StubSettings, StubOverlay
from agentic.pipeline import AgenticPipeline
from agentic import lines
f = lines.follow
print("logic:", f("abc", "abc"), f("abc", "abcd"), f("abcb", "bcbc"), f("aaa", "aaaa"), f("abcXY", "bcdXY"), f("abc", "xyz"),
      "expect (3, 3) (3, 4) (3, 4) (3, 4) (2, 3) None")
def mixed():
    """English and foreign mixed: every message shows, English unchanged."""
    p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event()))
    t = [(*A, "buenas noches a todos"), (*G, "hello there my friends"), (*S, "que buena jugada"), (*G, "nice shot bro"),
         (*A, "ok"), (*G, "hello there my friends"), (*S, "no puede ser verdad")]
    for k in range(3, 8):
        p.process_frame(chat(t[:k], h=150))
        while p._pending: time.sleep(0.03)
    got = [(e["user"], e["source"]) for e in p.session.lines]
    print("mixed with English:", "OK" if got == [(n, x) for n, _c, x in t] else f"WRONG {got}",
          [(e["english"], e["how"]) for e in p.session.lines], flush=True)
G, S, A = ("Gemi", "#ff69b4"), ("Shiro", "#1e90ff"), ("ana_ruiz", "#daa520")
talk = [(*A, "buenas noches"), (*G, "hola a todos"), (*S, "jajaja"), (*G, "hola a todos"), (*S, "que buena jugada"),
        (*A, "buenas noches"), (*A, "buenas noches"), (*G, "vamos equipo que hoy ganamos"), (*S, "jajaja"),
        (*G, "vamos equipo que hoy ganamos"), (*G, "hola a todos"), (*S, "no puede ser"), (*A, "vamos")]
class O(StubOverlay):
    def __getattribute__(self, n):
        return (lambda *a, **k: None) if n in ("enqueue", "trace", "set_status", "set_row_color", "set_progress", "set_agent_stats") else super().__getattribute__(n)
def run(name, steps, h, foot):
    p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event()))
    if "--reads" in sys.argv:                 # what the model read, per capture
        rr = p.reader.read_region
        def spy(*a):
            r = rr(*a); print("   read", a[1], [(m["kind"], m["name"], m["text"]) for m in r[0]], flush=True); return r
        p.reader.read_region = spy
        p.overlay.trace = lambda *a, **k: None
    for k in steps:
        p.process_frame(chat(talk[:k], h=h, footer=foot))
        while p._pending: time.sleep(0.03)
        p.process_frame(chat(talk[:k], h=h, footer=foot))          # same picture again: nothing new
    while p._pending: time.sleep(0.03)
    got = [(e["user"], e["source"]) for e in p.session.lines]; want = [(n, t) for n, _c, t in talk[:steps[-1]]]
    print(f"{name}: {'OK' if got == want else 'WRONG'} ({len(got)} of {len(want)})", flush=True)
    if got != want: print("   got ", got, "\n   want", want)
al = lambda a, b: lines.already_read(list(a), list(b), lambda x, y: x == y)
print("lost place:", al("abcd", "cdef"), al("abcd", "xbyz"), al("abcd", "abc"), al("abcd", "dx"), al("abcd", "abcd"),
      "expect (2, True) (0, True) (3, False) (1, True) (4, True)")
def jump():
    """Chat jumps a whole screen; the same words were said long before. Then
    scrolled back up and down again: nothing may show twice."""
    p = AgenticPipeline(types.SimpleNamespace(settings=StubSettings(), overlay=O(), stop_evt=threading.Event()))
    one = [(*G, "hola a todos"), (*S, "jajaja"), (*A, "buenas noches")]
    two = [(*S, "que buena jugada"), (*G, "hola a todos"), (*A, "no puede ser")]
    for t in (one, two, one, two, two + [(*G, "hola a todos")]):
        p.process_frame(chat(t[-3:]))
        while p._pending: time.sleep(0.03)
    got = [(e["user"], e["source"]) for e in p.session.lines]; want = [(n, t) for n, _c, t in one + two + [(*G, "hola a todos")]]
    print("whole-screen jump, scroll back:", "OK" if got == want else f"WRONG {got}", flush=True)
if len(sys.argv) < 2 or "0" in sys.argv: jump()
if len(sys.argv) < 2 or "6" in sys.argv: mixed()
N = len(talk)
if len(sys.argv) < 2 or "1" in sys.argv: run("one at a time, scrolling", range(3, N + 1), 150, ())
if len(sys.argv) < 2 or "2" in sys.argv: run("two at a time", [4, 6, 8, 10, 12, 13], 150, ())
if len(sys.argv) < 2 or "3" in sys.argv: run("tall box, no scrolling", range(2, N + 1), None, ())
if len(sys.argv) < 2 or "4" in sys.argv: run("with the site's bar and field", range(3, N + 1), 200, ("Followers-Only Chat", "Send a message"))
if len(sys.argv) < 2 or "5" in sys.argv: run("all on the first screen", [N], None, ())
