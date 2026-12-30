"""Lock and typing hotkeys on the REAL overlay window.
  python bench/lock_test.py window   really shown, on a separate invisible desktop
  python bench/lock_test.py keys     real key presses (F22/F21), window never shown"""
import ctypes, os, sys, time
from ctypes import wintypes as W
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
u = ctypes.WinDLL("user32", use_last_error=True)
mode = sys.argv[1]
if mode == "window":
    u.CreateDesktopW.restype = W.HANDLE
    d = u.CreateDesktopW("nagtest", None, None, 0, 0x10000000, None)
    print("own desktop:", bool(d and u.SetThreadDesktop(W.HANDLE(d))))
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
if mode == "keys":
    QWidget.show = QWidget.activateWindow = QWidget.raise_ = lambda self: None
import gui, settings
cfg = settings.Settings(); cfg.save = lambda: None
cfg.set("SHOW_TRACE", False); cfg.set("CAPTURE_REGION", None)
ov = gui.Overlay(cfg)
def spin(s=0.3):
    end = time.time() + s
    while time.time() < end: app.processEvents(); time.sleep(0.01)
import config; two = hasattr(config, "HOTKEY_TYPE")
if two: ov.register_hotkeys("f22", "f21")
else: ov.register_hotkeys("f22")
print("status:", ov._status.text())
def press(i):
    if mode == "keys":
        vk = {1: 0x85, 2: 0x84}[i]; u.keybd_event(vk, 0, 0, 0); time.sleep(0.03); u.keybd_event(vk, 0, 2, 0)
    else: u.PostMessageW(W.HWND(ov._hwnd), 0x0312, i, 0)
    spin(0.5)
def state(what):
    real = u.GetWindowLongW(W.HWND(int(ov.winId())), -20)
    print(f"{what:22} locked={ov.locked!s:5} click-through={bool(real & 0x20)!s:5} same window={ov._hwnd == int(ov.winId())} "
          f"active={ov.isActiveWindow()!s:5} cursor in typing box={ov._reverse_edit.hasFocus()!s:5} label={ov._lock_lbl.text().strip()!r}")
spin(); state("start")
for n in range(4): press(1); state(f"lock key, press {n + 1}")
if two:
    press(2); state("type key (unlocked)"); press(1); state("lock key"); press(2); state("type key (locked)"); 
if mode == "window":
    u.CreateWindowExW.restype = W.HWND; u.SetForegroundWindow.argtypes = [W.HWND]; u.GetForegroundWindow.restype = W.HWND
    game = u.CreateWindowExW(0, "EDIT", "game", 0x10CF0000, 50, 50, 300, 200, None, None, None, None)
    # An invisible desktop has no "foreground" window: the active one stands in.
    u.GetActiveWindow.restype = W.HWND; u.SetActiveWindow.argtypes = [W.HWND]
    class U:
        GetForegroundWindow = staticmethod(lambda: u.GetActiveWindow())
        SetForegroundWindow = staticmethod(lambda h: u.SetActiveWindow(h))
        def __getattr__(self, n): return getattr(real_u, n)
    real_u = gui._user32; gui._user32 = U()
    where = lambda: {game: "game", ov._hwnd: "overlay"}.get(u.GetActiveWindow(), "?") + ("+cursor" if ov._reverse_edit.hasFocus() else "")
    for locked in (True, False):
        ov.set_locked(locked); u.SetActiveWindow(game); spin(); a = where()
        press(2); b = where(); press(2); c = where(); press(1); d = where(); press(1); e = where()
        press(2); f = where(); press(1); g = where()
        print(f"from the game, locked={locked}: {a} > type key: {b} > again: {c} > lock key twice: {d}, {e} | typing then lock key: {f} > {g}")
