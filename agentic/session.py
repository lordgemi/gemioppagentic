"""Everything shown this session: what the agent's tools search and read."""
import itertools
import threading
import time


class Session:
    def __init__(self, keep=500):
        self._ids = itertools.count(1)
        self.lines = []          # dicts, oldest first
        self.keep = keep
        self.lock = threading.Lock()

    def add(self, **kw):
        with self.lock:
            e = dict(id=next(self._ids), t=time.time(), status="shown", note="", **kw)
            # Newest messages are read first, so an older one can arrive later:
            # keep the list in chat order ("order"), not arrival order.
            o = e.get("order")
            i = len(self.lines)
            if o is not None:
                while i and (self.lines[i - 1].get("order") or ()) > o:
                    i -= 1
            self.lines.insert(i, e)
            del self.lines[:-self.keep]
            return e

    def get(self, line_id):
        with self.lock:
            return next((e for e in reversed(self.lines) if e["id"] == line_id), None)

    def before(self, line_id, n=6):
        with self.lock:
            idx = next((i for i, e in enumerate(self.lines) if e["id"] == line_id), len(self.lines))
            return list(self.lines[max(0, idx - n):idx])

    def search(self, term, exclude=None, n=6):
        t = term.lower()
        with self.lock:
            hits = [e for e in self.lines if t in e["source"].lower() and e["id"] != exclude]
        return hits[-n:]

    @staticmethod
    def fmt(e):
        who = e.get("user") or "?"
        return f'{who}: {e["source"]}  -> "{e["english"]}"'
