"""Real models, real counters, offscreen window: cold start, then a switch to
gaming mode. Saves pictures. python bench/memory_live_test.py out_dir"""
import json, os, sys, threading, time, types, urllib.request
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase
app = QApplication([])
for f in ("segoeui", "segoeuib", "seguisym"): QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{f}.ttf")
import gui, settings
from agentic import ollama
from agentic.pipeline import AgenticPipeline
cfg = settings.Settings(); cfg.save = lambda: None
for k, v in dict(SHOW_TRACE=True, GAMING_MODE=False, CAPTURE_REGION=None, CHANNEL="_bench_test").items(): cfg.set(k, v)
for m in (cfg.VISION_MODEL, cfg.AGENT_TRANSLATOR, cfg.GAMING_TRANSLATOR): ollama.unload(m)
ov = gui.Overlay(cfg); ov.resize(430, 330)
said = []; r0 = ov._render_progress
ov._progressSignal.disconnect(); ov._progressSignal.connect(lambda k, t, d: (said.append((round(time.time() - T, 1), k, t)), r0(k, t, d)))
T = time.time(); a = types.SimpleNamespace(settings=cfg, overlay=ov, stop_evt=threading.Event())
p = AgenticPipeline(a); p.start()
def spin(until, limit):
    end = time.time() + limit; snap = 0
    while time.time() < end and not until():
        app.processEvents(); time.sleep(0.03)
        if not snap and "Step 2" in ov._banner_title.text() and ov._banner_mem.text().count("GB") >= 2:
            ov.grab().save(sys.argv[1] + "/banner_live.png"); snap = 1; print("banner:", ov._banner_mem.text())
def usage(): return {k[-22:]: round(v / 2**30, 1) for k, v in ov._memory[1].items()} if ov._memory else None
spin(lambda: ov._banner_title.text().startswith("Ready"), 60); spin(lambda: False, 4)
print("normal:", usage(), ov._trace_win.memory.total.text())
ov._trace_win.tabs.setCurrentIndex(1); spin(lambda: False, 1); ov._trace_win.grab().save(sys.argv[1] + "/mem_normal.png")
cfg.set("GAMING_MODE", True); p.set_gaming_mode(True)
spin(lambda: "gaming mode" in ov._status.text() and "ready" in ov._status.text(), 30); spin(lambda: False, 4)
print("gaming:", usage(), ov._trace_win.memory.total.text()); ov._trace_win.grab().save(sys.argv[1] + "/mem_gaming.png")
for s in said: print("  banner", s)
tw = ov._trace_win; done = []; app.aboutToQuit.connect(lambda: done.append(1))
from PySide6.QtCore import QTimer
QTimer.singleShot(0, ov.close); QTimer.singleShot(4000, lambda: app.exit(9))
print("close overlay -> app exit code", app.exec(), "| agent window was open:", tw.isVisible() or "closed", "| quit:", bool(done))