ov.set_locked(False); ov.open_settings(); spin(); press(1); state("lock key, Settings open")
if mode == "window" and two:
    # agent window: closed with X, then reopened from the header, more than once
    out = sys.argv[2] if len(sys.argv) > 2 else None
    ov._settings_win.close() if ov._settings_win else None; ov.set_locked(False); spin()
    for n in range(2):
        ov.open_agent_window(); spin(); w = ov._trace_win; a = w.isVisible(); w.close(); spin()
        print("agent window opened:", a, "| closed:", not w.isVisible())
    ov._render_trace(1, "think", "still works while closed"); print("stays closed until asked:", not w.isVisible())
    ov.enqueue({"id": 1, "original": "hola", "user": "ana", "text": "hello", "order": (1, 0, 0), "color": None}); spin(0.6)
    if out:
        ov.resize(400, 300); spin(); ov.grab().save(out + "/ov_unlocked.png"); press(1); ov.grab().save(out + "/ov_locked.png")
    ov.set_locked(False); ov._other_window = None
    ov.register_hotkeys("f22", "f22"); print("clash shown:", ov._lock_lbl.text())

if mode == "keys":
    # a symbol key as the hotkey ("'" used to mean Right Arrow)
    ov.set_locked(False); ov.register_hotkeys("'", "f21")
    for n in range(2):
        u.keybd_event(0xDE, 0, 0, 0); time.sleep(0.03); u.keybd_event(0xDE, 0, 2, 0); spin(0.4)
        print("' pressed: locked =", ov.locked)
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent, Qt
    ov.set_locked(False); ov.open_settings()
    ov._on_save = lambda c: ov.register_hotkeys(cfg.HOTKEY, cfg.HOTKEY_TYPE)
    for vk, mods, want in ((0xDE, Qt.NoModifier, "'"), (0x7A, Qt.ControlModifier | Qt.AltModifier, "ctrl+alt+f11"),
                           (0x4C, Qt.ControlModifier, "ctrl+l"), (0x61, Qt.NoModifier, "vk97"), (0x11, Qt.ControlModifier, "ctrl+l")):
        QApplication.sendEvent(ov._hotkey_edit, QKeyEvent(QEvent.KeyPress, 0, mods, 0, vk, 0)); spin(0.05)
        if vk == 0x11: want = "vk97"          # Ctrl alone changes nothing
        print("recorded", repr(cfg.HOTKEY), "expected", repr(want), "code ok:", gui._parse_hotkey(cfg.HOTKEY)[1] == (vk if vk != 0x11 else 0x61))

if mode == "window":
    # Locked: the typing box stays, takes text and Enter, and clicks still pass through.
    ov.register_hotkeys("f22", "f21"); said = []
    ov.set_reverse_handler(lambda *a, **k: said.append(a))
    ov.set_locked(True); spin(0.2)
    here = [ov._compose.isVisible()]; pos = ov.pos()
    ov.toggle_typing(); spin(0.2); here.append(ov._compose.isVisible())
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    QTest.keyClicks(ov._reverse_edit, "hello"); QTest.keyClick(ov._reverse_edit, Qt.Key_Return); spin(0.3)
    ex = u.GetWindowLongW(int(ov.winId()), -20)
    ov._leave_typing(); spin(0.2); here.append(ov._compose.isVisible())
    print("locked: typing box there before/while/after typing:", here, "| sent:", [x[0] for x in said],
          "| click-through:", bool(ex & 0x20), "| still locked:", ov.locked, "| not moved:", ov.pos() == pos)

if mode == "window":
    # Alt+Tab to the overlay (no hotkey): the cursor must be in the typing box, locked or not.
    from PySide6.QtWidgets import QWidget
    game = QWidget(); game.setWindowTitle("game"); game.show(); spin(0.2)
    ex = u.GetWindowLongW(int(ov.winId()), -20)
    print("alt+tab: listed in the switcher:", not (ex & 0x80) or bool(ex & 0x40000))
    for locked in (True, False):
        ov.set_locked(locked); ov._reverse_edit.clearFocus(); game.activateWindow(); spin(0.3)
        away = ov.isActiveWindow()
        ov.activateWindow(); spin(0.3)
        print(f"alt+tab, locked={locked}: overlay active {away} > {ov.isActiveWindow()}, cursor in typing box: {ov._reverse_edit.hasFocus()}, still locked: {ov.locked}")
