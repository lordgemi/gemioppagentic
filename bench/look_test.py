"""Pictures of the real overlay window at several opacities over a busy
picture, on an invisible desktop. python bench/look_test.py out.png"""
import ctypes, os, sys, time
from ctypes import wintypes as W
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
u = ctypes.WinDLL("user32"); u.CreateDesktopW.restype = W.HANDLE
u.SetThreadDesktop(W.HANDLE(u.CreateDesktopW("naglook", None, None, 0, 0x10000000, None)))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter, QLinearGradient, QColor
app = QApplication([])
import gui, settings
cfg = settings.Settings(); cfg.save = lambda: None; cfg.set("SHOW_TRACE", False)
cfg.set("WINDOW_ALPHA", 0.9); cfg.set("TEXT_ALPHA", 1.0)
ov = gui.Overlay(cfg); ov.resize(380, 330)
def spin(s=0.5):
    e = time.time() + s
    while time.time() < e: app.processEvents(); time.sleep(0.01)
for i, (n, o, t, c) in enumerate([("ana", "hola a todos", "hi everyone", "#ff69b4"), ("leo", "", "nice shot bro", "#1e90ff"), ("INFJ", "아직 살아계신데", "They're still alive though.", None)]):
    ov.enqueue({"id": i, "original": o, "user": n, "text": t, "order": (1, i, 0), "color": c})
spin(0.8)
sheet = QImage(380 * 4 + 30, 330, QImage.Format_ARGB32); p = QPainter(sheet)
g = QLinearGradient(0, 0, 400, 330); g.setSpread(QLinearGradient.ReflectSpread)
for k, c in enumerate(("#e0a060", "#f4f4f0", "#5080c0", "#308050")): g.setColorAt(k / 3, QColor(c))
p.fillRect(sheet.rect(), g)
for k, (b, t, lock) in enumerate([(0.9, 1, 0), (0.3, 1, 0), (0, 1, 0), (0, 1, 1)]):
    cfg.set("WINDOW_ALPHA", b); cfg.set("TEXT_ALPHA", t); ov._apply_opacity(); ov.set_locked(bool(lock)); spin(0.4)
    p.setOpacity(ov.windowOpacity()); p.drawPixmap(390 * k, 0, ov.grab())
    ex = u.GetWindowLongW(W.HWND(ov._hwnd), -20)
    print(f"background {b} text {t} locked {lock}: click-through={bool(ex & 0x20)} window opacity={ov.windowOpacity():.2f}")
cfg.set("TEXT_ALPHA", 0.5); ov._apply_opacity(); spin(0.2); print("text 0.5 -> still locked:", bool(u.GetWindowLongW(W.HWND(ov._hwnd), -20) & 0x20))
p.end(); sheet.save(sys.argv[1])
ov.set_locked(False); ov.open_settings(); spin(); ov._settings_win.grab().save(sys.argv[1].replace(".png", "_settings.png"))
