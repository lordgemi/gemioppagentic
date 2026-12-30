"""Always-on-top translation overlay + the one-time screen-region picker.

Same window-chrome approach as the GemiLator (douyin-translator) project:
click-through/topmost/opacity are done with direct Win32 calls on our own
HWND rather than Qt window flags, because those need to flip live while the
window stays open, and re-applying a Qt window flag forces a hide/show
(native window recreation). See that project for the fuller writeup — this
is the trimmed version for a single-column translated-line overlay (no
per-element style grid, no capture-mode/OBS toggle, no self-updater).

Thread-safety: the OCR/translate worker thread calls enqueue()/set_status(),
which emit Qt signals — Qt marshals those onto the GUI thread automatically.
"""

import os
import sys
import html
import re
import ctypes
from ctypes import wintypes
import threading
import time

import languages
import collections

from PySide6.QtCore import (Qt, QTimer, Signal, QAbstractNativeEventFilter, QRect,
                            QPoint, QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QLabel, QLineEdit, QCheckBox, QComboBox,
    QSlider, QPushButton, QGroupBox, QScrollArea, QSizeGrip,
    QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QPlainTextEdit, QProgressBar, QGraphicsEffect,
)

# ----- Win32 constants -------------------------------------------------
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_LWA_ALPHA = 0x00000002
_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

# ctypes.windll functions default to c_int for plain-integer arguments when
# no argtypes are declared. On 64-bit Python that silently mis-marshals the
# HWND-sized sentinel values SetWindowPos needs for HWND_TOPMOST (-1) and
# HWND_NOTOPMOST (-2) — confirmed by direct test: SetWindowPos returned 0
# (failure) and never actually set the topmost bit until argtypes were
# declared. This is why "Always on top" silently did nothing.
_user32 = ctypes.windll.user32
_user32.VkKeyScanW.argtypes = [ctypes.c_wchar]
_user32.VkKeyScanW.restype = ctypes.c_short
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetWindowLongW.restype = ctypes.c_long
_user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
_user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF,
                                                ctypes.c_ubyte, wintypes.DWORD]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetForegroundWindow.argtypes = []
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]

_BG = "#0e0e12"
_ZEBRA_A = "#15151d"
_ZEBRA_B = "#0e0e12"
_HEADER_BG = "#16161d"
_FIELD_BG = "#1d1d27"
_TEXT_FG = "#f2f2f5"
_MUTED_FG = "#7a7a85"
_LOCK_FG = "#ffd166"
_OK_FG = "#7bdc8f"
_ERR_FG = "#ff6b6b"
# The compose area is deliberately a shade off the chat feed, with a hard
# rule above it, so it doesn't read as just another message row.
_COMPOSE_BG = "#141420"
_COMPOSE_EDGE = "#3a3a4a"
_USER_ACCENT = "#7fd1ff"

def _rgba(colour, alpha):
    c = colour.lstrip("#")
    return f"rgba({int(c[0:2], 16)}, {int(c[2:4], 16)}, {int(c[4:6], 16)}, {round(255 * max(0.0, min(1.0, alpha)))})"


_STYLESHEET = f"""
QWidget {{ background-color: {_BG}; color: {_TEXT_FG}; }}
QGroupBox {{ border: 1px solid #33333e; border-radius: 3px; margin-top: 8px;
             color: {_MUTED_FG}; font-weight: bold; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
QLineEdit, QComboBox {{ background-color: {_FIELD_BG}; color: {_TEXT_FG};
             border: none; padding: 2px 4px; }}
QCheckBox::indicator {{ background-color: {_FIELD_BG}; border: 1px solid #33333e;
                         width: 12px; height: 12px; }}
QCheckBox::indicator:checked {{ background-color: #7fd1ff; border: 1px solid #7fd1ff; }}
QPushButton {{ background-color: {_FIELD_BG}; color: {_TEXT_FG};
               border: 1px solid #33333e; padding: 3px 10px; }}
QPushButton:hover {{ background-color: #26262f; }}
QSlider::groove:horizontal {{ background: {_FIELD_BG}; height: 4px; }}
QSlider::handle:horizontal {{ background: {_TEXT_FG}; width: 12px; margin: -5px 0; }}
"""


# ----- native global hotkeys (copied from the douyin-translator project) ---
class _MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD), ("pt_x", wintypes.LONG), ("pt_y", wintypes.LONG)]


_VK_NAME = {"esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
            "enter": 0x0D, "return": 0x0D, "backspace": 0x08, "delete": 0x2E,
            "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
            "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
for _i in range(1, 25):
    _VK_NAME[f"f{_i}"] = 0x6F + _i if _i > 12 else 0x70 + (_i - 1)


ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "nag.ico")


