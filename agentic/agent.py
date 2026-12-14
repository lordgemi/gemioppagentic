"""The editor agent (qwen3.5:4b). Goal: every flagged line reads correctly in
English. Three tiers, all after the line is already on screen:

  quick fix   one turn with the context handed over up front (~1.3 s)
  self-check  back-translate the agent's own English and ask "same meaning?";
              if not, escalate (~0.7 s)
  deep fix    a real tool loop: read more chat, check the viewer, search the
              session, re-read the pixels, retranslate with a hint, and it may
              only commit an edit it has verified with back_translate (<= 8 s)

Every step is reported through on_trace for the trace window.
"""
import difflib
import json
import re
import time

from . import ollama

QUICK_SYSTEM = """You fix flagged lines in a live-stream chat translator. The context you need is below.
Call update_line with the corrected English, or keep_line if the English shown is right.
Call investigate if you cannot be sure without more evidence.
If a line is chat slang that will recur, also call propose_glossary in the same turn.
A vision re-read, when given, is the real text. First work out who/what the line is about
(fill `about`). Short chat-style English. Never translate the username.
If the English shown is still untranslated (laughter like 555/wkwk/kkk/mdr, slang, numbers
like 666, a foreign word), it is WRONG: update_line with its meaning."""

DEEP_SYSTEM = """You are the translation editor of a live-stream chat translator, investigating one
flagged line. Use tools to gather evidence: recent chat, the viewer's history, earlier uses
of a word this session, a closer re-read of the image, the translator with a hint.
Before update_line you MUST call back_translate on your English and confirm it means the
same as the original; if it does not, fix it and check again.
Finish with update_line or keep_line. Only change a slang meaning when evidence supports it.
Never translate the username. Short chat-style English."""

T_UPDATE = {"type": "function", "function": {
    "name": "update_line", "description": "FINAL: replace the English on screen.",
    "parameters": {"type": "object", "properties": {
        "about": {"type": "string", "description": "who/what the line is about, 1-4 words"},
        "english": {"type": "string"}, "reason": {"type": "string", "description": "max 8 words"}},
        "required": ["about", "english"]}}}
T_KEEP = {"type": "function", "function": {
    "name": "keep_line", "description": "FINAL: the English shown is right.",
    "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": []}}}
T_GLOSS = {"type": "function", "function": {
    "name": "propose_glossary", "description": "Suggest recurring chat slang for this channel's glossary.",
    "parameters": {"type": "object", "properties": {"term": {"type": "string"}, "meaning": {"type": "string"}},
                   "required": ["term", "meaning"]}}}
T_INVESTIGATE = {"type": "function", "function": {
    "name": "investigate", "description": "Not sure yet: hand the line to the deeper investigation.",
    "parameters": {"type": "object", "properties": {"why": {"type": "string"}}, "required": []}}}


def _tool(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in props.items()}, "required": req}}}


T_DEEP = [
    _tool("get_chat", "More chat lines before this one, oldest first.", {"count": "integer"}, []),
    _tool("viewer_profile", "A viewer's languages and recent messages.", {"name": "string"}, ["name"]),
    _tool("search_session", "Earlier lines this session containing a term, with their English.", {"term": "string"}, ["term"]),
    _tool("reread_line", "Look at the chat line's pixels again, zoomed in more.", {}, []),
    _tool("retranslate", "Ask the translator again; `hint` is short background.",
          {"text": "string", "hint": "string"}, ["text"]),
    _tool("back_translate", "Translate your English back into the original language, to check it.",
          {"english": "string"}, ["english"]),
    T_GLOSS, T_UPDATE, T_KEEP,
]


