"""The agentic pipeline: capture -> new lines -> vision read -> name split ->
slang shortcut -> translate -> overlay, then the agent lane for lines with a
warning sign. See agentic/__init__.py for the picture."""
import collections
import concurrent.futures as cf
import difflib
import queue
import re
import threading
import time

import foreign
import ocr
import review_log
import spacing
import slang_lexicon
from settings import app_dir
from translator import Translator, TranslatorError

from . import flagger, langid, lines, ollama
from .agent import Agent
from .learner import Learner
from .reader import PaddleSecondOpinion, VisionReader
from .session import Session
from .viewers import Viewers


def _norm(s):
    return re.sub(r"\W+", "", (s or "").lower())


class Tools:
    """What the agent and the learner can do, backed by the live session."""

    def __init__(self, p):
        self.p = p

    def get_chat(self, entry, n):
        return [self.p.session.fmt(e) for e in self.p.session.before(entry["id"], n)]

    def profile(self, name):
        return self.p.viewers.profile(name) if name else "unknown viewer"

    def search(self, term, entry):
        return [self.p.session.fmt(e) for e in self.p.session.search(term, exclude=entry["id"])]

    def lines_with(self, term):
        return self.p.session.search(term, n=8)

    def lexicon(self, text, extra=None):
        learned = dict(self.p.learner.entries()) if self.p.learner else {}
        learned.update(extra or {})
        return slang_lexicon.lookup(text, learned)

    def lexicon_has(self, term):
        return any(h[0].lower() == term.lower() for h in slang_lexicon.lookup(term))

    def reread(self, entry, zoom=2):
        crop = self.p.crops.get(entry["id"])
        if crop is None:
            return "(no image kept for this line)"
        text, conf, _s = self.p.reader.read(crop, zoom=max(zoom, 3))
        return f"{text}  (confidence {conf:.2f})"

    def retranslate(self, entry, text, hint):
        tr = self.p.translator_for(entry["lang"])
        try:
            return tr.translate_batch([text], contexts=[hint or None])[0]
        except TranslatorError as e:
            return f"(translator error: {e})"

    def back_translate(self, entry, english):
        lang = entry["lang"] if entry["lang"] not in ("unknown", "English") else "Spanish"
        tr = self.p.translator_pair("English", lang)
        try:
            return tr.translate_batch([english])[0]
        except TranslatorError as e:
            return f"(translator error: {e})"

    def propose(self, term, meaning, entry):
        self.p.learner.propose(term, meaning, entry)

    def refix_with(self, entry, extra):
        return self.p.agent.dry_fix(entry, extra)