def install_app_icon(app):
    """The NAG-Translate icon on every window and on the taskbar. Windows
    groups a Python app under python.exe's icon unless the process has its
    own app ID, so that is set first."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("lordgemi.NAGTranslate")
    except Exception:
        pass
    if os.path.exists(ICON_PATH):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(ICON_PATH))


def _parse_hotkey(text):
    mods = _MOD_NOREPEAT
    vk = None
    for part in (text or "").lower().replace(" ", "").split("+"):
        if part in ("ctrl", "control"):
            mods |= _MOD_CONTROL
        elif part == "alt":
            mods |= _MOD_ALT
        elif part == "shift":
            mods |= _MOD_SHIFT
        elif part in ("win", "windows", "super"):
            mods |= _MOD_WIN
        elif part in _VK_NAME:
            vk = _VK_NAME[part]
        elif len(part) == 1 and part.isalnum() and part.isascii():
            vk = ord(part.upper())
        elif len(part) == 1:
            # ' ; [ and so on: their key depends on the keyboard layout. (Taking
            # the character's own number made ' mean the Right Arrow key.)
            scan = _user32.VkKeyScanW(part)
            vk = scan & 0xFF if scan != -1 else None
        elif re.fullmatch(r"vk\d+", part):
            vk = int(part[2:])
    if vk is None:
        raise ValueError(f"unrecognised hotkey: {text!r}")
    return mods, vk


class TextOutline(QGraphicsEffect):
    """A solid 1 px black edge around text: readable over any picture."""

    def boundingRectFor(self, rect):
        return rect.adjusted(-2, -2, 2, 2)

    def draw(self, painter):
        from PySide6.QtCore import QPoint
        got = self.sourcePixmap(Qt.LogicalCoordinates)
        pix, at = got if isinstance(got, tuple) else (got, QPoint(-2, -2))   # padded by boundingRectFor
        if pix.isNull():
            return
        from PySide6.QtGui import QPixmap
        dark = QPixmap(pix)
        p = QPainter(dark)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(dark.rect(), QColor(0, 0, 0))
        p.end()
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            painter.drawPixmap(at + QPoint(dx, dy), dark)
        painter.drawPixmap(at, pix)


class HotkeyEdit(QLineEdit):
    """Click it and press the keys you want; no names to type."""

    def __init__(self, value, on_set, on_listen):
        super().__init__(str(value))
        self._on_set, self._on_listen = on_set, on_listen
        self.setReadOnly(True)
        self.setToolTip("Click here, then press the key or combination you want.")
        self._before = self.text()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._before = self.text()
        self.setText("press the keys…")
        self._on_listen(True)                # the current hotkeys must not fire now

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.text() == "press the keys…":
            self.setText(self._before)
        self._on_listen(False)

    def keyPressEvent(self, event):
        vk, mods = event.nativeVirtualKey(), event.modifiers()
        if event.key() == Qt.Key_Escape and not mods:
            self.clearFocus()
            return
        if vk in (0, 0x10, 0x11, 0x12, 0x5B, 0x5C) or 0xA0 <= vk <= 0xA5:
            return                            # Ctrl, Alt, Shift, Win on their own: wait
        names = [n for n, m in (("ctrl", Qt.ControlModifier), ("alt", Qt.AltModifier),
                                ("shift", Qt.ShiftModifier), ("win", Qt.MetaModifier)) if mods & m]
        self.setText("+".join(names + [_vk_name(vk)]))
        self._on_set()
        self.clearFocus()

    def event(self, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        if event.type() == QEvent.KeyPress:      # Tab too
            self.keyPressEvent(event)
            return True
        return super().event(event)


def _vk_name(vk):
    """The name _parse_hotkey understands for a key code."""
    for name, code in _VK_NAME.items():
        if code == vk:
            return name
    ch = _user32.MapVirtualKeyW(vk, 2) & 0xFFFF
    if ch > 32 and chr(ch) != "+" and not 0x60 <= vk <= 0x6F:      # not the number pad
        name = chr(ch).lower()
        if _parse_hotkey(name)[1] == vk:
            return name
    return f"vk{vk}"


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self._callbacks = {}

    def bind(self, hotkey_id, callback):
        self._callbacks[hotkey_id] = callback

    def unbind_all(self):
        self._callbacks.clear()

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = _MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY:
                cb = self._callbacks.get(msg.wParam)
                if cb:
                    cb()
                    # Handled. Qt offers the same message a second time
                    # otherwise, and one press unlocked AND locked again.
                    return True, 0
        return False, 0


class RegionPicker(QWidget):
    """Full-desktop translucent overlay: drag a rectangle around the chat box.
    Calls on_done((left, top, right, bottom)) in absolute screen pixels, or
    on_done(None) if cancelled with Escape."""

    def __init__(self, on_done):
        super().__init__()
        self._on_done = on_done
        self._origin = None
        self._current = None
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(Qt.CrossCursor)
        screen = QApplication.primaryScreen().virtualGeometry()
        self.setGeometry(screen)
        hint = QLabel(
            "Drag a rectangle around the chat messages  ·  Esc to cancel", self)
        hint.setStyleSheet(
            "background-color: #16161d; color: #f2f2f5; padding: 6px 12px; "
            "border-radius: 4px; font-size: 11pt;")
        hint.adjustSize()
        hint.move((screen.width() - hint.width()) // 2, 40)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))
        if self._origin and self._current:
            rect = QRect(self._origin, self._current).normalized()
            p.fillRect(rect, QColor(0, 0, 0, 0))   # visually "cut out" via border only
            pen = QPen(QColor("#7fd1ff"))
            pen.setWidth(2)
            p.setPen(pen)
            p.drawRect(rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._finish(None)

    def mousePressEvent(self, event):
        self._origin = event.position().toPoint()
        self._current = self._origin
        self._origin_px = self._cursor_px()

    @staticmethod
    def _cursor_px():
        """The mouse position in real screen pixels, as Windows reports it."""
        pt = wintypes.POINT()
        return (pt.x, pt.y) if _user32.GetCursorPos(ctypes.byref(pt)) else None

    def mouseMoveEvent(self, event):
        if self._origin:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if not self._origin:
            return
        rect = QRect(self._origin, event.position().toPoint()).normalized()
        if rect.width() < 20 or rect.height() < 10:
            self._finish(None)
            return
        # Real pixels straight from Windows: right on every monitor, also when
        # they use different display scaling.
        a, b = self._origin_px, self._cursor_px()
        if a and b and abs(a[0] - b[0]) >= 20 and abs(a[1] - b[1]) >= 10:
            self._finish((min(a[0], b[0]), min(a[1], b[1]),
                          max(a[0], b[0]), max(a[1], b[1])))
            return
        origin_screen = self.mapToGlobal(QPoint(0, 0))
        left = origin_screen.x() + rect.left()
        top = origin_screen.y() + rect.top()
        # Qt reports LOGICAL (device-independent) pixels; PIL's ImageGrab
        # wants PHYSICAL ones. They're the same only at 100% display scaling,
        # which is why this went unnoticed — but Windows recommends 125% for
        # a 27" 1440p monitor and 150% for 4K, and at 125% every coordinate
        # here would be 20% short, so the captured box would sit up and to
        # the left of the chat and clip most of it.
        # (Assumes one scale factor across the desktop; a mixed-DPI
        # multi-monitor setup would need per-screen mapping.)
        dpr = self.devicePixelRatioF()
        right, bottom = left + rect.width(), top + rect.height()
        self._finish((round(left * dpr), round(top * dpr),
                      round(right * dpr), round(bottom * dpr)))

    def _finish(self, region):
        self.close()
        self._on_done(region)


# Languages for the "say something" box (Hy-MT3 translates 100+; these are
# the ones streams most often need).
SAY_AUTO_FROM = "Auto-detect"
SAY_AUTO_TO = "Chat's language"
SAY_LANGUAGES = ["English", "Korean", "Japanese", "Chinese", "Traditional Chinese",
                 "Spanish", "Portuguese", "French", "German", "Italian", "Russian",
                 "Polish", "Turkish", "Vietnamese", "Indonesian", "Tagalog", "Thai",
                 "Arabic", "Hindi", "Malay", "Dutch"]


# Agent trace: one row per step. Step names and colours.
_TRACE_STEP = {"flag": ("Flagged", "#f0a040"), "tool": ("Tool", "#6aa8ff"),
               "think": ("Thinking", "#a0a0b0"), "verify": ("Check", "#40c8c8"),
               "fix": ("Fixed \u270e", "#58d070"), "keep": ("Kept \u2713", "#9aa0aa"),
               "learn": ("Learned", "#c080ff"), "reject": ("Reverted", "#ff6060"),
               "time": ("Timing", "#707080"), "error": ("Error", "#ff5050")}
_TRACE_TOOL = {"get_chat": "Looks at earlier chat", "viewer_profile": "Checks the viewer's history",
               "search_session": "Searches this session", "reread_line": "Reads the line again (zoomed)",
               "retranslate": "Asks the translator again", "propose_glossary": "Proposes slang",
               "investigate": "Hands it to the deep check"}


def _trace_detail(kind, text):
    """A trace step in plain words instead of raw tool calls. The raw text
    stays available as the row's tooltip."""
    import json as _json
    if kind == "flag":
        m = re.match(r".*?:\s(.*)\s\s->\s\s\"(.*)\"\s\s\[(.*)\]$", text, re.S)
        if m:
            return f"Why: {m.group(3)}\nShown: \u201c{m.group(2)}\u201d"
    m = re.match(r'"(.*)" -> "(.*)"(?:\s+\((.*)\))?$', text, re.S)
    if kind == "fix" and m:
        return (f"Now: \u201c{m.group(2)}\u201d\nWas: \u201c{m.group(1)}\u201d"
                + (f"\n{m.group(3)}" if m.group(3) else ""))
    m = re.match(r'back_translate\("(.*)"\) -> "(.*)"$', text, re.S)
    if m:
        return f"Translates back: \u201c{m.group(1)}\u201d\n\u2192 \u201c{m.group(2)}\u201d"
    m = re.match(r"(\w+)\((\{.*?\})\)(?:\s->\s(.*))?$", text, re.S)
    if m:
        name, raw, result = m.group(1), m.group(2), m.group(3)
        try:
            args = _json.loads(raw)
        except ValueError:
            args = {}
        if name == "update_line":
            out = f"Proposes: \u201c{args.get('english', '')}\u201d"
            return out + (f"\nReason: {args['reason']}" if args.get("reason") else "")
        if name == "keep_line":
            return "Keeps the line" + (f": {args['reason']}" if args.get("reason") else "")
        if name == "propose_glossary":
            return f"Proposes slang: {args.get('term', '')} = {args.get('meaning', '')}"
        if name == "retranslate":
            out = f"Asks the translator again: \u201c{args.get('text', '')}\u201d"
            out += f" (hint: {args['hint']})" if args.get("hint") else ""
        elif name == "get_chat":
            out = f"Looks at earlier chat ({args.get('count', 'a few')} lines)"
        else:
            what = ", ".join(f"{v}" for v in args.values())
            out = _TRACE_TOOL.get(name, name) + (f": {what}" if what else "")
        return out + (f"\n\u2192 {result}" if result else "")
    return text


class TraceWindow(QWidget):
    """Live agent trace as a table: time, chat message, step, what happened.
    Every step about one chat message shares a background band. It only
    follows new rows while you're at the bottom, so reading never jumps."""

    MAX_ROWS = 400            # older steps are dropped (keeps it fast)

    def __init__(self, memory=None):
        super().__init__()
        from PySide6.QtWidgets import QTableWidget, QHeaderView, QAbstractItemView, QTabWidget
        self.setWindowTitle("NAG-Translate \u2014 agent trace")
        self.resize(780, 480)
        self.setStyleSheet("background-color: #16161a; color: #e6e6ea;")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.memory = memory
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: none; }"
            "QTabBar::tab { background: #1c1c24; color: #9a9aa6; padding: 7px 18px; margin-right: 2px; }"
            "QTabBar::tab:selected { background: #2b2b36; color: #f2f2f5; font-weight: bold; }")
        outer.addWidget(self.tabs)
        page = QWidget()
        self.tabs.addTab(page, "Agent trace")
        if memory is not None:
            self.tabs.addTab(memory, "Video memory")
        lay = QVBoxLayout(page)
        chips = QHBoxLayout()
        self._chips = {}
        for key, label, col in (("flagged", "Flagged", "#f0a040"), ("fixed", "Fixed", "#58d070"),
                                ("kept", "Kept", "#9aa0aa"), ("deep", "Deep", "#6aa8ff"),
                                ("learned", "Learned", "#c080ff"), ("rejected", "Reverted", "#ff6060")):
            chip = QLabel(f"{label}  <b>0</b>")
            chip.setStyleSheet(f"border: 1px solid {col}; color: {col}; border-radius: 9px; "
                               "padding: 2px 10px; font-size: 9pt;")
            chips.addWidget(chip)
            self._chips[key] = (chip, label)
        chips.addStretch(1)
        lay.addLayout(chips)
        self.stats = _StatsSink(self)          # set_agent_stats() keeps working
        t = self.table = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels(["Time", "Message", "Step", "Detail"])
        t.verticalHeader().setVisible(False)
        t.setShowGrid(False)
        t.setWordWrap(True)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setFocusPolicy(Qt.NoFocus)
        t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        h = t.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.Interactive)
        h.setSectionResizeMode(2, QHeaderView.Fixed)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.setColumnWidth(0, 74)
        t.setColumnWidth(1, 175)
        t.setColumnWidth(2, 78)
        t.setStyleSheet("QTableWidget { background-color: #101014; border: none; font-size: 9pt; }"
                        "QTableWidget::item { padding: 2px 6px; }"
                        "QHeaderView::section { background-color: #1c1c24; color: #9aa0ff; border: none;"
                        " padding: 4px 6px; font-weight: bold; }")
        lay.addWidget(t, 1)
        self._last_id = None
        self._band = False
        self._bold = None

    def set_counts(self, text):
        """'flagged 4 | fixed 0 | kept 3 | deep 0 | learned 0, rejected 0' -> badges."""
        for key, (chip, label) in self._chips.items():
            m = re.search(rf"{key}\s+(\d+)", text)
            if m:
                chip.setText(f"{label}  <b>{m.group(1)}</b>")

    def add(self, row_id, kind, text, user=None):
        from PySide6.QtWidgets import QTableWidgetItem
        from PySide6.QtGui import QFont
        t = self.table
        bar = t.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4          # only follow when at the bottom
        if self._bold is None:
            self._bold = QFont(t.font())
            self._bold.setBold(True)
        new_msg = row_id != self._last_id
        if new_msg:
            self._band = not self._band
            self._last_id = row_id
        bg = QColor("#232330" if self._band else "#101014")
        name, colour = _TRACE_STEP.get(kind, (kind, "#cccccc"))
        r = t.rowCount()
        t.insertRow(r)
        cells = (time.strftime("%H:%M:%S"),
                 (f"#{row_id}  {user}" if user else f"#{row_id}") if new_msg else "",
                 name, _trace_detail(kind, text))
        for c, val in enumerate(cells):
            it = QTableWidgetItem(val)
            it.setBackground(bg)
            it.setToolTip(text)
            it.setTextAlignment(Qt.AlignLeft | Qt.AlignTop)
            if c == 0:
                it.setForeground(QColor("#707080"))
            elif c == 1:
                it.setFont(self._bold)
            elif c == 2:
                it.setForeground(QColor(colour))
                it.setFont(self._bold)
            t.setItem(r, c, it)
        t.resizeRowToContents(r)                # this row only: cheap
        while t.rowCount() > self.MAX_ROWS:
            t.removeRow(0)
        if follow:
            t.scrollToBottom()


