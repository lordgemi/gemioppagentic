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
import unicodedata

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
    """Comparable text: lower case, no spaces/punctuation, no accents (the
    reader writes 'Salmón' one frame and 'Salmon' the next)."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return re.sub(r"\W+", "", "".join(c for c in s if not unicodedata.combining(c)))


def _extends(longer, shorter):
    """Is `longer` the same message as `shorter` with more at the end?"""
    if not shorter or len(longer) <= len(shorter) + 2:
        return False
    head = longer[:len(shorter)]
    return difflib.SequenceMatcher(None, head, shorter).ratio() >= 0.85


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
        self._mt_cache = collections.OrderedDict()
        self._frame_no = 0
        self._line_heights = collections.deque(maxlen=400)   # learns the chat's font size
        self._gaps = collections.deque(maxlen=400)           # ...and its message spacing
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
        """-> (english or '', translator confidence or None)

        Cached by text: chat repeats itself ("salü", "LUL", copy-pasta from
        several viewers), and a repeat costs nothing."""
        ck = (lang, _norm(msg))
        hit = self._mt_cache.get(ck)
        if hit is not None:
            self._mt_cache.move_to_end(ck)
            return hit
        res = self._translate(user, msg, lang)
        if res[0]:
            self._mt_cache[ck] = res
            while len(self._mt_cache) > 500:
                self._mt_cache.popitem(last=False)
        return res

    def _translate(self, user, msg, lang):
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
        """Already shown recently? Same text (from the same viewer, or when the
        name wasn't read), or a piece of a message already shown: a re-read
        of half a message must not appear as a new line."""
        m = _norm(msg)
        for e in self.session.lines[-40:]:
            src = _norm(e["source"])
            same_user = (user or "") == (e.get("user") or "") or not user or not e.get("user")
            if same_user and _extends(m, src):
                continue                    # longer: the rest scrolled in (see _completes)
            if same_user and difflib.SequenceMatcher(None, m, src).ratio() > 0.85:
                return True
            # Half of a message re-read later is a repeat, but only across
            # frames: two messages in one frame can share words ("Despues
            # dicen que los" then "Despues dicen que los hombres ...").
            if len(m) >= 12 and m in src and (e.get("order") or (0,))[0] < self._frame_no:
                return True
        return False

    def _is_name_only(self, name, msg):
        """An emote-only message comes back as just a username (a badge read
        as the name, the real name as the text: 'Vi: meliicy_'). Nothing to
        translate."""
        tok = msg.strip()
        if " " in tok or len(tok) < 3:
            return False
        names = list(self.viewers.people) + ([name] if name else [])
        return bool(difflib.get_close_matches(tok, names, n=1, cutoff=0.75)) or \
            bool(re.fullmatch(r"@?[A-Za-z0-9_]{3,25}_", tok))

    def _completes(self, user, msg):
        """A message read while its last line was still scrolling into view
        was shown cut short ("Salmon con verduras para que" without "veas").
        When the whole message turns up, it completes that line in place
        instead of being dropped as a repeat. -> the earlier entry or None."""
        m = _norm(msg)
        for e in reversed(self.session.lines[-15:]):
            if not e.get("at_edge"):
                continue                    # it had room below: it was complete
            src = _norm(e["source"])
            same_user = (user or "") == (e.get("user") or "") or not user or not e.get("user")
            if same_user and _extends(m, src):
                return e
        return None

    def process_frame(self, img):
        """One captured chat image -> new messages on the overlay. Returns entries.

        Lines are grouped into whole messages first (a wrapped message is one
        message, not one per screen line). A message is new when any of its
        lines has pixels never seen before; one that only scrolled is skipped."""
        bands = lines.find_bands(img)
        new = []
        # Bottom-up: chat only grows at the bottom, so the first message that
        # was already read means everything above it was read too. Stopping
        # there also keeps an old message from being re-read when its pixels
        # shift a little (hover highlight, see-through chat over video).
        for g in reversed(lines.group_messages(img, bands, self._line_heights, self._gaps)):
            if g["cut_bottom"]:
                continue                    # still scrolling in: read it next frame
            keys = [lines.line_key(lines.crop_line(img, band)) for band in g["bands"]]
            if all(k in self.seen for k in keys):
                break                       # already translated: stop looking up
            if g["cut_top"]:                # its start scrolled away: never read it
                for k in keys:
                    self.seen.add(k)
                continue
            near_edge = img.height - g["bottom"] <= 2 * (g["bands"][-1][1] - g["bands"][-1][0])
            new.append((keys, lines.crop_group(img, g), lines.name_color(img, g),
                        near_edge and not new))   # only the lowest message can be cut short
        new.reverse()                       # back to chat order (top to bottom)
        if not new:
            return []
        if bool(self.s.AGENT_YIELDS):
            ollama.FAST_PATH_IDLE.clear()      # new lines first: the agent waits
        try:
            return self._process_new(new)
        finally:
            ollama.FAST_PATH_IDLE.set()

    def _process_new(self, new):
        """Newest first, streamed: the bottom message is read and translated
        first, and each message is shown the moment it is done. Older ones
        then slot in above it, in chat order (the overlay sorts by "order").
        Message i translates while message i+1 is being read. Reads run one
        at a time: two at once on the same model measured no faster."""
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
                for slot in [x for x in slots if x[1].done()]:
                    slots.remove(slot)
                    it, fut = slot
                    try:
                        res = fut.result()
                    except Exception:
                        continue
                    e = self._show(it, *res)
                    if e is not None:
                        out.append(e)

        self._frame_no += 1
        for gi in range(len(new) - 1, -1, -1):      # bottom (newest) message first
            keys, crop, color, at_edge = new[gi]
            found, conf, _sec = self.reader.read_messages(crop)
            for k in keys:
                self.seen.add(k)
            for mi, (name, msg) in enumerate(found):
                user = self.viewers.resolve(name) if name else None
                if not msg.strip() or self._is_name_only(name, msg):
                    continue
                earlier = self._completes(user, msg)
                if earlier is not None:
                    self.pool.submit(self._complete_line, earlier, msg)
                    continue
                if self._is_repeat(user, msg):
                    continue
                lang, sure = langid.detect(msg, self.viewers.main_language(user))
                self.viewers.note(user, lang, msg)
                if lang == "English" and bool(self.s.SKIP_ENGLISH):
                    continue
                it = dict(user=user, msg=msg, lang=lang, sure=sure, conf=conf, crop=crop,
                          order=(self._frame_no, gi, mi), at_edge=at_edge,
                          color=color if mi == 0 else None)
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

    def _complete_line(self, e, msg):
        """Re-translate the full message and replace the cut-short line."""
        lang = e.get("lang") or langid.detect(msg)[0]
        eng, _conf = self.translate(e.get("user"), msg, lang)
        if not eng:
            return
        e["source"], e["english"] = msg, eng
        self.overlay.update_row(e["id"], eng, "", original=msg)

    def _show(self, it, eng, mconf, how):
        if not eng or (how == "translator" and foreign.is_same_text(it["msg"], eng)
                       and it["lang"] in ("unknown",)):
            return None
        e = self.session.add(user=it["user"], source=it["msg"], lang=it["lang"],
                             lang_sure=it["sure"], english=eng, reader_conf=it["conf"],
                             mt_conf=mconf, how=how, order=it["order"],
                             at_edge=it.get("at_edge", False))
        self.crops[e["id"]] = it["crop"]
        while len(self.crops) > 200:
            self.crops.popitem(last=False)
        self.overlay.enqueue({"id": e["id"], "original": it["msg"], "user": it["user"],
                              "text": eng, "order": it["order"], "color": it.get("color")})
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
