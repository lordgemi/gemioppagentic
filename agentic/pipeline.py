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

    def is_viewer(self, term):
        """Is this a username seen in this chat?"""
        t = term.strip().lstrip("@").lower()
        return any(t == (n or "").lower() for n in self.p.viewers.people)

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


def model_label(model):
    """'hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M' -> 'Hy-MT3 7B', for people."""
    m = str(model).split("/")[-1].lower()
    size = re.search(r"(\d+(?:\.\d+)?)b\b", m)
    family = "Hy-MT3" if "hy-mt3" in m else re.split(r"[:-]", m)[0].capitalize()
    return f"{family} {size.group(1)}B" if size else family


_JAMO_SLIPS = {"2o": "2ㅇ", "2○": "2ㅇ", "2O": "2ㅇ", "≡o": "ㄹㅇ", "ㄹo": "ㄹㅇ", "≡○": "ㄹㅇ", "0天": "ㅇㅈ", "o天": "ㅇㅈ", "oo": "ㅇㅇ", "○○": "ㅇㅇ"}
# The same, as the comparison of messages sees them.
_SLIPS_NORMED = {_norm(a).replace(" ", ""): _norm(b) for a, b in _JAMO_SLIPS.items()
                 if len(_norm(a).replace(" ", "")) > 1}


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
        self.floor = lines.ChatFloor()
        self._prev_keys = []                  # the chat lines of the last capture, in order
        self._at_newest = True                # False while the chat is scrolled back
        self._whole_mode, self._whole_t, self._whole_wait = False, 0.0, 1.0
        self._whole_rows = []
        self._log = collections.deque(maxlen=60)    # [user, text] of every message read, in order
        self._banner_state, self._gpu_note = "", ""
        self._mt_cache = collections.OrderedDict()
        self._show_lock = threading.Lock()
        self._pending = set()                 # (user, text) of messages still being translated
        self._frame_no = 0
        self._name_colours = {}             # username -> '#rrggbb', kept for the session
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

    def set_gaming_mode(self, gaming):
        """Swap the translator live: new lines use the new model at once, the
        old one is unloaded from the GPU to give its VRAM back."""
        new = self.s.GAMING_TRANSLATOR if gaming else self.s.AGENT_TRANSLATOR
        with self._tl_lock:
            old, self.mt_model = self.mt_model, new
            self._translators.clear()
        self._mt_cache.clear()
        if old == new:
            return

        def work():
            mode = "gaming mode" if gaming else "normal mode"
            self.overlay.set_status(f"switching to {mode}…")
            self._say("busy", f"Switching to {mode}: loading {model_label(new)}", "Usually a few seconds.")
            try:
                ollama.unload(old, self.url)
            except Exception:
                pass
            try:
                self._load_translator()
                self._ready_status()
                self._warn_if_not_on_gpu()
                self._banner_state = "slow" if self._gpu_note else "ok"
                self._say("bad" if self._gpu_note else "", "Working, but slow", self._gpu_note)
            except Exception as e:
                self.overlay.set_status(f"{mode}: model load failed: {e}", ok=False)
                self._banner_state = "error"
                self._say("bad", f"Could not load the {mode} translator", str(e))

        threading.Thread(target=work, daemon=True).start()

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
    def _say(self, kind, title="", detail=""):
        """The banner on the overlay (tests' stub overlays may not have one)."""
        fn = getattr(self.overlay, "set_progress", None)
        if fn is not None:
            fn(kind, title, detail)

    def warm_up(self):
        """Load both models before the first line arrives (cold, the first
        frame took 35 s; warm, ~1 s), saying which step it is on. Keeps trying:
        nothing can be read until both are there."""
        steps = [(f"Step 1 of 3: loading {model_label(self.s.VISION_MODEL)}, the chat reader", self._load_reader),
                 (f"Step 2 of 3: loading {model_label(self.mt_model)}, the translator", self._load_translator)]
        for title, load in steps:
            while not self.app.stop_evt.is_set():
                self.overlay.set_status("loading AI models…")
                self._say("busy", title, "Usually under a minute. The first start after turning on the "
                          "PC is the slowest." + (" Your chat is read as soon as this is done."
                                                  if self.s.CAPTURE_REGION else
                                                  " You can already select the chat region in Settings (⚙)."))
                try:
                    load()
                    break
                except Exception as e:
                    review_log.record("load_failed", step=title, error=str(e))
                    self.overlay.set_status(f"model load failed: {e}", ok=False)
                    self._say("bad", "An AI model could not be loaded. Trying again…", str(e))
                    recover = getattr(self.app, "_recover_ollama", None)
                    if recover is not None and "HTTP Error" not in str(e):
                        recover(RuntimeError("unreachable"))     # starts Ollama when it isn't running
                    self.app.stop_evt.wait(5)
        self._ready_status()
        self._warn_if_not_on_gpu()

    def _load_reader(self):
        ollama.chat(self.s.VISION_MODEL, [{"role": "user", "content": "hi"}], num_predict=1, timeout=300)
        langid.detect("hola que tal amigos")          # lingua loads lazily: 1.65 s on first use

    def _load_translator(self):
        ollama.chat(self.mt_model, [{"role": "user", "content": "hi"}], num_predict=1, timeout=300)

    def _ready_status(self):
        try:
            import gpu_profile
            g = gpu_profile.current()["gpu"]
            mode = "gaming mode" if bool(self.s.GAMING_MODE) else "normal mode"
            self.overlay.set_status(f'ready · {g["name"]} {g["vram_gb"]:g} GB · {mode}', ok=True)
        except Exception:
            self.overlay.set_status("ready", ok=True)

    def _warn_if_not_on_gpu(self):
        """A model that doesn't fit in video memory runs partly on the CPU and
        is many times slower, with nothing else to show for it."""
        self._gpu_note = ""
        try:
            part = ollama.gpu_share([self.s.VISION_MODEL, self.mt_model])
        except Exception:
            return
        if part is not None and part < 0.97:
            review_log.record("model_on_cpu", fraction_on_gpu=round(part, 2))
            if part < 0.05:
                self._gpu_note = ("The AI is running on the processor, not on the graphics card. Restart the PC. "
                                  "If it stays like this: Settings (⚙), then Copy problem report.")
            else:
                self._gpu_note = (f"Only {part * 100:.0f}% of the AI fits in video memory. "
                                  + ("Close other apps that use the graphics card."
                                     if bool(self.s.GAMING_MODE) else
                                     "Close games or other apps, or pick Gaming mode in Settings."))

    def _progress_after_read(self, shown, english, total):
        """First results are in: the banner has done its job, or says why there
        is nothing to see."""
        if shown:
            state = "slow" if self._gpu_note else "ok"
        else:
            state = "nothing"
        if state == self._banner_state or (self._banner_state == "ok" and state != "slow"):
            return
        self._banner_state = state
        if state == "ok":
            self._say("")
        elif state == "slow":
            self._say("bad", "Working, but slow", self._gpu_note)
        else:
            self._say("info", "Working. No new messages yet",
                      "Chat appears here as soon as it comes in.")

    def start(self):
        watch = getattr(self.overlay, "watch_memory", None)
        if watch is not None:
            s = self.s
            watch(self.url, [(s.VISION_MODEL, model_label(s.VISION_MODEL), "reads the chat and runs the agent"),
                             (s.AGENT_TRANSLATOR, model_label(s.AGENT_TRANSLATOR), "translator, normal mode"),
                             (s.GAMING_TRANSLATOR, model_label(s.GAMING_TRANSLATOR), "translator, gaming mode")])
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

    @staticmethod
    def _is_fragment(msg, earlier):
        """A long message whose wrapped line starts with 'Word:' ('Twitch
        Prime: https://...') can come back split, the fragment posing as a
        message from 'Prime'. A message that repeats a long stretch of an
        earlier message (in this read, or just shown) is such a fragment."""
        m = _norm(msg)
        if len(m) < 12:
            return False
        for e in earlier:
            src = _norm(e.get("text"))
            if len(src) < 12 or (m[:8] == src[:8]
                                 and difflib.SequenceMatcher(None, m, src).ratio() > 0.85):
                continue                    # the same message said again, not a piece of it
            k = difflib.SequenceMatcher(None, m, src, autojunk=False).find_longest_match(
                0, len(m), 0, len(src)).size
            if k >= 20:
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

    def _completes(self, user, msg, tail=False):
        """A message read while its last line was still scrolling into view
        was shown cut short ("Salmon con verduras para que" without "veas").
        When the whole message turns up, it completes that line in place
        instead of being dropped as a repeat. -> the earlier entry or None."""
        m = _norm(msg)
        if tail:
            # Only the continuation was read: it belongs to the last message
            # shown, if that one sat at the bottom edge.
            last = self.session.lines[-1] if self.session.lines else None
            return last if last is not None and last.get("at_edge") else None
        for e in reversed(self.session.lines[-15:]):
            if not e.get("at_edge"):
                continue                    # it had room below: it was complete
            src = _norm(e["source"])
            same_user = (user or "") == (e.get("user") or "") or not user or not e.get("user")
            if same_user and _extends(m, src):
                return e
        return None

    # Newest lines read per call: bounds the first read (a full screen of old
    # chat) to ~2 s. Older lines are marked read without reading them.
    MAX_LINES = 18
    CONTEXT_LINES = 2

    def process_frame(self, img):
        """One captured chat image -> new messages on the overlay. Returns entries.

        Pixels only find text lines and fingerprint them (a line that just
        scrolled has the same pixels, so it isn't read again). Everything
        below the last line already read goes to the vision model in ONE
        crop, and the model decides what the messages are: where each starts
        and ends, badges, reply quotes, emote-only messages, system notices.
        No layout rules per site."""
        bands = lines.find_bands(img)
        if not bands:
            self.overlay.set_status("no text found in the chat box: select the region again", ok=False)
            if self._banner_state != "empty":
                self._banner_state = "empty"
                self._say("bad", "No text found in the chat box",
                          "Click ⚙, then 'Select chat region…', and drag the box around the chat messages again.")
            return []
        if (lines.flatness(img) < 0.6 or max(b - a for a, b in bands) > max(70, 0.35 * img.height)
                or (len(bands) == 1 and bands[0][1] >= img.height - 1)):
            return self._read_whole(img)
        self._whole_mode = False
        if bands[-1][1] >= img.height - 1:
            bands = bands[:-1]              # still scrolling in: read it next frame
        keys = [lines.line_key(lines.crop_line(img, band)) for band in bands]
        chat_end = self.floor.cut(bands, keys)     # the site's own input field isn't chat
        chat_keys = keys[:chat_end]
        spot = lines.follow(self._prev_keys, chat_keys)
        followed = spot is not None
        if followed:
            first_new, end = spot              # new = below the last line of the previous capture
        else:
            # Lost the place (first capture, a jump of a whole screen, chat
            # scrolled back): read what is on screen and line the messages up
            # with the ones read before (lines.already_read). Every line known:
            # someone scrolled back; keep the old place for when they return.
            first_new, end = 0, chat_end
            if self._prev_keys and all(k in self.seen for k in chat_keys):
                return []
        if first_new >= end:
            self._prev_keys = chat_keys
            return []
        first_new = max(first_new, end - self.MAX_LINES)
        for k in keys[:first_new]:
            self.seen.add(k)
        # The two lines above the new ones go along as context: a new line on
        # its own ("veas") can't say whose message it continues. Messages
        # already shown come back as repeats and are skipped.
        start = max(0, first_new - self.CONTEXT_LINES)
        # Context must start at the beginning of a message: two lines from
        # the middle of a long one (a 5-line bot notice) made the model guess
        # at a fragment ("Prime: https://..." read as a username). Reach up
        # to the nearest line that starts a message, at most 8 lines.
        lo = max(0, first_new - 8)
        j = first_new - 1
        while j >= lo:
            c, _w, starts = lines.name_color(img, bands[j], with_start=True)
            if c and starts:
                start = min(start, j)
                break
            j -= 1
        # How many messages the context holds: tells "said twice in a row"
        # from "read twice".
        n_ctx = sum(1 for b in bands[start:first_new]
                    if all(lines.name_color(img, b, with_start=True)[::2]))
        if bool(self.s.AGENT_YIELDS):
            ollama.FAST_PATH_IDLE.clear()      # new lines first: the agent waits
        try:
            out = self._process_new(img, bands[start:end], keys[first_new:end],
                                    n_ctx if followed and start < first_new else None, followed)
            if self._at_newest:
                self._prev_keys = chat_keys    # only after a read that worked
            return out
        finally:
            ollama.FAST_PATH_IDLE.set()

    def _read_whole(self, img):
        """Chat on top of a picture or video: text lines can't be told apart
        from the background by pixels (one giant "line"). The model reads the
        whole box instead, and the messages are lined up with the ones read
        before. Slower than following lines, but works on any background."""
        if not self._whole_mode:
            self._whole_mode = True
            self._whole_rows = []           # what the last few reads saw in the box
            self._prev_keys = []
            self._trace(0, "time", "chat is over a picture: reading the whole box each time")
        elif time.monotonic() - self._whole_t < self._whole_wait:
            return []                       # leave the GPU some air: the picture always changes
        before = list(self._log)
        try:
            return self._process_new(img, [(0, img.height)], [], None, False,
                                     n_lines=max(4, min(24, img.height // 24)))
        finally:
            self._whole_t = time.monotonic()
            self._whole_wait = 1.0 if self._log != before else 2.0      # quiet chat: look less often

    def _process_new(self, img, bands, keys, n_ctx, followed, n_lines=None):
        """Read the new lines in one streamed call. Each message is handled
        the moment the model has written it: translated in parallel and shown
        as soon as it is done (the overlay keeps chat order)."""
        t0 = time.perf_counter()
        learned = self.learner.entries()
        out, futs, got = [], [], []
        english = [0]
        top = max(0, bands[0][0] - 2)
        bottom = min(img.height, bands[-1][1] + 2)
        crop = img.crop((0, top, img.width, bottom))
        rel = [(a - top, b - top) for a, b in bands]
        self._frame_no += 1
        frame = self._frame_no
        # Messages read before this one, in order. The read starts with a
        # message or two of context: those continue this list and are skipped.
        # The first one that doesn't is new, and so is everything below it.
        log = list(self._log)
        ctx = {"on": n_ctx is not None, "at": None}
        self._at_newest = True

        def alike(old, new):
            (u, o), (v, m) = old, new
            o, m = (_SLIPS_NORMED.get(t.replace(" ", ""), t) for t in (o, m))
            if bool(u) != bool(v):          # the name was read as part of the text in one of them
                a, b = _norm(f"{u} {o}"), _norm(f"{v} {m}")
                if difflib.SequenceMatcher(None, a, b).ratio() > 0.85:
                    return True
            elif u and u == v:              # "Nuts | Nuts has joined" and "Nuts | has joined"
                name = _norm(u)
                o, m = (t[len(name):].strip() if t.startswith(name + " ") else t for t in (o, m))
            # A name misread beyond recognition still counts as the same line.
            near = not u or not v or u == v or difflib.SequenceMatcher(None, u, v).ratio() >= 0.6
            return near and (
                difflib.SequenceMatcher(None, m, o).ratio() > 0.85 or (len(m) >= 12 and m in o))

        def is_context(user, msg):
            def same(i):
                return alike(log[i], (user or "", _norm(msg)))
            if not ctx["on"]:
                return False
            if ctx["at"] is None:
                near = list(range(len(log) - 1, max(-1, len(log) - 7), -1))
                near.sort(key=lambda i: i != len(log) - n_ctx)      # the expected place first
            else:
                near = [ctx["at"] + 1] if ctx["at"] + 1 < len(log) else []
            ctx["at"] = next((i for i in near if same(i)), None)
            ctx["on"] = ctx["at"] is not None
            return ctx["on"]

        def work(it):
            if it["plain"]:
                return it["msg"], None, "as is"
            short = slang_lexicon.whole_line(it["msg"], learned)
            if short is not None:
                return short, None, "dictionary"
            t = time.perf_counter()
            eng, mconf = self.translate(it["user"], it["msg"], it["lang"])
            if time.perf_counter() - t > 5:
                review_log.record("slow_translation", seconds=round(time.perf_counter() - t, 1),
                                  model=self.mt_model)
            return eng, mconf, "translator"

        def done(it, fut):
            try:
                res = fut.result()
                with self._show_lock:
                    e = self._show(it, *res)
                    m = it["ref"]
                    if e is not None:
                        e["at_edge"] = bool(m.get("at_edge"))
                        m["entry"] = e
                        out.append(e)
                        final = m.get("final_hex")   # colour settled after it was queued
                        if final and e.get("color") != final:
                            e["color"] = final
                            self.overlay.set_row_color(e["id"], final)
            except Exception as e:
                review_log.record("agentic_error", error=f"show: {e}")
                self.overlay.set_status(f"translation failed: {e}", ok=False)
            finally:
                self._pending.discard(it["pending_key"])

        below = []

        def flush_below():
            for item in list(below):
                on_message(*item, sure_chat=True)
            below.clear()

        def on_message(mi, m, sure_chat=False):
            # First read of a box: nameless lines under the last message are the
            # site's own ("Followers-Only Chat", "Send a message"), not chat.
            # They wait here until a message with a name shows up below them.
            if not log and not sure_chat:
                if not m["name"] and got:
                    below.append((mi, m))
                    return
                flush_below()
            got.append(m)
            msg, name = m["text"].strip(), m["name"]
            # Korean one-letter slang the reader sees as other signs. Only when it
            # is the whole message AND this person (or the last few) write Korean.
            slip = _JAMO_SLIPS.get(msg.replace(" ", ""))
            if slip and (self.viewers.main_language(name) == "Korean" or sum(
                    e.get("lang") == "Korean" for e in self.session.lines[-6:]) >= 2):
                msg = m["text"] = slip
            first, _sp, rest = msg.partition(" ")
            if n_lines and not name and rest.strip() and first in self.viewers.people:
                name = m["name"] = first            # "Ana hello" from someone who chats here
                msg = m["text"] = rest.strip()
            if m["kind"] == "cut":
                if mi == 0 and (log or not n_lines):
                    return          # the top row: its start is above what was read (old chat)
                # Further down, "no name" means the model couldn't read the
                # name of a NEW message. Dropping it lost the message for good
                # (its lines count as read): show it without a name instead.
                m["kind"] = "msg"
            if self._is_name_only(name, msg):
                return
            user = self.viewers.resolve(name) if name else None
            earlier = self._completes(user, msg) if ctx["on"] or not followed else None
            if earlier is not None:
                ctx["at"] = len(log) - 1
                if self._log:
                    self._log[-1] = [user or "", _norm(msg)]
                self.pool.submit(self._complete_line, earlier, msg)
                return
            if followed and is_context(user, msg):
                return              # read before, at this very place in the chat
            # Checked after completion: a fuller re-read of a message is a
            # completion, not a fragment.
            # Only for a name never seen before: people who chat may well
            # repeat part of what was said.
            recent = got[:-1] + [{"text": e["source"]} for e in self.session.lines[-6:]]
            if user not in self.viewers.people and self._is_fragment(msg, recent):
                return
            self._log.append([user or "", _norm(msg)])
            lang, sure = langid.detect(msg, self.viewers.main_language(user))
            self.viewers.note(user, lang, msg)
            # Only a guess, but the slang list knows it ("jajaja"): not English.
            slang = None if sure else slang_lexicon.whole_line(msg, learned)
            known = bool(slang) and _norm(slang) != _norm(msg)
            # No translation needed: shown as it is, so the overlay is the whole
            # chat. (Site notices too, unless clearly foreign.)
            plain = lang == "English" and bool(self.s.SKIP_ENGLISH) and not known
            if plain:
                english[0] += 1
            plain = plain or (m["kind"] == "system" and not sure)
            # A user seen before gets their colour now; a new user's colour is
            # filled in when the read is finished (the whole read aligns better
            # than a half-streamed one).
            votes = self._name_colours.get(user)
            it = dict(user=user, msg=msg, lang=lang, sure=sure, conf=1.0, crop=crop,
                      order=(frame, mi, 0), at_edge=False, plain=plain,
                      color=max(votes, key=votes.get) if votes else None)
            it["ref"] = m
            it["pending_key"] = it["order"]
            self._pending.add(it["pending_key"])
            fut = self.pool.submit(work, it)
            fut.add_done_callback(lambda f, it=it: done(it, f))
            futs.append(fut)

        apart = {"apart": True} if n_lines else {}
        if followed or not log:
            found, _sec = self.reader.read_region(crop, n_lines or len(rel), on_message, **apart)
            # Over a picture, or where other names were missed too, "no name"
            # says nothing about being the site's own text: show those lines.
            if below and (n_lines or any(not m["name"] and m["kind"] != "system" for m in got)):
                flush_below()
        else:
            # Lost the place: which messages are new is only known once all
            # of them are read.
            held = []
            found, _sec = self.reader.read_region(crop, n_lines or len(rel), lambda mi, m: held.append((mi, m)), **apart)
            rows = [(self.viewers.resolve(m["name"]) if m["name"] else "", _norm(m["text"])) for _i, m in held]
            old, newest = lines.already_read(log, rows, alike)
            self._at_newest = newest or old < len(held)
            shown = set()
            if n_lines:
                shown = lines.still_shown([(_norm(u or ""), t) for u, t in rows], self._whole_rows, alike)
                if old:                     # the order is clear: it decides, except for glued lines
                    shown = {j for j in shown if len(rows[j][1]) > max(
                        (len(t) for r in self._whole_rows for _u, t in r if t and t in rows[j][1]), default=10**6)}
            for mi, m in [h for j, h in enumerate(held) if j >= old and j not in shown]:
                on_message(mi, m)
        if n_lines and found:
            self._whole_rows = (self._whole_rows + [[
                (_norm(self.viewers.resolve(m["name"]) or "") if m["name"] else "", _norm(m["text"]))
                for m in found]])[-3:]
        for k in keys:
            self.seen.add(k)
        # Nothing below waits for the translations: the next frame is read
        # right away. Both steps also run as each message reaches the overlay.
        # Only the bottom message can still be scrolling in: mark it so it can
        # be completed when the rest of it shows up.
        last_msg = next((m for m in reversed(found) if m["kind"] == "msg"), None)
        named = [dict(m, name=self.viewers.resolve(m["name"])) if m.get("name") else dict(m)
                 for m in found]
        if n_lines is None:
            lines.assign_colours(crop, rel, named, self._name_colours, vote=True)
        with self._show_lock:
            if last_msg is not None:
                last_msg["at_edge"] = True
                if last_msg.get("entry") is not None:      # already on screen
                    last_msg["entry"]["at_edge"] = True
            for m, nm in zip(found, named):
                m["final_hex"] = nm.get("hex")
                e = m.get("entry")
                if e is not None and nm.get("hex") and e.get("color") != nm["hex"]:
                    e["color"] = nm["hex"]
                    self.overlay.set_row_color(e["id"], nm["hex"])
        self._progress_after_read(len(futs), english[0], len(found))
        if _sec > 5 or ollama.LAST_LOAD_S > 1:
            # On record for "why was it slow?": a reload means the model had
            # been pushed out of video memory by something else.
            review_log.record("slow_read", seconds=round(_sec, 1), lines=len(rel),
                              model_load_s=round(ollama.LAST_LOAD_S, 1))
        self.overlay.set_status(f"{len(found)} message(s) read in {time.perf_counter() - t0:.2f}s"
                                + (f" · {english[0]} already English" if english[0] else "")
                                + (f" · slow: model reloaded ({ollama.LAST_LOAD_S:.0f}s), "
                                   "video memory is full" if ollama.LAST_LOAD_S > 3 else ""),
                                ok=True)
        return out

    def _complete_line(self, e, msg):
        """Re-translate the full message and replace the cut-short line."""
        lang = e.get("lang")
        if not lang or e.get("how") == "as is":
            lang = langid.detect(msg, self.viewers.main_language(e.get("user")))[0]
        plain = lang == "English" and bool(self.s.SKIP_ENGLISH)
        eng = msg if plain else self.translate(e.get("user"), msg, lang)[0]
        if not eng:
            return
        e["source"], e["english"], e["lang"] = msg, eng, lang
        e["how"] = "as is" if plain else "translator"
        self.overlay.update_row(e["id"], eng, "", original="" if plain else msg)

    def _show(self, it, eng, mconf, how):
        if not eng or (how == "translator" and foreign.is_same_text(it["msg"], eng)
                       and it["lang"] in ("unknown",)):
            eng, how = it["msg"], "as is"       # nothing to translate: never drop a message
        e = self.session.add(user=it["user"], source=it["msg"], lang=it["lang"],
                             lang_sure=it["sure"], english=eng, reader_conf=it["conf"],
                             mt_conf=mconf, how=how, order=it["order"],
                             at_edge=it.get("at_edge", False))
        if self._banner_state == "reading":      # messages are coming in: done loading
            self._banner_state = "ok"
            self._say("")
        self.crops[e["id"]] = it["crop"]
        while len(self.crops) > 200:
            self.crops.popitem(last=False)
        e["color"] = it.get("color")
        self.overlay.enqueue({"id": e["id"], "original": "" if how == "as is" else it["msg"], "user": it["user"],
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

    def _watchdog(self):
        """If the capture loop stops looping (a hang, not an error), write every
        thread's stack to agentic_hang.log next to the app, once per hang, and
        say so on the overlay. That log says exactly where it is stuck."""
        import faulthandler
        import os
        dumped = False
        while not self.app.stop_evt.is_set():
            time.sleep(5)
            stuck = time.time() - self._beat
            if stuck > 45 and not dumped:
                path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "agentic_hang.log")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}: capture loop stuck "
                            f"for {stuck:.0f} s ===\n")
                    f.flush()
                    faulthandler.dump_traceback(file=f, all_threads=True)
                self.overlay.set_status("stuck — details saved to agentic_hang.log", ok=False)
                dumped = True
            elif stuck < 45:
                dumped = False

    def _capture_worker(self):
        self._beat = time.time()
        last_region = None
        threading.Thread(target=self._watchdog, daemon=True).start()
        while not self.app.stop_evt.is_set():
            self._beat = time.time()
            region = self.s.CAPTURE_REGION
            if not region:
                if self._banner_state != "region":
                    self._banner_state = "region"
                    self._say("info", "Ready. Now select the chat region",
                              "Click ⚙, then 'Select chat region…', and drag a box around the chat messages.")
                time.sleep(0.5)
                continue
            if tuple(region) != last_region:
                # A new box: read what is in it now, also lines seen before.
                last_region = tuple(region)
                self.seen = lines.SeenLines()
                self.floor = lines.ChatFloor()
                self._prev_keys = []
                self.overlay.set_status("reading the chat box…")
                self._banner_state = "reading"
                if self._gpu_note:
                    self._banner_state = "slow"
                    self._say("bad", "This will be slow", self._gpu_note)
                else:
                    self._say("busy", "Step 3 of 3: reading the chat", "The first read takes a few seconds.")
            try:
                img = ocr.capture(tuple(region))
                self.process_frame(img)
            except Exception as e:
                import traceback
                review_log.record("agentic_error", error=str(e), traceback=traceback.format_exc()[-2000:])
                self.overlay.set_status(f"error: {e}", ok=False)
                if self._banner_state != "error":
                    self._banner_state = "error"
                    self._say("bad", "The chat could not be read. Trying again…", str(e))
            time.sleep(float(self.s.POLL_SECONDS))
