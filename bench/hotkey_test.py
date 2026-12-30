"""One hotkey press on a real (never shown) Windows window: how many toggles,
and is click-through really off afterwards?"""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
QWidget.show = lambda self: None                 # nothing appears, no focus taken
QWidget.activateWindow = lambda self: None
QWidget.raise_ = lambda self: None
import gui, settings
cfg = settings.Settings(); cfg.save = lambda: None; cfg.set("SHOW_TRACE", False)
ov = gui.Overlay(cfg)
n = []; orig = ov.toggle_lock
ov._hotkey_filter.bind(1, lambda: (n.append(1), orig()))
ov.set_locked(True)
for want in ("unlocked", "locked", "unlocked"):
    n.clear()
    ctypes.windll.user32.PostMessageW(ov._hwnd, 0x0312, 1, 0)
    for _ in range(20): app.processEvents(); time.sleep(0.01)
    thru = bool(ov._win_ex_style() & gui._WS_EX_TRANSPARENT)
    print(f"expect {want}: toggles={len(n)} locked={ov.locked} click-through={thru}")

# tray (built, hidden), Settings closed then toggled, single copy, clean exit
import single_instance as si
print("tray:", ov._tray is not None, [a.text() for a in ov._tray_menu.actions() if a.text()] if ov._tray else "")
ov.set_locked(True); print("tray says:", ov._tray_lock.text() if ov._tray else None)
name = "nag-translate-test"; poked = []
print("nobody running:", si.already_running(name=name))
srv = si.listen(lambda: (poked.append(1), ov.bring_back()), name)
import subprocess
code = f"import sys; sys.path.insert(0, r'{os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}'); from PySide6.QtCore import QCoreApplication; a=QCoreApplication([]); import single_instance as s; print(s.already_running(name='{name}'))"
QWidget.showNormal = lambda self: None
p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
while p.poll() is None: app.processEvents(); time.sleep(0.02)
app.processEvents()
print("second copy sees the first:", p.stdout.read().strip(), "| first told:", len(poked), "| now locked:", ov.locked)
from PySide6.QtCore import QTimer
extra = QWidget(); extra.setVisible(False)
quit_ = []; app.aboutToQuit.connect(lambda: quit_.append(1))
QTimer.singleShot(50, ov.close); QTimer.singleShot(5000, lambda: (print("DID NOT QUIT"), app.exit(1)))
print("exit code after closing the overlay:", app.exec(), "| quit:", bool(quit_))
