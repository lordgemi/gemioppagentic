"""First-run screen: installs Ollama and the model, with visible progress.

Shown only when bootstrap.is_ready() is False, so on a set-up machine the app
goes straight to the overlay. Deliberately plain and wordy — it's aimed at
someone who doesn't know what Ollama is and just wants the thing to work.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QVBoxLayout,
                               QProgressBar, QApplication)

import threading

_BG = "#0e0e12"
_TEXT = "#f2f2f5"
_MUTED = "#7a7a85"
_OK = "#7bdc8f"
_ERR = "#ff6b6b"


class SetupWindow(QWidget):
    _progress = Signal(str)
    _finished = Signal(bool, str)

    def __init__(self, on_done):
        super().__init__()
        self._on_done = on_done
        self.setWindowTitle("GemiOppagentic — first-time setup")
        self.resize(520, 260)
        self.setStyleSheet(
            f"QWidget {{ background-color: {_BG}; color: {_TEXT}; "
            f"font-family: 'Segoe UI'; font-size: 11pt; }}"
            f"QPushButton {{ background-color: #1d1d27; color: {_TEXT}; "
            f"border: 1px solid #33333e; padding: 8px 18px; }}"
            f"QPushButton:hover {{ background-color: #26262f; }}"
            f"QProgressBar {{ background-color: #1d1d27; border: none; height: 6px; }}"
            f"QProgressBar::chunk {{ background-color: #7fd1ff; }}")

        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(14)

        title = QLabel("Setting up GemiOppagentic")
        title.setStyleSheet("font-size: 16pt; font-weight: bold;")
        v.addWidget(title)

        self._blurb = QLabel(
            "This translates Korean game chat on your own PC — nothing is sent "
            "online. It needs to download the translator once (about 5 GB). "
            "This takes a while on the first run only; after that it starts "
            "straight away.")
        self._blurb.setWordWrap(True)
        self._blurb.setStyleSheet(f"color: {_MUTED};")
        v.addWidget(self._blurb)

        self._status = QLabel("Ready when you are.")
        v.addWidget(self._status)

        self._bar = QProgressBar()
        self._bar.setRange(0, 0)          # indeterminate
        self._bar.setTextVisible(False)
        self._bar.hide()
        v.addWidget(self._bar)
        v.addStretch(1)

        self._btn = QPushButton("Start setup")
        self._btn.clicked.connect(self._start)
        v.addWidget(self._btn, 0, Qt.AlignRight)

        self._progress.connect(self._status.setText)
        self._finished.connect(self._on_finished)

    def _start(self):
        self._btn.setEnabled(False)
        self._btn.setText("Working…")
        self._bar.show()

        def work():
            try:
                import bootstrap
                bootstrap.run(self._progress.emit)
                self._finished.emit(True, "")
            except Exception as e:
                self._finished.emit(False, str(e))

        threading.Thread(target=work, daemon=True).start()

    def _on_finished(self, ok, err):
        self._bar.hide()
        if ok:
            self._status.setText("All set — starting…")
            self._status.setStyleSheet(f"color: {_OK};")
            QApplication.processEvents()
            self.close()
            self._on_done()
            return
        self._status.setText(err)
        self._status.setStyleSheet(f"color: {_ERR};")
        self._btn.setEnabled(True)
        self._btn.setText("Try again")