class Agent:
    def __init__(self, model, tools, on_trace, on_update, budget_s=8.0):
        """tools: object with get_chat(entry,n), profile(name), search(term, entry),
        reread(entry), retranslate(entry, text, hint), back_translate(entry, english),
        lexicon(text) -> hits, propose(term, meaning, entry)."""
        self.model, self.t, self.trace, self.update = model, tools, on_trace, on_update
        self.budget = budget_s
        self.stats = {"flagged": 0, "kept": 0, "fixed": 0, "deep": 0, "verify_fail": 0}

    # -------------------------------------------------------------- quick
    def handle(self, entry, reasons):
        self.stats["flagged"] += 1
        lid = entry["id"]
        self.trace(lid, "flag", f'{entry.get("user") or "?"}: {entry["source"]}  ->  "{entry["english"]}"  [{"; ".join(reasons)}]')
        ctx = self._context(entry, reasons)
        user = (f'Flagged line from viewer `{entry.get("user") or "?"}`.\n'
                f'Original ({entry["lang"]}): {entry["source"]}\n'
                f'English shown: {entry["english"]}\nWhy flagged: {"; ".join(reasons)}\n\n' + ctx)
        t0 = time.perf_counter()
        try:
            msg, info = ollama.chat(self.model, background=True, messages=[{"role": "system", "content": QUICK_SYSTEM},
                                                 {"role": "user", "content": user}],
                                    tools=[T_UPDATE, T_KEEP, T_INVESTIGATE, T_GLOSS], num_predict=160)
        except ollama.Preempted:
            raise                          # the worker puts the line back in the queue
        except Exception as e:
            self.trace(lid, "error", f"agent unreachable: {e}")
            return
        final = None
        for call in msg.get("tool_calls") or []:
            name, args = call["function"]["name"], ollama.tool_args(call)
            self.trace(lid, "tool", f"{name}({json.dumps(args, ensure_ascii=False)})")
            if name == "propose_glossary":
                self.t.propose(args.get("term", ""), args.get("meaning", ""), entry)
            elif name in ("update_line", "keep_line", "investigate"):
                final = (name, args)
        self.trace(lid, "time", f"quick fix {time.perf_counter() - t0:.2f}s")
        if final is None or final[0] == "investigate":
            return self.deep(entry, reasons, ctx, why=(final[1].get("why") if final else "no decision"))
        if final[0] == "keep_line":
            self.stats["kept"] += 1
            self.trace(lid, "keep", final[1].get("reason", "") or "English is right")
            return
        english = (final[1].get("english") or "").strip()
        if not english or english.lower() == (entry["english"] or "").lower():
            self.stats["kept"] += 1
            return
        # ---- self-check: does the agent's English mean the original?
        if not self.verify(entry, english):
            self.stats["verify_fail"] += 1
            return self.deep(entry, reasons, ctx, why=f'self-check failed for "{english}"')
        self._commit(entry, english, final[1].get("about", ""), final[1].get("reason", ""))

    def dry_fix(self, entry, extra_lexicon):
        """What the quick fix WOULD write with extra slang entries (the
        learner's test). Commits nothing. -> English, or None for keep."""
        ctx = self._context(entry, [], extra_lexicon)
        user = (f'Line from viewer `{entry.get("user") or "?"}`.\n'
                f'Original ({entry["lang"]}): {entry["source"]}\n'
                f'English shown: {entry["english"]}\n\n' + ctx)
        msg, _ = ollama.chat(self.model, background=True, messages=[{"role": "system", "content": QUICK_SYSTEM},
                                          {"role": "user", "content": user}],
                             tools=[T_UPDATE, T_KEEP], num_predict=120)
        for call in msg.get("tool_calls") or []:
            if call["function"]["name"] == "update_line":
                return (ollama.tool_args(call).get("english") or "").strip() or None
        return None

    def _context(self, entry, reasons, extra_lexicon=None):
        parts = ["Recent chat:"] + [f"  {l}" for l in self.t.get_chat(entry, 4)]
        parts.append(f'Viewer {entry.get("user") or "?"}: {self.t.profile(entry.get("user"))}')
        hits = self.t.lexicon(entry["source"], extra_lexicon)
        if hits:
            parts.append("Known chat slang in this line: " +
                         "; ".join(f"{t} ({l}) = {m}" for t, l, m in hits))
        uses = []
        for term, _l, _m in hits[:2]:
            uses += self.t.search(term, entry)[:3]
        if uses:
            parts += ["Earlier uses this session:"] + [f"  {u}" for u in uses]
        if any("vision" in r or "readers" in r for r in reasons):
            parts.append(f"A closer re-read of the line's image: {self.t.reread(entry)}. The first read was "
                         f"the 'Original' above. If they differ, prefer the reading that makes sense as chat "
                         f"(both can be wrong); if the English already fits the first read, keep_line.")
        return "\n".join(parts)

    def verify(self, entry, english):
        lid = entry["id"]
        t0 = time.perf_counter()
        back = self.t.back_translate(entry, english)
        self.trace(lid, "tool", f'back_translate("{english}") -> "{back}"')
        try:
            msg, _ = ollama.chat(self.model, background=True, messages=[{"role": "user", "content": (
                f'Chat line ({entry["lang"]}): {entry["source"]}\n'
                f"Its English translation, translated back: {back}\n"
                "Do they mean the same thing (ignore tone and small wording)? Answer yes or no.")}],
                num_predict=3)
            ok = (msg.get("content") or "").strip().lower().startswith("y")
        except Exception:
            ok = True
        self.trace(lid, "verify", f'{"same meaning" if ok else "meaning changed"} ({time.perf_counter() - t0:.2f}s)')
        return ok

    # -------------------------------------------------------------- deep
    def deep(self, entry, reasons, ctx, why=""):
        self.stats["deep"] += 1
        lid = entry["id"]
        self.trace(lid, "think", f"deep fix: {why}")
        t0 = time.perf_counter()
        messages = [{"role": "system", "content": DEEP_SYSTEM},
                    {"role": "user", "content": (
                        f'Flagged line from viewer `{entry.get("user") or "?"}`.\n'
                        f'Original ({entry["lang"]}): {entry["source"]}\n'
                        f'English shown: {entry["english"]}\nWhy flagged: {"; ".join(reasons)}\n\n{ctx}')}]
        checked = set()
        for _step in range(7):
            if time.perf_counter() - t0 > self.budget:
                self.trace(lid, "time", f"deep fix stopped at the {self.budget:.0f}s budget; line left as is")
                return
            try:
                msg, _ = ollama.chat(self.model, background=True, messages=messages, tools=T_DEEP, num_predict=200)
            except ollama.Preempted:
                raise
            except Exception as e:
                self.trace(lid, "error", f"agent unreachable: {e}")
                return
            messages.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                if msg.get("content"):
                    self.trace(lid, "think", msg["content"][:200])
                messages.append({"role": "user", "content": "Use a tool. Finish with update_line or keep_line."})
                continue
            for call in calls:
                name, args = call["function"]["name"], ollama.tool_args(call)
                res = self._run_deep_tool(entry, name, args, checked)
                self.trace(lid, "tool", f"{name}({json.dumps(args, ensure_ascii=False)}) -> {str(res)[:160]}")
                if res == "__done__":
                    self.trace(lid, "time", f"deep fix {time.perf_counter() - t0:.2f}s")
                    return
                messages.append({"role": "tool", "content": str(res), "tool_name": name})
        self.trace(lid, "time", "deep fix gave up after 7 steps; line left as is")

    def _run_deep_tool(self, entry, name, a, checked):
        t = self.t
        if name == "get_chat":
            return "\n".join(t.get_chat(entry, int(a.get("count") or 8))) or "no earlier chat"
        if name == "viewer_profile":
            return t.profile(a.get("name") or entry.get("user"))
        if name == "search_session":
            return "\n".join(t.search(a.get("term", ""), entry)) or "no earlier lines with that term"
        if name == "reread_line":
            return t.reread(entry, zoom=3)
        if name == "retranslate":
            return t.retranslate(entry, a.get("text") or entry["source"], a.get("hint", ""))
        if name == "back_translate":
            eng = (a.get("english") or "").strip()
            checked.add(eng.lower())
            return t.back_translate(entry, eng)
        if name == "propose_glossary":
            t.propose(a.get("term", ""), a.get("meaning", ""), entry)
            return "queued: it will be tested before it is used"
        if name == "keep_line":
            self.stats["kept"] += 1
            self.trace(entry["id"], "keep", a.get("reason", "") or "English is right")
            return "__done__"
        if name == "update_line":
            eng = (a.get("english") or "").strip()
            if eng.lower() not in checked:
                return "Rejected: call back_translate on this English first and compare meanings."
            self._commit(entry, eng, a.get("about", ""), a.get("reason", ""))
            return "__done__"
        return f"unknown tool {name}"

    @staticmethod
    def _same_meaning(old, new):
        """Edits that change nothing a viewer would notice (a full stop, a
        dash, 'Plat Emerald Mates' -> 'Plat Emerald mates') or that only cut
        words off are not fixes: they'd put a pencil mark on a line for nothing."""
        greet = {"hi", "hello", "hey", "hiya", "yo", "heya", "howdy", "sup"}
        n = lambda x: " ".join("hi" if w in greet else w
                               for w in re.findall(r"[^\W_]+", (x or "").lower()))
        a, b = n(old), n(new)
        return (not b or a == b or b in a
                or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85)

    def _commit(self, entry, english, about, reason):
        if self._same_meaning(entry["english"], english):
            self.stats["kept"] += 1
            self.trace(entry["id"], "keep", f'"{english}" says the same as what is shown')
            return
        self.stats["fixed"] += 1
        note = "; ".join(x for x in (f"about: {about}" if about else "", reason) if x)
        self.trace(entry["id"], "fix", f'"{entry["english"]}" -> "{english}"' + (f"  ({note})" if note else ""))
        self.update(entry, english, note or "fixed by the agent")
