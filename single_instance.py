"""Only one NAG-Translate at a time. Starting it again brings the running one
to the front (unlocked) instead of opening a second copy."""
import getpass
import time

from PySide6.QtNetwork import QLocalServer, QLocalSocket

NAME = "nag-translate-" + getpass.getuser()


def _poke(name):
    s = QLocalSocket()
    s.connectToServer(name)
    ok = s.waitForConnected(300)
    s.abort()
    return ok


def already_running(wait_for_exit=False, name=NAME, limit=10):
    """True when another copy runs (it was just told to show itself).
    wait_for_exit: after an update the old copy is on its way out."""
    end = time.time() + limit
    while _poke(name):
        if not wait_for_exit or time.time() > end:
            return True
        time.sleep(0.3)
    return False


def listen(on_poke, name=NAME):
    """Answer later copies. Keep the returned object alive."""
    server = QLocalServer()

    def poked():
        c = server.nextPendingConnection()
        if c is not None:
            c.deleteLater()
        on_poke()

    server.newConnection.connect(poked)
    server.listen(name)
    return server
