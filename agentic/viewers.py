"""Usernames are copied, never translated. They only identify the viewer
(their language history), matched fuzzily because a name can be misread."""
import collections
import difflib
import re

_COLON = re.compile(r"^\s*([^:：]{1,30}?)\s*[:：]\s*(.*)$")


_LOOKALIKE = str.maketrans("1i|0", "lllo", "_ .-")


def _same_name(a, b):
    """Is b a misreading of a? Signs that look alike (l/1/I, O/0) and lost
    underscores: yes. Otherwise only a long name with a letter or two off and
    the same numbers: Player1 and Player2, Ana and Anna, ENTRY and ENTRY(TEST)
    are different people."""
    x, y = a.lower().translate(_LOOKALIKE), b.lower().translate(_LOOKALIKE)
    if x == y:
        return True
    return (min(len(x), len(y)) >= 6 and abs(len(x) - len(y)) <= 1
            and re.findall(r"\d", x) == re.findall(r"\d", y)
            and difflib.SequenceMatcher(None, x, y).ratio() >= 0.75)


class Viewers:
    def __init__(self):
        self.people = collections.OrderedDict()   # name -> {"langs": Counter, "recent": deque}

    def resolve(self, name):
        """Map a (possibly misread) name to a viewer already seen."""
        if not name:
            return name
        if name in self.people:
            return name
        return self._known(name) or name

    def _known(self, name):
        hits = [n for n in self.people if _same_name(n, name)]
        return max(hits, key=lambda n: difflib.SequenceMatcher(None, n, name).ratio()) if hits else None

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
                hit = self._known(cand)
                if hit:
                    return hit, " ".join(toks[n:])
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
