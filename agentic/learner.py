"""Learning loop: slang the agent proposes is TESTED before it is used.

For a proposed entry (term = meaning) the learner:
  1. finds this session's lines that contain the term (the test set),
  2. re-fixes each of them with the entry in the slang list,
  3. asks the model, line by line, whether the new English is better, worse
     or the same as what was shown (judging against the chat context),
  4. keeps the entry only if something got better and nothing got worse,
     otherwise reverts it (it is never used),
  5. on keep: saves it to this channel's glossary and updates the earlier
     lines it fixed, marked as learned.
Runs on its own thread; the live overlay never waits for it.
"""
import json
import os
import queue
import re
import threading
import time

from . import ollama

JUDGE = """Chat line ({lang}) from a live stream: {src}
Chat just before it:
{ctx}
Translation A: {a}
Translation B: {b}
Which translation says what the viewer meant, as natural chat English? Answer A, B, or same."""


class Learner:
    def __init__(self, model, channel, app_dir, tools, on_trace, on_update, on_stats):
        self.model, self.t = model, tools
        self.trace, self.update, self.on_stats = on_trace, on_update, on_stats
        self.path = os.path.join(app_dir, "channels", re.sub(r"[^\w.-]+", "_", channel or "default") + ".json")
        self.data = {"learned": {}, "rejected": {}}
        if os.path.exists(self.path):
            try:
                self.data = json.load(open(self.path, encoding="utf-8"))
            except ValueError:
                pass
        self.q = queue.Queue()
        self.pending = set()
        self.session_learned = self.session_rejected = 0
        threading.Thread(target=self._worker, daemon=True).start()

    # learned entries in slang_lexicon's {term: (lang, meaning)} form
    def entries(self):
        return {t: (v["lang"], v["meaning"]) for t, v in self.data["learned"].items()}

    def counts(self):
        """Learned / reverted THIS session (the badges in the trace window).
        Entries saved from earlier sessions are still used, just not counted."""
        return self.session_learned, self.session_rejected

    def propose(self, term, meaning, entry):
        term, meaning = (term or "").strip(), (meaning or "").strip()
        if not term or not meaning or len(term) > 30:
            return
        key = term.lower()
        known = {k.lower() for k in self.data["learned"]} | {k.lower() for k in self.data["rejected"]}
        if key in known or key in self.pending or self.t.lexicon_has(term):
            return
        if self.t.is_viewer(term):
            return                  # a username is not slang ("cucarachos" = cockroaches)
        self.pending.add(key)
        self.q.put((term, meaning, entry))
        self.trace(entry["id"], "learn", f'proposed "{term}" = {meaning}; testing in the background')

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def _judge(self, e, a, b):
        ctx = "\n".join(self.t.get_chat(e, 3)) or "(none)"
        msg, _ = ollama.chat(self.model, background=True, messages=[{"role": "user", "content": JUDGE.format(
            lang=e["lang"], src=e["source"], ctx=ctx, a=a, b=b)}], num_predict=3)
        ans = (msg.get("content") or "").strip().lower()
        return "b" if ans.startswith("b") else "a" if ans.startswith("a") else "same"

    def _worker(self):
        while True:
            term, meaning, origin = self.q.get()
            lid = origin["id"]
            t0 = time.perf_counter()
            try:
                tests = [e for e in self.t.lines_with(term)][-5:] or [origin]
                trial = {term: (origin["lang"], meaning)}
                better, worse, fixes = 0, 0, []
                for e in tests:
                    new = self.t.refix_with(e, trial)
                    if not new or new.strip().lower() == (e["english"] or "").strip().lower():
                        continue
                    verdict = self._judge(e, e["english"], new)
                    self.trace(lid, "tool", f'test on "{e["source"]}": "{e["english"]}" vs "{new}" -> {verdict}')
                    if verdict == "b":
                        better += 1
                        fixes.append((e, new))
                    elif verdict == "a":
                        worse += 1
                if better and not worse:
                    self.session_learned += 1
                    self.data["learned"][term] = {"lang": origin["lang"], "meaning": meaning,
                                                  "tested_on": len(tests), "better": better,
                                                  "added": time.strftime("%Y-%m-%d %H:%M")}
                    self._save()
                    self.trace(lid, "learn", f'KEPT "{term}" = {meaning} ({better} better, 0 worse, '
                                             f'{time.perf_counter() - t0:.1f}s); re-fixing {len(fixes)} earlier line(s)')
                    for e, new in fixes:
                        self.update(e, new, f'learned: {term} = {meaning}')
                else:
                    self.session_rejected += 1
                    self.data["rejected"][term] = {"meaning": meaning, "better": better, "worse": worse,
                                                   "when": time.strftime("%Y-%m-%d %H:%M")}
                    self._save()
                    self.trace(lid, "reject", f'REVERTED "{term}" = {meaning} ({better} better, {worse} worse)')
            except Exception as ex:
                self.trace(lid, "error", f"learning failed: {ex}")
            finally:
                self.pending.discard(term.lower())
                self.on_stats()
