"""Usernames are copied, never translated. They only identify the viewer
(their language history), matched fuzzily because a name can be misread."""
import collections
import difflib
import re

_COLON = re.compile(r"^\s*([^:：]{1,30}?)\s*[:：]\s*(.*)$")


class Viewers:
    def __init__(self):
        self.people = collections.OrderedDict()   # name -> {"langs": Counter, "recent": deque}

    def resolve(self, name):
        """Map a (possibly misread) name to a viewer already seen."""
        if not name:
            return name
        if name in self.people:
            return name
        best = difflib.get_close_matches(name, list(self.people), n=1, cutoff=0.6)
        return best[0] if best else name

    def split(self, line):
        """'luquitas_ar: el boss' -> ('luquitas_ar', 'el boss'). SOOP has no
        colon ('노을빛 어디감?'): a known viewer's name at the start counts."""
        m = _COLON.match(line)
        if m and m.group(2).strip():
            return self.resolve(m.group(1).strip()), m.group(2).strip()
        toks = line.split()
        for n in (2, 1):
            if len(toks) > n:
                cand = "".join(toks[:n]) if n == 2 else toks[0]
                hit = difflib.get_close_matches(cand, list(self.people), n=1, cutoff=0.6)
                if hit:
                    return hit[0], " ".join(toks[n:])
        if len(toks) > 1 and len(toks[0]) >= 3:
            return toks[0], " ".join(toks[1:])        # SOOP: first token is the nick
        return None, line

    def note(self, name, lang, message):
        if not name:
            return
        p = self.people.setdefault(name, {"langs": collections.Counter(),
                                          "recent": collections.deque(maxlen=6)})
        self.people.move_to_end(name)
        if lang and lang != "unknown":
            p["langs"][lang] += 1
        p["recent"].append(message)
        while len(self.people) > 400:
            self.people.popitem(last=False)

    def main_language(self, name):
        p = self.people.get(name)
        if not p or not p["langs"]:
            return None
        return p["langs"].most_common(1)[0][0]

    def profile(self, name):
        p = self.people.get(self.resolve(name))
        if not p:
            return "no history yet"
        langs = ", ".join(f"{l} ({n})" for l, n in p["langs"].most_common(3)) or "unknown"
        recent = " | ".join(list(p["recent"])[-3:])
        return f"writes in {langs}. Recent: {recent}"