class _StatsSink:
    """Stands in for the old stats label: .setText() updates the badges."""

    def __init__(self, win):
        self._win = win

    def setText(self, text):
        self._win.set_counts(text)


class MemoryChart(QWidget):
    """NAG-Translate's video memory over the last three minutes."""

    SPAN = 180

    def __init__(self):
        super().__init__()
        self.points, self.top, self._mouse = collections.deque(), 16.0, None
        self.setMinimumHeight(150)
        self.setMouseTracking(True)

    def add(self, gb):
        now = time.monotonic()
        self.points.append((now, gb))
        while self.points and now - self.points[0][0] > self.SPAN:
            self.points.popleft()
        self.update()

    def mouseMoveEvent(self, event):
        self._mouse = event.position().x()
        self.update()

    def leaveEvent(self, event):
        self._mouse = None
        self.update()

    def paintEvent(self, event):
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QPolygonF
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(44, 10, self.width() - 60, self.height() - 34)
        top = max(1.0, self.top)
        y = lambda gb: area.bottom() - area.height() * min(gb, top) / top
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)
        step = 4 if top > 8 else 2
        for gb in range(0, int(top) + 1, step):
            p.setPen(QColor("#2a2a33"))
            p.drawLine(QPointF(area.left(), y(gb)), QPointF(area.right(), y(gb)))
            p.setPen(QColor("#9a9aa6"))
            p.drawText(QRectF(0, y(gb) - 8, 38, 16), Qt.AlignRight | Qt.AlignVCenter, f"{gb} GB")
        under = QRectF(area.left(), area.bottom() + 5, area.width(), 16)
        p.drawText(under, Qt.AlignLeft, "3 min ago")
        p.drawText(under, Qt.AlignRight, "now")
        if len(self.points) < 2:
            return
        now = self.points[-1][0]
        pts = [QPointF(area.right() - area.width() * (now - t) / self.SPAN, y(gb)) for t, gb in self.points]
        blue = QColor("#3987e5")
        wash = QColor(blue)
        wash.setAlphaF(0.12)
        p.setPen(Qt.NoPen)
        p.setBrush(wash)
        p.drawPolygon(QPolygonF([QPointF(pts[0].x(), area.bottom())] + pts
                                + [QPointF(pts[-1].x(), area.bottom())]))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(blue, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF(pts))
        mark = pts[-1]
        if self._mouse is not None:
            i = min(range(len(pts)), key=lambda i: abs(pts[i].x() - self._mouse))
            mark = pts[i]
            p.setPen(QColor("#5a5a66"))
            p.drawLine(QPointF(mark.x(), area.top()), QPointF(mark.x(), area.bottom()))
            tip = f"{self.points[i][1]:.1f} GB, {now - self.points[i][0]:.0f} s ago"
            wide = p.fontMetrics().horizontalAdvance(tip) + 14
            box = QRectF(min(mark.x() + 8, area.right() - wide), area.top(), wide, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#2b2b36"))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(_TEXT_FG))
            p.drawText(box, Qt.AlignCenter, tip)
        p.setPen(QPen(QColor("#16161a"), 2))
        p.setBrush(blue)
        p.drawEllipse(mark, 5, 5)


class MemoryTab(QWidget):
    """Live video memory: the total, each AI model, and the whole card."""

    def __init__(self, names, card_name, card_gb):
        """names: [(model id, label, what it does)]"""
        super().__init__()
        self.card_gb = card_gb or 16.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(10)
        head = QHBoxLayout()
        self.total = QLabel("0.0 GB")
        self.total.setStyleSheet("font-size: 30pt; font-weight: bold;")
        head.addWidget(self.total)
        side = QLabel(f"video memory used by NAG-Translate<br>"
                      f"<span style='color:#9a9aa6'>{html.escape(card_name)}, {self.card_gb:g} GB</span>")
        side.setStyleSheet("font-size: 10.5pt;")
        head.addWidget(side, 1, Qt.AlignVCenter)
        lay.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self.rows = {}
        for r, (key, label, job) in enumerate(names + [("", "Whole card", "everything, Windows and other apps too")]):
            name = QLabel(f"<b>{html.escape(label)}</b><br><span style='color:#9a9aa6'>{html.escape(job)}</span>")
            name.setStyleSheet("font-size: 9.5pt;")
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(False)
            bar.setFixedHeight(14)
            col = "#3987e5" if key else "#6a6a76"
            bar.setStyleSheet("QProgressBar { background: #24242c; border: none; border-radius: 4px; }"
                              f"QProgressBar::chunk {{ background: {col}; border-radius: 4px; }}")
            val = QLabel("")
            val.setMinimumWidth(92)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setStyleSheet("font-size: 12pt; font-weight: bold;")
            for c, w in enumerate((name, bar, val)):
                grid.addWidget(w, r, c)
            self.rows[key] = (bar, val)
        lay.addLayout(grid)
        self.chart = MemoryChart()
        self.chart.top = self.card_gb
        lay.addWidget(self.chart, 1)

    def show_usage(self, card, models):
        total = sum(models.values()) / 1024 ** 3
        self.total.setText(f"{total:.1f} GB")
        self.chart.add(total)
        for key, (bar, val) in self.rows.items():
            gb = (models.get(key, 0) if key else card) / 1024 ** 3
            bar.setValue(round(1000 * min(1.0, gb / self.card_gb)))
            on = gb >= 0.05
            val.setText(f"{gb:.1f} GB" if on else "not loaded")
            val.setStyleSheet("font-size: 12pt; font-weight: bold;" if on
                              else "font-size: 9.5pt; color: #9a9aa6;")


class Overlay(QWidget):
    _memorySignal = Signal(object, object)
    _rowSignal = Signal(dict)
    _statusSignal = Signal(str, object)
    _invokeSignal = Signal(object)
    # GemiOppagentic: in-place fixes and the agent trace
    _updateSignal = Signal(int, str, str)
    _completeSignal = Signal(int, str, str)
    _colorSignal = Signal(int, str)
    _traceSignal = Signal(int, str, str)
    _agentStatsSignal = Signal(str)
    _progressSignal = Signal(str, str, str)

    def __init__(self, cfg, on_save=None):
        app = QApplication.instance() or QApplication(sys.argv)
        install_app_icon(app)
        self.app = app
        super().__init__()

        self.cfg = cfg
        self._on_save = on_save
        self._on_close = None
        self._hwnd = None
        self.locked = False
        self._settings_win = None
        self._region_picker = None
        self._building = False
        self._stick_bottom = True
        self._row_count = 0
        self._rows = collections.deque()

        self._rowSignal.connect(self._render_row)
        self._statusSignal.connect(self._render_status)
        self._invokeSignal.connect(lambda fn: fn())
        self._updateSignal.connect(self._render_update)
        self._completeSignal.connect(self._render_complete)
        self._colorSignal.connect(self._render_color)
        self._traceSignal.connect(self._render_trace)
        self._agentStatsSignal.connect(self._render_agent_stats)
        self._progressSignal.connect(self._render_progress)
        self._memorySignal.connect(self._render_memory)
        self._memory = None              # latest (card bytes, {model: bytes})
        self._memory_names = []
        self._trace_win = None

        self._hotkey_filter = _HotkeyFilter()
        self.app.installNativeEventFilter(self._hotkey_filter)

        self.setWindowTitle("NAG-Translate")
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)   # the background has its own opacity
        self._back = 1.0
        self.setMinimumSize(240, 160)
        self.setStyleSheet(_STYLESHEET)
        self._restore_geometry(cfg.WINDOW_GEOMETRY)

        self._build_ui()

        self._hwnd = int(self.winId())
        self.show()
        self._apply_opacity()
        self._apply_topmost()
        self.set_locked(bool(cfg.START_LOCKED))

        # A single HWND_TOPMOST call can still end up buried behind a game
        # window — some games (even windowed, not fullscreen-exclusive) can
        # re-assert their own z-order via Direct3D/DirectDraw present calls
        # or a game-side "always on top" of their own, quietly undoing ours.
        # Re-applying on a timer is the standard defensive fix other overlay
        # tools use for exactly this.
        self._topmost_timer = QTimer(self)
        self._topmost_timer.timeout.connect(self._apply_topmost)
        self._topmost_timer.start(2000)
        self._build_tray()

    # ----- what is happening right now ---------------------------------------
    def _build_banner(self):
        """The strip under the title: loading steps with a running clock, or
        why nothing is being translated. Hidden while all is well."""
        box = self._banner = QFrame(self)
        box.setObjectName("banner")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)
        top = QHBoxLayout()
        self._banner_title = QLabel("")
        self._banner_title.setWordWrap(True)
        self._banner_time = QLabel("")
        self._banner_time.setStyleSheet(f"color: {_TEXT_FG}; font-size: 10pt; background: transparent;")
        top.addWidget(self._banner_title, 1)
        top.addWidget(self._banner_time, 0, Qt.AlignTop)
        lay.addLayout(top)
        bar = self._banner_bar = QProgressBar()
        bar.setRange(0, 0)                      # moving, no made-up percentage
        bar.setTextVisible(False)
        bar.setFixedHeight(5)
        bar.setStyleSheet(f"QProgressBar {{ background: {_BG}; border: none; border-radius: 2px; }}"
                          f"QProgressBar::chunk {{ background: {_USER_ACCENT}; border-radius: 2px; }}")
        lay.addWidget(bar)
        self._banner_detail = QLabel("")
        self._banner_detail.setWordWrap(True)
        self._banner_detail.setStyleSheet("color: #b4b4c0; font-size: 8.5pt; background: transparent;")
        lay.addWidget(self._banner_detail)
        self._banner_mem = QLabel("")
        self._banner_mem.setWordWrap(True)
        self._banner_mem.setStyleSheet(f"color: {_TEXT_FG}; font-size: 9pt; background: transparent;")
        lay.addWidget(self._banner_mem)
        self._banner_kind, self._banner_t0 = "", 0.0
        self._banner_timer = QTimer(self)
        self._banner_timer.timeout.connect(self._tick_banner)
        box.hide()
        return box

    def set_progress(self, kind, title="", detail=""):
        """Thread-safe. kind: 'busy' (moving bar + clock), 'info', 'bad', or
        '' to hide. The clock shows the time of the current step."""
        self._progressSignal.emit(kind or "", title, detail)

    def _render_progress(self, kind, title, detail):
        if not kind:
            self._banner_kind = ""
            self._banner_timer.stop()
            self._banner.hide()
            return
        if kind == "busy" and (self._banner_kind != "busy" or title != self._banner_title.text()):
            self._banner_t0 = time.monotonic()
        self._banner_kind, self._banner_text = kind, detail
        col = {"busy": _USER_ACCENT, "info": _OK_FG, "bad": _ERR_FG}.get(kind, _USER_ACCENT)
        self._banner.setStyleSheet(
            f"QFrame#banner {{ background-color: {_rgba(_FIELD_BG, max(self._back, 0.75))}; border-left: 3px solid {col}; }}")
        self._banner_title.setStyleSheet(
            f"color: {col}; font-size: 10pt; font-weight: bold; background: transparent;")
        self._banner_title.setText(title)
        self._banner_detail.setText(detail)
        self._banner_detail.setVisible(bool(detail))
        self._banner_bar.setVisible(kind == "busy")
        self._banner_time.setVisible(kind == "busy")
        self._banner_memory()
        if kind == "busy":
            self._banner_timer.start(1000)
            self._tick_banner()
        else:
            self._banner_timer.stop()
        self._banner.show()

    def _tick_banner(self):
        sec = int(time.monotonic() - self._banner_t0)
        self._banner_time.setText(f"{sec // 60}:{sec % 60:02d}")
        if sec >= 90:
            text = "Taking longer than usual."
            if self._memory:                  # what is really going on, no guessing
                card, models = self._memory
                text += (f" On the graphics card now: AI {sum(models.values()) / 1024 ** 3:.1f} GB, "
                         f"everything together {card / 1024 ** 3:.1f} GB.")
            self._banner_detail.setText(text + " Settings (⚙) has a problem report to copy.")
            self._banner_detail.setVisible(True)

    # ----- live video memory -------------------------------------------------
    def watch_memory(self, url, names):
        """names: [(model id, label, what it does)]. Feeds the Video memory
        tab and the loading banner."""
        from agentic import vram
        self._memory_names = list(names)
        self._monitor = vram.Monitor(url, [n[0] for n in names],
                                     lambda card, models: self._memorySignal.emit(card, models))

    def _render_memory(self, card, models):
        self._memory = (card, models)
        self._banner_memory()
        win = self._trace_win
        if win is not None and win.memory is not None:
            win.memory.show_usage(card, models)

    def _banner_memory(self):
        """While loading: what each model takes in video memory right now."""
        parts = []
        if self._banner_kind == "busy" and self._memory:
            parts = [f"{label} {self._memory[1].get(key, 0) / 1024 ** 3:.1f} GB"
                     for key, label, _job in self._memory_names if self._memory[1].get(key, 0) > 5e7]
        self._banner_mem.setText("Video memory: " + "  ·  ".join(parts) if parts else "")
        self._banner_mem.setVisible(bool(parts))

    def open_agent_window(self):
        win = self._ensure_trace_window(force=True)
        win.showNormal()
        win.raise_()

    # ----- tray icon ---------------------------------------------------------
    def _build_tray(self):
        """An icon by the clock: the way back in when the overlay is locked or
        out of sight, and a clear way to quit."""
        from PySide6.QtWidgets import QSystemTrayIcon, QMenu
        self._tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        menu = self._tray_menu = QMenu()
        self._tray_lock = menu.addAction("Lock", self._tray_toggle)
        menu.addAction("Show overlay", self.bring_back)
        menu.addAction("Agent trace and video memory", self.open_agent_window)
        menu.addAction("Settings…", self._tray_settings)
        menu.addSeparator()
        menu.addAction("Quit (AI stays loaded, next start is quick)", self.close)
        menu.addAction("Quit and free video memory", self._quit_and_free)
        tray = self._tray = QSystemTrayIcon(self.app.windowIcon(), self)
        tray.setToolTip("NAG-Translate")
        tray.setContextMenu(menu)
        tray.activated.connect(lambda why: self.bring_back()
                               if why == QSystemTrayIcon.Trigger else None)
        self._sync_tray()
        tray.show()

    def _sync_tray(self):
        if getattr(self, "_tray", None) is not None:
            self._tray_lock.setText("Unlock" if self.locked else "Lock (click-through)")

    def _tray_toggle(self):
        self.toggle_lock()

    def _quit_and_free(self):
        """Closing keeps the models loaded for a quick next start; this gives
        their video memory back, for a game that needs it."""
        self.hide()
        try:
            self.app.processEvents()
            from agentic import ollama
            ollama.free([n[0] for n in self._memory_names], str(self.cfg.OLLAMA_URL))
        except Exception:
            pass
        self.close()

    def _tray_settings(self):
        self.bring_back()
        self.open_settings()

    def bring_back(self):
        """Unlocked, on screen and in front, wherever it was."""
        spot = self.frameGeometry().center()
        if QApplication.screenAt(spot) is None:        # saved on a monitor that is gone
            self.move(QApplication.primaryScreen().availableGeometry().topLeft() + QPoint(60, 60))
        self.showNormal()
        self.set_locked(False)
        self.raise_()
        self.activateWindow()

    # ----- layout ------------------------------------------------------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setStyleSheet(f"background-color: {_HEADER_BG};")
        header.setFixedHeight(26)
        self._header = header
        hl = QHBoxLayout(header)
        hl.setContentsMargins(8, 0, 4, 0)
        if os.path.exists(ICON_PATH):
            from PySide6.QtGui import QIcon
            logo = QLabel()
            logo.setPixmap(QIcon(ICON_PATH).pixmap(16, 16))
            hl.addWidget(logo)
        title = QLabel("NAG-Translate")
        title.setStyleSheet(f"color: {_MUTED_FG}; font-weight: bold;")
        hl.addWidget(title)
        self._title_lbl = title
        hl.addStretch(1)
        self._lock_lbl = QLabel("")
        self._lock_lbl.setStyleSheet(f"color: {_LOCK_FG};")
        hl.addWidget(self._lock_lbl)
        agent = QLabel(" Agent ")
        agent.setCursor(Qt.PointingHandCursor)
        agent.setToolTip("Agent trace and video memory")
        agent.setStyleSheet(f"color: {_USER_ACCENT}; font-weight: bold; background: transparent;")
        agent.mousePressEvent = lambda e: self.open_agent_window()
        hl.addWidget(agent)
        self._agent_lbl = agent
        gear = QLabel(" ⚙ ")
        gear.setCursor(Qt.PointingHandCursor)
        gear.setStyleSheet(f"color: {_MUTED_FG}; font-size: 13pt;")
        gear.mousePressEvent = lambda e: self.open_settings()
        hl.addWidget(gear)
        self._gear_lbl = gear
        close_btn = QLabel(" ✕ ")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(f"color: {_MUTED_FG}; font-weight: bold;")
        close_btn.mousePressEvent = lambda e: self.close()
        hl.addWidget(close_btn)
        self._close_lbl = close_btn
        header.mousePressEvent = self._drag_start
        header.mouseMoveEvent = self._drag_move
        title.mousePressEvent = self._drag_start
        title.mouseMoveEvent = self._drag_move
        root.addWidget(header)
        root.addWidget(self._build_banner())

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        self._list_layout = QVBoxLayout(body)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(0)
        self._list_layout.addStretch(1)
        scroll.setWidget(body)
        body.setObjectName("chat")
        body.setAttribute(Qt.WA_StyledBackground, True)
        root.addWidget(scroll, 1)
        self._scroll = scroll
        vbar = scroll.verticalScrollBar()
        self._animating_scroll = False
        self._scroll_anim = QPropertyAnimation(vbar, b"value", self)
        self._scroll_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._scroll_anim.finished.connect(self._on_scroll_anim_finished)
        vbar.rangeChanged.connect(self._on_scroll_range_changed)
        vbar.valueChanged.connect(self._on_scroll_value_changed)

        # Reverse translation panel, pinned under the chat feed: type English,
        # get Korean on the line below, copy it with the button. Deliberately
        # NOT mixed into the chat feed above — that's incoming messages only.
        # Needs the overlay UNLOCKED: when locked the window is click-through
        # by design, so keystrokes go to the game instead.
        # The whole compose area lives in ONE panel with its own darker
        # background and a hard top rule, so it reads as a separate tool
        # rather than another chat row — that ambiguity was the complaint.
        compose = QFrame(self)
        compose.setObjectName("composePanel")
        cv = QVBoxLayout(compose)
        cv.setContentsMargins(8, 6, 8, 6)
        cv.setSpacing(5)

        # "Say something": FROM -> TO, picked right here (local translator only).
        say_row = QFrame(compose)
        say_row.setStyleSheet("background: transparent; border: none;")
        srl = QHBoxLayout(say_row)
        srl.setContentsMargins(0, 0, 0, 0)
        srl.setSpacing(4)
        caption = QLabel("✎  SAY")
        caption.setStyleSheet(
            f"color: {_MUTED_FG}; font-size: 7.5pt; font-weight: bold; "
            f"letter-spacing: 1px; background: transparent; border: none;")
        srl.addWidget(caption)
        combo_css = (f"QComboBox {{ background-color: {_BG}; color: {_TEXT_FG}; "
                     f"border: 1px solid {_COMPOSE_EDGE}; border-radius: 3px; "
                     "padding: 1px 4px; font-size: 8pt; }")
        self._say_from = QComboBox(say_row)
        self._say_to = QComboBox(say_row)
        for cb, key, auto in ((self._say_from, "SAY_FROM", SAY_AUTO_FROM),
                              (self._say_to, "SAY_TO", SAY_AUTO_TO)):
            cb.addItem(auto)
            cb.addItems(SAY_LANGUAGES)
            cur = str(self.cfg.get(key))
            if cur not in SAY_LANGUAGES and cur != auto:
                cb.addItem(cur)
            cb.setCurrentText(cur)
            cb.setStyleSheet(combo_css)
            cb.setToolTip("Left: the language you type in (Auto-detect works it out).\n"
                          "Right: the language you get, copied to the clipboard.\n"
                          "Chat's language = whatever most of the chat is writing in.")
        self._say_from.currentTextChanged.connect(self._apply_say_langs)
        self._say_to.currentTextChanged.connect(self._apply_say_langs)
        swap = QPushButton("⇄", say_row)
        swap.setFixedWidth(26)
        swap.setToolTip("Swap languages")
        swap.clicked.connect(self._swap_say_langs)
        srl.addWidget(self._say_from, 1)
        srl.addWidget(swap)
        srl.addWidget(self._say_to, 1)
        cv.addWidget(say_row)

        self._reverse_edit = QLineEdit(compose)
        self._reverse_edit.setPlaceholderText("type here, press Enter: translated + copied")
        self._reverse_edit.setToolTip(
            "Press Enter: your text is translated on this PC and the result is "
            "copied, ready to paste into chat.")
        self._reverse_edit.setMinimumHeight(28)
        # A real, visible box — and it lights up on focus so it's obvious the
        # keyboard is going here and not into the game.
        self._reverse_edit.setStyleSheet(
            "QLineEdit {"
            f"  background-color: {_BG};"
            f"  color: {_TEXT_FG};"
            f"  border: 1px solid {_COMPOSE_EDGE};"
            "   border-radius: 4px; padding: 4px 8px;"
            "}"
            "QLineEdit:focus {"
            f"  border: 1px solid {_USER_ACCENT};"
            f"  background-color: {_FIELD_BG};"
            "}")
        self._reverse_edit.returnPressed.connect(self._submit_reverse)
        cv.addWidget(self._reverse_edit)

        result_row = QFrame(compose)
        result_row.setStyleSheet("background: transparent; border: none;")
        rl = QHBoxLayout(result_row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        self._reverse_result = QLabel("")
        self._reverse_result.setWordWrap(True)
        # Selectable so the text can also be grabbed by hand, not only via the button.
        self._reverse_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._reverse_result.setStyleSheet(
            f"color: {_OK_FG}; font-family: '{self.cfg.FONT_FAMILY}'; "
            f"font-size: {int(self.cfg.FONT_SIZE)}pt; background: transparent; "
            f"border: none;")
        rl.addWidget(self._reverse_result, 1)
        self._copy_btn = QPushButton("Copy")
        self._copy_btn.setFixedWidth(56)
        self._copy_btn.setEnabled(False)
        self._copy_btn.clicked.connect(self._copy_reverse)
        rl.addWidget(self._copy_btn, 0, Qt.AlignTop)
        cv.addWidget(result_row)
        root.addWidget(compose)
        self._compose = compose

        status_bar = QFrame(self)
        status_bar.setObjectName("statusBar")
        sl = QHBoxLayout(status_bar)
        sl.setContentsMargins(6, 1, 0, 0)
        self._status = QLabel("starting…")
        self._status.setStyleSheet(f"color: {_MUTED_FG}; font-size: 8pt;")
        sl.addWidget(self._status, 1)
        grip = QSizeGrip(status_bar)
        sl.addWidget(grip, 0, Qt.AlignBottom | Qt.AlignRight)
        root.addWidget(status_bar)

    # ----- window handle / styles --------------------------------------------
    def _win_ex_style(self):
        return _user32.GetWindowLongW(self._hwnd, _GWL_EXSTYLE)

    def _set_win_ex_style(self, ex):
        _user32.SetWindowLongW(self._hwnd, _GWL_EXSTYLE, ex)

    def _apply_topmost(self):
        # Re-asserting z-order while a dropdown list is open pushes the overlay
        # over the list and Qt closes it ("dropdown closes on its own").
        if QApplication.activePopupWidget() is not None:
            return
        self._note_other_window()
        flag = _HWND_TOPMOST if bool(self.cfg.ALWAYS_ON_TOP) else _HWND_NOTOPMOST
        _user32.SetWindowPos(
            self._hwnd, flag, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def _apply_opacity(self):
        """Two separate opacities. The text's is the window's own; the
        background's is painted into the background colours only."""
        def num(key, low):
            try:
                return max(low, min(1.0, float(getattr(self.cfg, key))))
            except (ValueError, TypeError):
                return 0.9
        text, back = num("TEXT_ALPHA", 0.2), num("WINDOW_ALPHA", 0.0)
        self.setWindowOpacity(text)
        # Never quite 0: Windows lets the mouse fall through fully clear pixels,
        # and the unlocked overlay could no longer be dragged.
        a = self._back = max(0.01, min(1.0, back / text))
        self.setStyleSheet(
            _STYLESHEET
            + "QWidget { background-color: transparent; }"
            + f"QLineEdit, QComboBox, QPushButton {{ background-color: {_rgba(_FIELD_BG, max(a, 0.45))}; }}"
            + f"QAbstractItemView {{ background-color: {_FIELD_BG}; }}"
            + f"QToolTip {{ background-color: {_FIELD_BG}; color: {_TEXT_FG}; }}"
            + f"QWidget#chat {{ background-color: {_rgba(_BG, a)}; }}"
            + f"QFrame#statusBar {{ background-color: {_rgba(_HEADER_BG, a)}; }}"
            + f"QFrame#composePanel {{ background-color: {_rgba(_COMPOSE_BG, a)}; border-top: 2px solid {_rgba(_COMPOSE_EDGE, a)}; }}")
        self._show_lock_state()
        for e in self._rows:
            self._style_row(e["widget"], e["zebra"])
            e["widget"].setText(self._row_html(e["original"], e["user"], e["text"], e["zebra"],
                                               fixed=e.get("fixed", False), color=e.get("color")))
        for w in (self._title_lbl, self._lock_lbl, self._status, self._agent_lbl, self._gear_lbl, self._close_lbl):
            self._outline(w)

    def _style_row(self, lbl, zebra):
        zebra = zebra and self._back >= 0.6       # with an outline the band would turn dark
        lbl.setStyleSheet(f"background-color: {_rgba('#8890ff', 0.05 * self._back) if zebra else 'transparent'};")
        self._outline(lbl)

    def _outline(self, w):
        """A dark edge around text when there is little background behind it."""
        need = self._back < 0.6
        if need and w.graphicsEffect() is None:
            w.setGraphicsEffect(TextOutline(w))
        elif not need and w.graphicsEffect() is not None:
            w.setGraphicsEffect(None)

    def _apply_click_through(self, enable):
        ex = self._win_ex_style()
        if enable:
            ex |= _WS_EX_TRANSPARENT
        else:
            ex &= ~_WS_EX_TRANSPARENT
        self._set_win_ex_style(ex)

    def set_locked(self, locked):
        """Only the lock: mouse passes through or not. Locking lets go of the
        keyboard; unlocking never takes it (that is the typing hotkey)."""
        self.locked = locked
        self._apply_click_through(locked)
        self._compose.setVisible(not locked)
        if locked and self.isActiveWindow():
            self._leave_typing()
        self._show_lock_state()
        self._sync_tray()
        lv = getattr(self, "_lock_chk", None)
        if lv is not None:
            self._syncing_lock = True
            try:
                lv.setChecked(locked)
            except RuntimeError:
                self._lock_chk = None          # the Settings window was closed
            finally:
                self._syncing_lock = False

    def toggle_lock(self):
        self.set_locked(not self.locked)

    # ----- global hotkeys ------------------------------------------------
    def register_hotkeys(self, lock_key, type_key):
        self._hotkey_filter.unbind_all()
        self._hotkey_bad = []                 # keys that don't work, shown in the header
        used = set()
        for i, key, action in ((1, lock_key, self.toggle_lock), (2, type_key, self.toggle_typing)):
            _user32.UnregisterHotKey(self._hwnd, i)
            try:
                combo = _parse_hotkey(key)
                if combo in used or not _user32.RegisterHotKey(self._hwnd, i, *combo):
                    raise OSError("already in use")
                used.add(combo)
                self._hotkey_filter.bind(i, action)
            except Exception:
                self._hotkey_bad.append(str(key))
        self._show_lock_state()

    # ----- typing hotkey -------------------------------------------------
    def toggle_typing(self):
        """Cursor into the typing box, or back to the window you were in. Works
        while locked too: the mouse still passes through."""
        if self.isActiveWindow() and self._reverse_edit.hasFocus():
            self._leave_typing()
            return
        self._note_other_window()
        self._compose.setVisible(True)
        self.raise_()
        self.activateWindow()
        self._reverse_edit.setFocus()

    def _note_other_window(self):
        """Remember the window in front, to give the keyboard back to it."""
        front = _user32.GetForegroundWindow()
        ours = {int(w.winId()) for w in QApplication.topLevelWidgets() if w.isVisible()}
        if front and front not in ours:
            self._other_window = front

    def _leave_typing(self):
        self._reverse_edit.clearFocus()
        if self.locked:
            self._compose.setVisible(False)
        other = getattr(self, "_other_window", None)
        if other and _user32.IsWindow(other):
            _user32.SetForegroundWindow(other)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._leave_typing()
        else:
            super().keyPressEvent(event)

    def _show_lock_state(self):
        """Impossible to miss: the whole title bar changes when locked."""
        bad = getattr(self, "_hotkey_bad", [])
        if bad:
            text, bg, fg = f"{' and '.join(bad)} not available: change it in ⚙ ", "#5a1f1f", "#ffffff"
        elif self.locked:
            text, bg, fg = f"\U0001F512 LOCKED · {self.cfg.HOTKEY} ", "#7a4a00", "#ffffff"
        else:
            text, bg, fg = f"\U0001F513 {self.cfg.HOTKEY} ", _HEADER_BG, _LOCK_FG
        self._lock_lbl.setText(text)
        self._lock_lbl.setToolTip("Lock: the mouse passes through the overlay. The same key unlocks it.")
        self._lock_lbl.setStyleSheet(f"color: {fg}; font-weight: bold; background: transparent;")
        self._header.setStyleSheet(f"QFrame {{ background-color: {_rgba(bg, self._back if bg == _HEADER_BG else max(self._back, 0.6))}; }}"
                                   "QLabel { background: transparent; }")
        self._reverse_edit.setPlaceholderText(f"type here ({self.cfg.HOTKEY_TYPE}), Enter: translated + copied")

    # ----- dragging --------------------------------------------------------
    def _drag_start(self, event):
        self._drag_pos = event.globalPosition().toPoint() - self.pos()

    def _drag_move(self, event):
        # A move event can arrive without a matching _drag_start on this
        # widget instance (e.g. the press landed on a sub-widget with no
        # drag handler, or a hide/show cycle from the region picker leaves a
        # stray queued event) — observed as a live crash, guard against it.
        if self.locked or not (event.buttons() & Qt.LeftButton) or not hasattr(self, "_drag_pos"):
            return
        self.move(event.globalPosition().toPoint() - self._drag_pos)

    def _restore_geometry(self, geom_str):
        import re
        m = re.match(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", str(geom_str) or "")
        if m:
            w, h, x, y = (int(v) for v in m.groups())
            self.resize(w, h)
            self.move(x, y)
        else:
            self.resize(360, 480)
            self.move(80, 40)

    def _geometry_string(self):
        return f"{self.width()}x{self.height()}+{self.x()}+{self.y()}"

    # ----- settings panel ------------------------------------------------
    def open_settings(self):
        if self.locked:
            self.set_status("Unlock first (hotkey) to open Settings.", ok=False)
            return
        if self._settings_win is not None:
            self._settings_win.raise_()
            self._settings_win.activateWindow()
            return

        win = QDialog(self)
        win.setWindowTitle("NAG-Translate · Settings")
        win.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        win.setStyleSheet(_STYLESHEET)
        win.finished.connect(self._on_settings_closed)
        self._settings_win = win

        self._building = True
        self._save_timer = QTimer(win)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._do_save)

        layout = QVBoxLayout(win)
        layout.addWidget(self._build_general_section(win))
        layout.addWidget(self._build_translation_section(win))

        region_btn = QPushButton("Select chat region…")
        region_btn.clicked.connect(self._start_region_pick)
        layout.addWidget(region_btn)

        self._update_btn = QPushButton("Check for update")
        self._update_btn.setToolTip("Downloads the newest NAG-Translate from GitHub. Your settings, "
                                    "learned slang and AI models are kept.")
        self._update_btn.clicked.connect(self._do_update)
        layout.addWidget(self._update_btn)

        bottom = QHBoxLayout()
        self._settings_status = QLabel("changes apply instantly")
        self._settings_status.setStyleSheet(f"color: {_MUTED_FG}; font-size: 8pt;")
        bottom.addWidget(self._settings_status, 1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(win.close)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

        self._building = False
        win.show()

    def _on_settings_closed(self):
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._do_save()
        try:
            self.cfg.save()
        except Exception:
            pass
        self._settings_win = None

    def _build_general_section(self, win):
        sec = QGroupBox("General", win)
        g = QGridLayout(sec)
        r = 0

        self._always_top_chk = QCheckBox("Always on top")
        self._always_top_chk.setChecked(bool(self.cfg.ALWAYS_ON_TOP))
        self._always_top_chk.toggled.connect(self._live_change)
        g.addWidget(self._always_top_chk, r, 0, 1, 2)
        self._show_orig_chk = QCheckBox("Show original untranslated line")
        self._show_orig_chk.setChecked(bool(self.cfg.SHOW_ORIGINAL))
        self._show_orig_chk.toggled.connect(self._live_change)
        g.addWidget(self._show_orig_chk, r, 2, 1, 2)
        r += 1

        self._lock_chk = QCheckBox("Lock overlay (click-through)")
        self._lock_chk.setChecked(self.locked)
        self._lock_chk.toggled.connect(self._on_lock_toggle)
        g.addWidget(self._lock_chk, r, 0, 1, 3)
        r += 1

        g.addWidget(QLabel("Background opacity"), r, 0)
        sc = QSlider(Qt.Horizontal)
        sc.setRange(0, 100)
        sc.setValue(int(round(float(self.cfg.get("WINDOW_ALPHA")) * 100)))
        sc.valueChanged.connect(self._on_opacity)
        g.addWidget(sc, r, 1, 1, 3)
        r += 1

        g.addWidget(QLabel("Text opacity"), r, 0)
        st = QSlider(Qt.Horizontal)
        st.setRange(20, 100)
        st.setValue(int(round(float(self.cfg.get("TEXT_ALPHA")) * 100)))
        st.valueChanged.connect(self._on_text_opacity)
        g.addWidget(st, r, 1, 1, 3)
        r += 1

        g.addWidget(QLabel("Poll interval (s)"), r, 0)
        self._poll_edit = QLineEdit(str(self.cfg.get("POLL_SECONDS")))
        self._poll_edit.editingFinished.connect(self._apply_poll)
        g.addWidget(self._poll_edit, r, 1)
        r += 1

        g.addWidget(QLabel("Lock hotkey"), r, 0)
        self._hotkey_edit = HotkeyEdit(self.cfg.get("HOTKEY"), self._save_hotkeys, self._hotkeys_listen)
        g.addWidget(self._hotkey_edit, r, 1, 1, 3)
        r += 1
        g.addWidget(QLabel("Typing hotkey"), r, 0)
        self._hotkey_type_edit = HotkeyEdit(self.cfg.get("HOTKEY_TYPE"), self._save_hotkeys,
                                            self._hotkeys_listen)
        g.addWidget(self._hotkey_type_edit, r, 1, 1, 3)
        r += 1
        agent = QPushButton("Open agent trace and video memory")
        agent.clicked.connect(self.open_agent_window)
        g.addWidget(agent, r, 0, 1, 4)
        r += 1
        self._report_btn = QPushButton("Something wrong? Copy problem report")
        self._report_btn.setToolTip("Checks the graphics card, Ollama and the AI's speed. No chat text.")
        self._report_btn.clicked.connect(self._copy_report)
        g.addWidget(self._report_btn, r, 0, 1, 4)
        return sec

    def _build_translation_section(self, win):
        """Nothing to pick: each chat message's language is detected, the
        models come with the app (gaming mode switches to the small ones)."""
        sec = QGroupBox("Translation", win)
        g = QGridLayout(sec)
        note = QLabel("Chat language: detected automatically, per message\n"
                      "Shown in: English\n"
                      "Your typing box: auto-detects what you type and answers\n"
                      "in the chat's language (change it next to the box)")
        note.setStyleSheet(f"color: {_MUTED_FG};")
        g.addWidget(note, 0, 0, 1, 4)

        g.addWidget(QLabel("Mode"), 1, 0)
        self._mode_combo = QComboBox()
        self._mode_combo.addItem("Normal — best quality (~10.6 GB VRAM)", False)
        self._mode_combo.addItem("Gaming — lighter, for playing (~6.6 GB VRAM)", True)
        self._mode_combo.setCurrentIndex(1 if bool(self.cfg.GAMING_MODE) else 0)
        self._mode_combo.setToolTip(
            "Normal: Hy-MT3 7B translator, the most accurate.\n"
            "Gaming: the 1.8B translator, leaves ~4 GB more VRAM for your game.\n"
            "Switches right away, no restart.")
        self._mode_combo.currentIndexChanged.connect(self._on_mode_change)
        g.addWidget(self._mode_combo, 1, 1, 1, 3)
        return sec

    def _on_mode_change(self, idx):
        if self._building:
            return
        gaming = bool(self._mode_combo.itemData(idx))
        if gaming == bool(self.cfg.GAMING_MODE):
            return
        self.cfg.set("GAMING_MODE", gaming)
        self._schedule_save()
        self._set_settings_status(
            "switching to " + ("gaming" if gaming else "normal") + " mode…", ok=True)
        if self._on_save:
            self._on_save({"GAMING_MODE"})

    # ----- self-update ---------------------------------------------------
    def _do_update(self):
        self._update_btn.setEnabled(False)
        self._set_settings_status("checking GitHub…")
        from settings import app_dir as _app_dir
        app_dir = _app_dir()   # next to the .exe when frozen

        def work():
            try:
                import updater
                report = lambda m: self.call_soon(
                    lambda m=m: self._set_settings_status(m))
                version = updater.update(app_dir, report)
                self.call_soon(lambda: self._update_done(version))
            except Exception as e:
                self.call_soon(lambda e=e: self._update_failed(e))

        threading.Thread(target=work, daemon=True).start()

    def _update_done(self, version):
        self._set_settings_status(f"updated: {version} — restart to use it", ok=True)
        self._update_btn.setText("Restart now")
        self._update_btn.setEnabled(True)
        self._update_btn.clicked.disconnect()
        self._update_btn.clicked.connect(self._restart)

    def _update_failed(self, err):
        if str(err).startswith("already up to date"):
            self._set_settings_status(str(err), ok=True)
        else:
            self._set_settings_status(f"update failed: {err}", ok=False)
        self._update_btn.setEnabled(True)

    def _restart(self):
        import updater
        from settings import app_dir as _app_dir
        try:
            updater.relaunch(_app_dir())
        except Exception as e:
            self._set_settings_status(f"couldn't restart ({e}) — reopen it yourself",
                                      ok=False)
            return
        self.close()

    def _start_region_pick(self):
        self._settings_win.hide()
        self.hide()
        self._region_picker = RegionPicker(self._on_region_picked)
        self._region_picker.show()

    def _on_region_picked(self, region):
        self.show()
        if self._settings_win is not None:
            self._settings_win.show()
        if region:
            self.cfg.set("CAPTURE_REGION", list(region))
            self._schedule_save()
            if self._on_save:
                self._on_save({"CAPTURE_REGION"})
            self._set_settings_status(f"region set: {region}", ok=True)
        self._region_picker = None

    # ----- live apply / persistence ------------------------------------------
    def _live_change(self, *args):
        if self._building:
            return
        self.cfg.set("ALWAYS_ON_TOP", self._always_top_chk.isChecked())
        self.cfg.set("SHOW_ORIGINAL", self._show_orig_chk.isChecked())
        self._apply_topmost()
        self._schedule_save()

    def _schedule_save(self):
        # The timer belongs to the Settings window, but the From/To dropdowns
        # sit on the overlay and can change before Settings is ever opened.
        timer = getattr(self, "_save_timer", None)
        try:
            if timer is None or not timer.parent():
                raise RuntimeError
            timer.start(500)
        except RuntimeError:
            self._save_timer = QTimer(self)
            self._save_timer.setSingleShot(True)
            self._save_timer.timeout.connect(self._do_save)
            self._save_timer.start(500)

    def _do_save(self):
        try:
            self.cfg.save()
        except Exception as e:
            self._set_settings_status(f"save failed: {e}", ok=False)

    def _on_text_opacity(self, value):
        if self._building:
            return
        self.cfg.set("TEXT_ALPHA", max(0.2, min(1.0, value / 100.0)))
        self._apply_opacity()
        self._schedule_save()

    def _on_opacity(self, value):
        if self._building:
            return
        self.cfg.set("WINDOW_ALPHA", max(0.0, min(1.0, value / 100.0)))
        self._apply_opacity()
        self._schedule_save()

    def _on_lock_toggle(self, checked):
        if self._building or getattr(self, "_syncing_lock", False):
            return
        self.set_locked(checked)

    def _apply_poll(self):
        try:
            val = max(0.3, float(self._poll_edit.text().strip()))
        except (ValueError, TypeError):
            return
        self.cfg.set("POLL_SECONDS", val)
        self._schedule_save()

    def _copy_report(self):
        self._report_btn.setEnabled(False)
        self._report_btn.setText("Checking… (up to a few minutes when something is wrong)")

        def work():
            import config
            from agentic import diagnose
            text = diagnose.report(self.cfg, config.VERSION, str(self.cfg.OLLAMA_URL).rstrip("/"))
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "problem_report.txt")
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                pass

            def show():
                QApplication.clipboard().setText(text)
                self.set_status("problem report copied: paste it to whoever helps you", ok=True)
                try:
                    self._report_btn.setText("Copied. Paste it with Ctrl+V")
                    self._report_btn.setEnabled(True)
                except RuntimeError:
                    pass                     # Settings was closed meanwhile
            self.call_soon(show)
        threading.Thread(target=work, daemon=True).start()

    def _hotkeys_listen(self, on):
        """While a new hotkey is being pressed, the old ones are off."""
        if on:
            for i in (1, 2):
                _user32.UnregisterHotKey(self._hwnd, i)
        else:
            self.register_hotkeys(self.cfg.HOTKEY, self.cfg.HOTKEY_TYPE)

    def _save_hotkeys(self):
        lock = self._hotkey_edit.text().strip().lower()
        typ = self._hotkey_type_edit.text().strip().lower()
        try:
            if _parse_hotkey(lock) == _parse_hotkey(typ):
                raise ValueError("the two hotkeys must be different")
        except ValueError as e:
            self._set_settings_status(str(e), ok=False)
            self._hotkey_edit.setText(str(self.cfg.HOTKEY))
            self._hotkey_type_edit.setText(str(self.cfg.HOTKEY_TYPE))
            return
        self.cfg.set("HOTKEY", lock)
        self.cfg.set("HOTKEY_TYPE", typ)
        self._schedule_save()
        if self._on_save:
            self._on_save({"HOTKEY", "HOTKEY_TYPE"})
        bad = getattr(self, "_hotkey_bad", [])
        if bad:
            self._set_settings_status(f"{' and '.join(bad)} is used by another app: pick another", ok=False)
        else:
            self._set_settings_status(f"lock: {lock} · typing: {typ}", ok=True)

    def _set_settings_status(self, text, ok=None):
        color = _MUTED_FG
        if ok is True:
            color = _OK_FG
        elif ok is False:
            color = _ERR_FG
        try:
            self._settings_status.setText(text)
            self._settings_status.setStyleSheet(f"color: {color}; font-size: 8pt;")
        except RuntimeError:
            pass

    # ----- "say something": FROM -> TO, copied on Enter ----------------------
    def _apply_say_langs(self, *_):
        if self._building:
            return
        changed = set()
        for cb, key in ((self._say_from, "SAY_FROM"), (self._say_to, "SAY_TO")):
            if cb.currentText() != str(self.cfg.get(key)):
                self.cfg.set(key, cb.currentText())
                changed.add(key)
        if changed:
            self._schedule_save()
            self._reverse_edit.setFocus()

    def _swap_say_langs(self):
        a, b = self._say_from.currentText(), self._say_to.currentText()
        if SAY_AUTO_FROM in (a, b) or SAY_AUTO_TO in (a, b):
            return                         # the automatic choices don't swap
        self._building = True
        try:
            self._say_from.setCurrentText(b)
            self._say_to.setCurrentText(a)
        finally:
            self._building = False
        self._apply_say_langs()

    def changeEvent(self, event):
        """Clicking the unlocked overlay puts the keyboard in the typing box.
        Locked: the typing box is only there while you type."""
        super().changeEvent(event)
        try:
            from PySide6.QtCore import QEvent
            if (event.type() == QEvent.ActivationChange and self.isActiveWindow()
                    and not self.locked and not self._reverse_edit.hasFocus()
                    and not isinstance(QApplication.focusWidget(), (QComboBox, QLineEdit))):
                self._reverse_edit.setFocus()
            elif event.type() == QEvent.ActivationChange and self.locked and not self.isActiveWindow():
                self._compose.setVisible(False)
        except (AttributeError, RuntimeError):
            pass

    # ----- reverse translation -----------------------------------------------
    def set_reverse_handler(self, fn):
        """fn(english_text) — called on the GUI thread; it should do the actual
        translation OFF-thread and come back via show_reverse()."""
        self._on_reverse = fn

    def _submit_reverse(self):
        text = self._reverse_edit.text().strip()
        if not text:
            return
        handler = getattr(self, "_on_reverse", None)
        if handler is None:
            return
        self._reverse_edit.clear()
        self.set_status(f"translating: {text[:40]}…")
        handler(text)

    def show_reverse(self, original, translated, route=""):
        """Show the translation under the box and copy it: pressing Enter is
        the request to get it onto the clipboard, ready to paste into chat."""
        self._reverse_result.setText(translated)
        self._copy_btn.setEnabled(bool(translated))
        if translated:
            self._copy_reverse()
            self.set_status(f"{route + ' · ' if route else ''}copied — paste it into chat (Ctrl+V)",
                            ok=True)

    def _copy_reverse(self):
        text = self._reverse_result.text().strip()
        if not text:
            return
        try:
            QApplication.clipboard().setText(text)
            self.set_status("copied to clipboard", ok=True)
        except Exception as e:
            self.set_status(f"copy failed: {e}", ok=False)

    # ----- public, thread-safe API --------------------------------------------
    def enqueue(self, event):
        """event = {"original": str, "text": str}"""
        self._rowSignal.emit(event)

    def set_status(self, text, ok=None):
        self._statusSignal.emit(text, ok)

    def call_soon(self, fn):
        self._invokeSignal.emit(fn)

    def after(self, ms, fn):
        QTimer.singleShot(ms, fn)

    # ----- scrolling (stick-to-bottom, animated) -----------------------------
    def _on_scroll_range_changed(self, _min, maximum):
        """A new message makes the content taller. Glide down to it instead of
        snapping — an instant jump makes the text unreadable, because the line
        you were mid-way through reading is somewhere else by the time your eye
        gets there. A short ease keeps the movement traceable.

        A big jump (window resize, a burst of messages, first fill) is snapped
        rather than animated: gliding a long distance is slower to read than
        simply arriving.
        """
        if not self._stick_bottom:
            return
        vbar = self._scroll.verticalScrollBar()
        distance = maximum - vbar.value()
        if distance <= 0:
            return
        if distance > 400 or not bool(self.cfg.SMOOTH_SCROLL):
            self._set_scroll_silently(maximum)
            return
        self._scroll_anim.stop()
        try:
            self._scroll_anim.setDuration(max(0, int(self.cfg.SMOOTH_SCROLL_MS)))
        except (ValueError, TypeError):
            self._scroll_anim.setDuration(320)
        self._scroll_anim.setStartValue(vbar.value())
        self._scroll_anim.setEndValue(maximum)
        self._animating_scroll = True
        self._scroll_anim.start()

    def _set_scroll_silently(self, value):
        """Move the bar without letting valueChanged clear stick-to-bottom."""
        self._animating_scroll = True
        try:
            self._scroll.verticalScrollBar().setValue(value)
        finally:
            self._animating_scroll = False

    def _on_scroll_anim_finished(self):
        self._animating_scroll = False

    def _on_scroll_value_changed(self, value):
        # Ignore our own animation frames: without this the intermediate
        # values (which are below the maximum) would look like the user
        # scrolling up, and auto-follow would switch itself off mid-glide.
        if self._animating_scroll:
            return
        vbar = self._scroll.verticalScrollBar()
        self._stick_bottom = value >= vbar.maximum() - 2

    # ----- rendering -----------------------------------------------------
    _USER_FG = _USER_ACCENT   # one source of truth for the accent colour

    def _row_html(self, original, user, text, zebra, fixed=False, color=None):
        parts = []
        if bool(self.cfg.SHOW_ORIGINAL) and original:
            parts.append(
                f'<p style="margin:0; padding:4px 8px 0 8px; '
                f'font-family:\'{self.cfg.FONT_FAMILY}\'; font-size:{max(8, int(self.cfg.FONT_SIZE) - 2)}pt; '
                f'color:{_MUTED_FG if self._back >= 0.6 else "#c4c4d0"};">{html.escape(original)}</p>')
        # The name keeps its colour from the chat, so a line is easy to match
        # with the original; plain white/grey names use the accent colour.
        prefix = (f'<b style="color:{color or self._USER_FG};">{html.escape(user)}: </b>'
                  if user else "")
        if fixed:   # corrected by the agent after it was first shown
            prefix += f'<span style="color:{_USER_ACCENT};">&#9998; </span>'

        parts.append(
            f'<p style="margin:0; padding:2px 8px 6px 8px; '
            f'font-family:\'{self.cfg.FONT_FAMILY}\'; font-size:{int(self.cfg.FONT_SIZE)}pt; '
            f'color:{_TEXT_FG};">{prefix}{html.escape(text)}</p>')
        return "".join(parts)

    def _make_row_label(self):
        lbl = QLabel()
        lbl.setTextFormat(Qt.RichText)
        lbl.setWordWrap(True)
        lbl.setContentsMargins(0, 0, 0, 0)
        return lbl

    def _render_row(self, event):
        original = event.get("original", "")
        user = event.get("user")
        text = event.get("text", "")
        zebra = (self._row_count % 2 == 0)
        self._row_count += 1

        lbl = self._make_row_label()
        color = event.get("color")
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = None
        lbl.setText(self._row_html(original, user, text, zebra, color=color))
        self._style_row(lbl, zebra)
        entry = {"widget": lbl, "original": original, "user": user, "text": text,
                 "zebra": zebra, "id": event.get("id"), "order": event.get("order"),
                 "color": color}
        # Newest messages are shown first; an older one arriving later goes
        # above them, where it sits in the chat.
        pos = len(self._rows)
        if entry["order"] is not None:
            while pos and (self._rows[pos - 1].get("order") or ()) > entry["order"]:
                pos -= 1
        if pos == len(self._rows):
            self._list_layout.addWidget(lbl)
        else:
            self._list_layout.insertWidget(
                self._list_layout.indexOf(self._rows[pos]["widget"]), lbl)
        self._rows.insert(pos, entry)
        self._trim()

    # ----- GemiOppagentic: in-place fixes + agent trace ---------------------
    def update_row(self, row_id, text, note="", original=None):
        """Thread-safe: replace a shown line's English. With a note it is an
        agent fix (pencil mark); with original= the line was shown cut short
        and is now complete (no mark)."""
        if original is not None:
            self._completeSignal.emit(int(row_id), text, original)
            return
        self._updateSignal.emit(int(row_id), text, note or "")

    def trace(self, row_id, kind, text):
        """Thread-safe: one agent step for the trace window."""
        self._traceSignal.emit(int(row_id or 0), kind, text)

    def set_agent_stats(self, text):
        self._agentStatsSignal.emit(text)

    def set_row_color(self, row_id, color):
        """Thread-safe: give a shown line's username its colour (known once
        the whole read is finished)."""
        if re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
            self._colorSignal.emit(int(row_id), color)

    def _render_color(self, row_id, color):
        for entry in self._rows:
            if entry.get("id") == row_id:
                entry["color"] = color
                entry["widget"].setText(self._row_html(entry["original"], entry["user"],
                                                       entry["text"], entry["zebra"],
                                                       fixed=bool(entry.get("fixed")),
                                                       color=color))
                break

    def _render_complete(self, row_id, text, original):
        for entry in self._rows:
            if entry.get("id") == row_id:
                entry["text"], entry["original"] = text, original
                entry["widget"].setText(self._row_html(original, entry["user"], text,
                                                       entry["zebra"], color=entry.get("color")))
                break

    def _render_update(self, row_id, text, note):
        for entry in self._rows:
            if entry.get("id") == row_id:
                entry["text"], entry["fixed"] = text, True
                entry["widget"].setText(self._row_html(entry["original"], entry["user"], text,
                                                       entry["zebra"], fixed=True,
                                                       color=entry.get("color")))
                entry["widget"].setToolTip(note)
                break

    def _ensure_trace_window(self, force=False):
        if self._trace_win is None and (force or bool(getattr(self.cfg, "SHOW_TRACE", False))):
            memory = None
            if self._memory_names:
                import gpu_profile
                card = gpu_profile.current()["gpu"]
                memory = MemoryTab(self._memory_names, card["name"], card["vram_gb"])
            self._trace_win = TraceWindow(memory)
            self._trace_win.show()
        return self._trace_win

    _TRACE_ICON = {"flag": "!", "tool": ">", "think": "?", "verify": "=", "fix": "✎",
                   "keep": "✓", "learn": "+", "reject": "x", "time": "·", "error": "E"}

    def _render_trace(self, row_id, kind, text):
        win = self._ensure_trace_window()
        if win is not None:
            user = next((e.get("user") for e in self._rows if e.get("id") == row_id), None)
            win.add(row_id, kind, text, user)

    def _render_agent_stats(self, text):
        win = self._ensure_trace_window()
        if win is not None:
            win.stats.setText(text)

    def _trim(self):
        while len(self._rows) > self.cfg.MAX_ROWS:
            entry = self._rows.popleft()
            self._list_layout.removeWidget(entry["widget"])
            entry["widget"].deleteLater()

    def _render_status(self, text, ok):
        color = _MUTED_FG
        if ok is True:
            color = _OK_FG
        elif ok is False:
            color = _ERR_FG
        self._status.setText(text)
        self._status.setStyleSheet(f"color: {color}; font-size: 8pt;")

    # ----- lifecycle -----------------------------------------------------
    def on_close(self, callback):
        self._on_close = callback

    def closeEvent(self, event):
        try:
            self.cfg.set("WINDOW_GEOMETRY", self._geometry_string())
            self.cfg.save()
        except Exception:
            pass
        for i in (1, 2):
            _user32.UnregisterHotKey(self._hwnd, i)
        if self._on_close:
            try:
                self._on_close()
            except Exception:
                pass
        super().closeEvent(event)
        # The trace or Settings window being open used to keep the app alive
        # with no overlay: still using the GPU and holding the hotkey.
        if getattr(self, "_tray", None) is not None:
            self._tray.hide()
        self.app.quit()

    def run(self):
        return self.app.exec()
