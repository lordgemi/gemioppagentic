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
            try:
                ollama.unload(old, self.url)
            except Exception:
                pass
            try:
                self.translator_pair("Korean", "English").translate_batch(["안녕"])
                try:
                    import gpu_profile
                    g = gpu_profile.current()["gpu"]
                    self.overlay.set_status(f'ready · {g["name"]} {g["vram_gb"]:g} GB · {mode}', ok=True)
                except Exception:
                    self.overlay.set_status(f"ready · {mode}", ok=True)
            except Exception as e:
                self.overlay.set_status(f"{mode}: model load failed: {e}", ok=False)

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
        if ((user or ""), m) in self._pending or ("", m) in self._pending:
            return True                     # read again before its translation finished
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
            if len(src) < 12:
                continue
            k = difflib.SequenceMatcher(None, m, src, autojunk=False).find_longest_match(
                0, len(m), 0, len(src)).size
            if k >= min(20, int(0.6 * len(m))):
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
            return []
        if bands[-1][1] >= img.height - 1:
            bands = bands[:-1]              # still scrolling in: read it next frame
        keys = [lines.line_key(lines.crop_line(img, band)) for band in bands]
        # Bottom-up. Anything already read at the very bottom is passed over
        # first: a capture box can include something that never changes (a
        # "Followers-Only Chat" bar, the edge of the input box). Stopping at
        # it made every later frame look like "nothing new". Then the new
        # lines are the unread ones above it, up to the first line already
        # read: chat only grows at the bottom, so everything above was read.
        end = self.floor.cut(bands, keys)     # the site's own input field isn't chat
        while end > 0 and keys[end - 1] in self.seen:
            end -= 1
        if end == 0:
            return []
        first_new = end
        while first_new > 0 and keys[first_new - 1] not in self.seen:
            first_new -= 1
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
            c, _w, followed = lines.name_color(img, bands[j], with_start=True)
            if c and followed:
                start = min(start, j)
                break
            j -= 1
        if bool(self.s.AGENT_YIELDS):
            ollama.FAST_PATH_IDLE.clear()      # new lines first: the agent waits
        try:
            return self._process_new(img, bands[start:end], keys[first_new:end], start == 0)
        finally:
            ollama.FAST_PATH_IDLE.set()

    def _process_new(self, img, bands, keys, from_top):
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

        def work(it):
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

        def on_message(mi, m):
            got.append(m)
            msg, name = m["text"].strip(), m["name"]
            if m["kind"] == "cut":
                if mi == 0:
                    return          # the top row: its start is above what was read (old chat)
                # Further down, "no name" means the model couldn't read the
                # name of a NEW message. Dropping it lost the message for good
                # (its lines count as read): show it without a name instead.
                m["kind"] = "msg"
            if self._is_name_only(name, msg):
                return
            user = self.viewers.resolve(name) if name else None
            earlier = self._completes(user, msg)
            if earlier is not None:
                self.pool.submit(self._complete_line, earlier, msg)
                return
            if self._is_repeat(user, msg):
                return              # a context line, or a message already shown
            # Checked after completion: a fuller re-read of a message is a
            # completion, not a fragment.
            recent = got[:-1] + [{"text": e["source"]} for e in self.session.lines[-6:]]
            if self._is_fragment(msg, recent):
                return
            lang, sure = langid.detect(msg, self.viewers.main_language(user))
            self.viewers.note(user, lang, msg)
            if lang == "English" and bool(self.s.SKIP_ENGLISH):
                english[0] += 1
                return
            if m["kind"] == "system" and not sure:
                return              # site notices ("Welcome to x's chat room!") unless clearly foreign
            # A user seen before gets their colour now; a new user's colour is
            # filled in when the read is finished (the whole read aligns better
            # than a half-streamed one).
            votes = self._name_colours.get(user)
            it = dict(user=user, msg=msg, lang=lang, sure=sure, conf=1.0, crop=crop,
                      order=(frame, mi, 0), at_edge=False,
                      color=max(votes, key=votes.get) if votes else None)
            it["ref"] = m
            # Still being translated: counts as shown for the repeat check, so
            # the next frame (which starts right away) doesn't show it twice.
            it["pending_key"] = ((user or ""), _norm(msg))
            self._pending.add(it["pending_key"])
            fut = self.pool.submit(work, it)
            fut.add_done_callback(lambda f, it=it: done(it, f))
            futs.append(fut)

        found, _sec = self.reader.read_region(crop, len(rel), on_message)
        for k in keys:
            self.seen.add(k)
        # Nothing below waits for the translations: the next frame is read
        # right away. Both steps also run as each message reaches the overlay.
        # Only the bottom message can still be scrolling in: mark it so it can
        # be completed when the rest of it shows up.
        last_msg = next((m for m in reversed(found) if m["kind"] == "msg"), None)
        named = [dict(m, name=self.viewers.resolve(m["name"])) if m.get("name") else dict(m)
                 for m in found]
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
        e["color"] = it.get("color")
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
                time.sleep(0.5)
                continue
            if tuple(region) != last_region:
                # A new box: read what is in it now, also lines seen before.
                last_region = tuple(region)
                self.seen = lines.SeenLines()
                self.floor = lines.ChatFloor()
                self.overlay.set_status("reading the chat box…")
            try:
                img = ocr.capture(tuple(region))
                self.process_frame(img)
            except Exception as e:
                import traceback
                review_log.record("agentic_error", error=str(e), traceback=traceback.format_exc()[-2000:])
                self.overlay.set_status(f"error: {e}", ok=False)
            time.sleep(float(self.s.POLL_SECONDS))
