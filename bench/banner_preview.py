"""Render the banner states offscreen: python bench/banner_preview.py out.png"""
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap, QPainter, QFontDatabase
app = QApplication([])
for f in ("segoeui", "segoeuib", "seguisym", "malgun"):
    QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{f}.ttf")
import gui, settings
cfg = settings.Settings(); cfg.save = lambda: None; cfg.set("SHOW_TRACE", False)
ov = gui.Overlay(cfg); ov.resize(430, 330)
shots = []
for kind, title, detail, age in (
        ("busy", "Step 1 of 3: loading the chat reader", "Usually under a minute. The first start after turning on the PC is the slowest. Your chat is read as soon as this is done.", 12),
        ("busy", "Step 2 of 3: loading the translator", "x", 134),
        ("info", "Working. The chat is all English so far", "Messages in other languages appear here as soon as they come in.", 0),
        ("bad", "No text found in the chat box", "Click ⚙, then 'Select chat region…', and drag the box around the chat messages again.", 0)):
    ov._render_progress("", "", ""); ov._render_progress(kind, title, detail)
    ov._banner_t0 = time.monotonic() - age
    if kind == "busy": ov._tick_banner()
    for _ in range(5): app.processEvents(); time.sleep(0.02)
    shots.append(ov.grab())
w, h = shots[0].width(), shots[0].height()
out = QPixmap(w * 2 + 10, h * 2 + 10); out.fill("#444"); p = QPainter(out)
for i, s in enumerate(shots): p.drawPixmap((i % 2) * (w + 10), (i // 2) * (h + 10), s)
p.end(); out.save(sys.argv[1]); print("saved", out.width(), out.height())