class AgenticPipeline:
    def __init__(self, app):
        self.app, self.s, self.overlay = app, app.settings, app.overlay
        s = self.s
        self.url = s.OLLAMA_URL
        self.mt_model = s.GAMING_TRANSLATOR if bool(s.GAMING_MODE) else s.AGENT_TRANSLATOR
        self.reader = VisionReader(s.VISION_MODEL, self.url, parallel=int(s.VISION_PARALLEL))
        self.paddle = PaddleSecondOpinion() if bool(s.PADDLE_SECOND_OPINION) else None
        self.session, self.viewers = Session(), Viewers()
        self.seen = lines.SeenLines()
        self.crops = collections.OrderedDict()
        self._translators = {}
        self._tl_lock = threading.Lock()
        self.pool = cf.ThreadPoolExecutor(max_workers=2)
        self._last_ko = None
        self.agent_q = queue.Queue()
        tools = self.tools = Tools(self)
        self.learner = None
        self.agent = Agent(s.AGENT_MODEL, tools, self._trace, self._update,
                           budget_s=float(s.AGENT_DEEP_BUDGET_S))
        self.learner = Learner(s.AGENT_MODEL, s.CHANNEL, app_dir(), tools,
                               self._trace, self._update, self._stats)
        spacing.add_words(__import__("main").translator_glossary_words())

    # ----------------------------------------------------------- translators
    def translator_pair(self, src, dst):
        with self._tl_lock:
            key = (src, dst)
            if key not in self._translators:
                self._translators[key] = Translator(
                    self.mt_model, self.url, src, dst, float(self.s.TRANSLATE_TIMEOUT),
                    keep_alive=self.s.OLLAMA_KEEP_ALIVE, retries=1, mt_mode=True,
                    casual=bool(self.s.CASUAL_TONE))
            return self._translators[key]

    def translator_for(self, lang):
        name = lang if lang not in ("unknown", "English") else "the original language"
        return self.translator_pair(name, "English")

    def translate(self, user, msg, lang):
        """-> (english or '', translator confidence or None)"""
        Translator.conf_reset()
        try:
            if lang == "Korean":
                tr = self.translator_pair("Korean", "English")
                if user:
                    tr.known_names = set(self.viewers.people)
                out = tr.translate_batch([spacing.space(msg)], contexts=[self._last_ko])[0]
                self._last_ko = msg
            else:
                tr = self.translator_for(lang)
                text = foreign.translatable_text(msg) or msg
                out = tr.translate_foreign(text) or tr.translate_batch([text])[0]
        except TranslatorError as e:
            self.overlay.set_status(f"translator error: {e}", ok=False)
            return "", None
        return (out or "").strip(), Translator.conf_min()

    # ----------------------------------------------------------- callbacks
    def _trace(self, line_id, kind, text):
        self.overlay.trace(line_id, kind, text)

    def _update(self, entry, english, note):
        entry["english"], entry["status"], entry["note"] = english, "fixed", note
        self.overlay.update_row(entry["id"], english, note)

    def _stats(self):
        learned, rejected = self.learner.counts()
        a = self.agent.stats
        self.overlay.set_agent_stats(
            f'flagged {a["flagged"]} | fixed {a["fixed"]} | kept {a["kept"]} | deep {a["deep"]} | '
            f'learned {learned}, rejected {rejected}')

    # ----------------------------------------------------------- workers
    def warm_up(self):
        """Load the vision/agent model and the translator before the first
        line arrives (cold, the first frame took 35 s; warm, ~1 s)."""
        self.overlay.set_status("loading models (first start)…")
        try:
            ollama.chat(self.s.VISION_MODEL, [{"role": "user", "content": "hi"}], num_predict=1)
            langid.detect("hola que tal amigos")      # lingua loads lazily: 1.65 s on first use
            self.translator_pair("Korean", "English").translate_batch(["안녕"])
            try:
                import gpu_profile
                prof = gpu_profile.current()
                mode = "gaming mode" if bool(self.s.GAMING_MODE) else "normal mode"
                self.overlay.set_status(f'ready · {prof["gpu"]["name"]} {prof["gpu"]["vram_gb"]:g} GB · {mode}', ok=True)
            except Exception:
                self.overlay.set_status("ready", ok=True)
        except Exception as e:
            self.overlay.set_status(f"model load failed: {e}", ok=False)

    def start(self):
        threading.Thread(target=lambda: (self.warm_up(), self._capture_worker()), daemon=True).start()
        threading.Thread(target=self._agent_worker, daemon=True).start()
        self._stats()

    def _agent_worker(self):
        while True:
            entry, reasons = self.agent_q.get()
            # Lines that scrolled far past are not worth fixing any more.
            if self.agent_q.qsize() > 6:
                self._trace(entry["id"], "time", "skipped: agent queue is busy (chat burst)")
                continue
            try:
                self.agent.handle(entry, reasons)
            except ollama.Preempted:
                # Busy chat kept cutting it off: try again after the burst,
                # up to AGENT_MAX_RETRIES times, then let the line be.
                entry["_retries"] = entry.get("_retries", 0) + 1
                if entry["_retries"] <= int(self.s.AGENT_MAX_RETRIES):
                    self._trace(entry["id"], "time", "paused for new chat; back in the queue")
                    self.agent_q.put((entry, reasons))
                    time.sleep(1.0)
                else:
                    self._trace(entry["id"], "time", "chat too busy; line left as shown")
            except Exception as e:
                self._trace(entry["id"], "error", f"agent error: {e}")
            self._stats()

    def _is_repeat(self, user, msg):
        for e in self.session.lines[-40:]:
            if (user or "") == (e.get("user") or "") and \
                    difflib.SequenceMatcher(None, _norm(msg), _norm(e["source"])).ratio() > 0.85:
                return True
        return False

    def process_frame(self, img):
        """One captured chat image -> new lines on the overlay. Returns entries."""
        bands = lines.find_bands(img)
        new = []
        for band in bands:
            # A line touching the top or bottom edge is cut off mid-scroll:
            # reading it would invent text. It is read once fully visible.
            if band[0] <= 1 or band[1] >= img.height - 1:
                continue
            crop = lines.crop_line(img, band)
            key = lines.line_key(crop)
            if key not in self.seen:
                new.append((key, crop))
        if not new:
            return []
        if bool(self.s.AGENT_YIELDS):
            ollama.FAST_PATH_IDLE.clear()      # new lines first: the agent waits
        try:
            return self._process_new(new)
        finally:
            ollama.FAST_PATH_IDLE.set()

    def _process_new(self, new):
        """Streamed per line: line i is translated while line i+1 is being read,
        and each line is shown the moment it and every line above it are done
        (chat order is kept). Reads run one at a time: two at once on the same
        model measured no faster (0.44 s for 2 either way)."""
        t0 = time.perf_counter()
        learned = self.learner.entries()
        slots, out = [], []                       # slots: [item, future] in chat order
        lock = threading.Lock()

        def work(it):
            short = slang_lexicon.whole_line(it["msg"], learned)
            if short is not None:
                return short, None, "dictionary"
            eng, mconf = self.translate(it["user"], it["msg"], it["lang"])
            return eng, mconf, "translator"

        def flush(_f=None):
            with lock:
                while slots and slots[0][1].done():
                    it, fut = slots.pop(0)
                    try:
                        res = fut.result()
                    except Exception:
                        continue
                    e = self._show(it, *res)
                    if e is not None:
                        out.append(e)

        for key, crop in new:
            text, conf, _sec = self.reader.read(crop)
            self.seen.add(key)
            if not text.strip():
                continue
            user, msg = self.viewers.split(text)
            if not msg.strip() or self._is_repeat(user, msg):
                continue
            lang, sure = langid.detect(msg, self.viewers.main_language(user))
            self.viewers.note(user, lang, msg)
            if lang == "English" and bool(self.s.SKIP_ENGLISH):
                continue
            it = dict(user=user, msg=msg, lang=lang, sure=sure, conf=conf, crop=crop)
            fut = self.pool.submit(work, it)
            with lock:
                slots.append([it, fut])
            fut.add_done_callback(flush)
        for _it, fut in list(slots):
            try:
                fut.result()
            except Exception:
                pass
        flush()
        self.overlay.set_status(f"{len(new)} new line(s) in {time.perf_counter() - t0:.2f}s", ok=True)
        return out

    def _show(self, it, eng, mconf, how):
        if not eng or (how == "translator" and foreign.is_same_text(it["msg"], eng)
                       and it["lang"] in ("unknown",)):
            return None
        e = self.session.add(user=it["user"], source=it["msg"], lang=it["lang"],
                             lang_sure=it["sure"], english=eng, reader_conf=it["conf"],
                             mt_conf=mconf, how=how)
        self.crops[e["id"]] = it["crop"]
        while len(self.crops) > 200:
            self.crops.popitem(last=False)
        self.overlay.enqueue({"id": e["id"], "original": it["msg"], "user": it["user"], "text": eng})
        if how == "translator":
            disagree = False
            if self.paddle is not None:
                ptxt, pscore = self.paddle.read(it["crop"])
                disagree = pscore >= 0.9 and difflib.SequenceMatcher(
                    None, _norm(ptxt), _norm((it["user"] or "") + it["msg"])).ratio() < 0.85
            reasons = flagger.signs(e, self.tools.lexicon(it["msg"]),
                                    self.session.before(e["id"], 1), disagree)
            if reasons:
                self.agent_q.put((e, reasons))
        return e

    def _capture_worker(self):
        while not self.app.stop_evt.is_set():
            region = self.s.CAPTURE_REGION
            if not region:
                time.sleep(0.5)
                continue
            try:
                img = ocr.capture(tuple(region))
                self.process_frame(img)
            except Exception as e:
                import traceback
                review_log.record("agentic_error", error=str(e), traceback=traceback.format_exc()[-2000:])
                self.overlay.set_status(f"error: {e}", ok=False)
            time.sleep(float(self.s.POLL_SECONDS))
