"""GunZ: The Duel Korean chat overlay — entry point.

Pipeline:
    capture_worker (thread): screenshot region -> upscale -> OCR -> dedup
        -> translate (Ollama) -> overlay

All user settings live in settings.json and are edited from the in-app
Settings panel (the gear button in the overlay header). config.py only holds
the defaults — you never need to open it.

Run:
    python main.py
"""

import re
import sys
import time
import difflib
import threading
import collections
import unicodedata

from settings import Settings, TRANSLATOR_KEYS
from translator import Translator, TranslatorError
from gui import Overlay
import ocr
import foreign
import languages
import spacing
import review_log

# GunZ chat is always "Username : message" (system lines like clan-login
# notices have no colon and are left as a single group with no username).
_CHAT_LINE_RE = re.compile(r"^([^:：]{1,20}?)\s*[:：]\s*(.*)$")
# Which characters count as "the source language" is per-language and lives in
# languages.py. It used to be a hardcoded Hangul regex here, which meant every
# non-Korean source language dropped 100% of its lines as "nothing to
# translate" — the one bug that made a language dropdown impossible.


def translator_glossary_words():
    """Korean vocabulary Kiwi should not split — the same table the prompt
    hints come from, so the two can never drift apart."""
    import translator as _t
    return list(_t._KO_JARGON) + list(_t._KO_ABBREV) + ["만듬", "잡혀", "핑"]


class App:
    # How often to touch an idle model. Comfortably under the default 30m
    # keep-alive so the model never lapses mid-session.
    KEEP_WARM_SECONDS = 300

    def __init__(self, settings):
        self.settings = settings
        self.stop_evt = threading.Event()
        self._last_translate = time.monotonic()
        # Nicknames seen speaking, so they can be protected when they appear
        # INSIDE someone else's message. Capped: OCR noise invents variants
        # ("Syudo"/"Syud0") and this must not grow without bound.
        self.known_names = collections.OrderedDict()
        # Last Korean line shown, so the first line of the NEXT capture still
        # has the preceding line of chat as background (see translate_batch).
        self._last_line = None
        # Dedup state: {normalized_line: last time it was SEEN on screen}.
        # Keyed on last-seen (not first-seen) so a line that simply sits in
        # the chat box stays suppressed for as long as it's visible — see
        # _take_new_lines.
        self.seen = {}

        self.translator = self._build_translator()
        self.reverse_translator = self._build_translator(reverse=True)
        self.overlay = Overlay(settings, on_save=self.on_settings_saved)
        self.overlay.on_close(self.shutdown)
        self.overlay.set_reverse_handler(self.translate_outgoing)

    def lang(self):
        """The source language as a languages.Language — the single place OCR,
        the prompt and the script filter all read it from."""
        return languages.resolve(self.settings.SOURCE_LANG)

    def _local_model(self):
        """The translator model: Hy-MT3 in the agentic pipeline (1.8B in gaming
        mode), the classic GemiOppa model otherwise. Always local."""
        s = self.settings
        if str(getattr(s, "PIPELINE", "classic")).lower() == "agentic":
            return s.GAMING_TRANSLATOR if bool(s.GAMING_MODE) else s.AGENT_TRANSLATOR
        return s.OLLAMA_MODEL

    def _build_translator(self, reverse=False, src=None, dst=None):
        """A local Ollama translator. reverse=True: the 'say something' box,
        translating SAY_FROM -> SAY_TO (both picked next to the box)."""
        s = self.settings
        if reverse and not (src and dst):
            src, dst = self._say_route("")
        src = src or self.lang().name
        dst = dst or s.TARGET_LANG
        model = self._local_model()
        mt = reverse or "-mt" in str(model).lower() or "hy-mt" in str(model).lower()
        return Translator(model, s.OLLAMA_URL, src, dst, s.TRANSLATE_TIMEOUT,
                          keep_alive=s.OLLAMA_KEEP_ALIVE, retries=s.TRANSLATE_RETRIES,
                          mt_mode=mt, casual=bool(s.CASUAL_TONE))

    def chat_language(self):
        """The language most of the recent chat is in (not English or the
        language the overlay shows), or None before any chat was read."""
        import collections
        p = getattr(self, "pipeline", None)
        if p is None:
            return None
        mine = {"English", "unknown", str(self.settings.TARGET_LANG)}
        langs = collections.Counter(e.get("lang") for e in p.session.lines[-40:]
                                    if e.get("lang") not in mine)
        return langs.most_common(1)[0][0] if langs else None

    def _say_route(self, text):
        """(from, to) for the typing box, with the automatic choices resolved:
        Auto-detect looks at what was typed; Chat's language follows the chat.
        Typing in the chat's language itself translates back to English."""
        s = self.settings
        src, dst = str(s.SAY_FROM), str(s.SAY_TO)
        if src == "Auto-detect":
            from agentic import langid
            src = langid.detect(text)[0] if text.strip() else "English"
            if src == "unknown":
                src = "English"
        if dst == "Chat's language":
            dst = self.chat_language()
            if dst and dst == src:
                dst = str(s.TARGET_LANG) or "English"
        return src, dst

    def translate_outgoing(self, text):
        """Something the user wants to SAY: SAY_FROM -> SAY_TO with the local
        translator. Called on the GUI thread, so the model call goes to a worker;
        the result comes back through show_reverse(), which copies it."""
        s = self.settings
        src, dst = self._say_route(text)
        if not dst:
            self.overlay.set_status("chat's language isn't known yet — pick one next to the box",
                                    ok=False)
            return
        if src == dst:
            self.overlay.set_status("From and To are the same language", ok=False)
            return
        key = (self._local_model(), src, dst)
        if getattr(self, "_say_key", None) != key:
            self.reverse_translator = self._build_translator(reverse=True, src=src, dst=dst)
            self._say_key = key
        tr = self.reverse_translator

        def _run():
            try:
                translated = tr.translate_batch([text])[0]
            except TranslatorError as e:
                self.overlay.set_status(f"translate failed: {e}", ok=False)
                self._recover_ollama(e)
                return
            # translate_batch hands the input back when the model gave nothing
            # usable. Say so instead of presenting it as a translation.
            target = languages.resolve(dst) if dst in languages.DISPLAY_NAMES or \
                languages.resolve(dst).name == dst else None
            no_script = (target is not None and target.script_differs_from_english
                         and not target.has_text(translated))
            if not translated.strip() or translated.strip() == text.strip() or no_script:
                review_log.record("untranslated", direction=f"{src}->{dst}",
                                  source=text, output=translated)
                self.overlay.set_status("couldn't translate that — try rephrasing", ok=False)
                return
            route = f"{src} → {dst}"
            self.overlay.call_soon(lambda: self.overlay.show_reverse(text, translated, route))
        threading.Thread(target=_run, daemon=True).start()

    def _recover_ollama(self, err):
        """Ollama's server sometimes stops (reboot, sleep, or the tray app
        being closed), and every line then fails with "unreachable" until the
        user notices. Starting it back up is the same thing setup would do,
        so do it here — throttled, since a genuinely dead machine shouldn't
        be poked every frame."""
        if "unreachable" not in str(err).lower():
            return
        now = time.monotonic()
        if now - getattr(self, "_last_ollama_restart", 0) < 60:
            return
        self._last_ollama_restart = now
        import bootstrap
        if bootstrap.quick_start(wait=10):
            self.overlay.set_status("Ollama restarted", ok=True)

    def _report_health_async(self):
        # The agentic pipeline loads both models itself and says so. This older
        # check overwrote that with "Waiting" while a model was still loading.
        if getattr(self, "pipeline", None) is not None:
            return

        def _run():
            ok, msg = self.translator.health_check()
            if not ok:
                self.overlay.set_status(msg, ok=False)
                return
            # Healthy, but "installed" is not "loaded" — pull the model into
            # VRAM now so the first line of chat doesn't pay for it. Say so,
            # because on a cold start this genuinely takes a few seconds.
            self.overlay.set_status("loading translator…", ok=True)
            self.translator.warm_up()
            self._last_translate = time.monotonic()
            # A model that spilled out of VRAM is the difference between 0.2s
            # and several seconds per line, and nothing else would reveal it.
            frac, detail = self.translator.placement()
            if frac is not None and frac < 0.99:
                review_log.record("model_on_cpu", fraction_on_gpu=round(frac, 3),
                                  detail=detail, model=str(self.settings.OLLAMA_MODEL))
                self.overlay.set_status(
                    f"slow: only {frac*100:.0f}% of the translator fits on the "
                    f"GPU — close other GPU apps, or pick a smaller model",
                    ok=False)
                return
            self.overlay.set_status("Waiting", ok=True)
        threading.Thread(target=_run, daemon=True).start()

    def _keep_warm_worker(self):
        """Keep the model resident through quiet stretches.

        Ollama unloads a model OLLAMA_KEEP_ALIVE after its last request. Chat
        goes quiet for longer than that all the time — a long match, a break —
        and the next message would then pay the multi-second reload again. A
        touch every few minutes costs nothing while the model is already
        resident and resets that timer.
        """
        while not self.stop_evt.wait(self.KEEP_WARM_SECONDS):
            idle = time.monotonic() - self._last_translate
            if idle < self.KEEP_WARM_SECONDS:
                continue          # real traffic already reset the timer
            self.translator.warm_up(timeout=30)
            self._last_translate = time.monotonic()

    @staticmethod
    def _same_message(user_a, msg_a, user_b, msg_b):
        """Is this the same chat message seen again (vs. a new one)?

        Compares the MESSAGE, then the speaker — never the raw line. Comparing
        whole lines silently broke dedup for users with long names:
        'gogoyubari:회사에서' vs 'gogoyubari:게미?' scores 0.76 similarity on
        the full line (the shared 11-char username dominates) and so a genuinely
        new message got swallowed as a duplicate. On the message alone those
        score 0.00.

        The speaker is matched fuzzily too, because a username OCRs
        inconsistently frame to frame ('Syudo' / 'Syud0' → 0.80). Requiring a
        speaker match is what lets two different people both say 'ㅋㅋㅋ' and
        have both show up.
        """
        if msg_a != msg_b and difflib.SequenceMatcher(None, msg_a, msg_b).ratio() <= 0.5:
            return False
        if user_a == user_b:
            return True
        if not user_a or not user_b:
            return False
        return difflib.SequenceMatcher(None, user_a, user_b).ratio() > 0.6

    def _take_new(self, parsed):
        """Given everything OCR'd this frame as (raw, user, message), return
        only the genuinely-new ones, and refresh the last-seen clock for the
        rest.

        The tricky part is that a GunZ chat line just SITS in the chat box —
        often for minutes — so every poll re-reads it. Expiring dedup entries
        a fixed time after FIRST sighting (the previous approach) meant a
        still-visible line came back as "new" the moment the window lapsed,
        and got re-translated over and over.

        So entries expire on ABSENCE instead: every time a line is observed
        its timestamp is refreshed, and it's only forgotten once it hasn't
        been seen for DEDUP_ABSENCE_SECONDS. A line stays suppressed for as
        long as it's on screen, however long that is, while a message someone
        genuinely repeats later (after the old one scrolled away) still comes
        through as new.

        Matching is fuzzy (see _same_message) because a static line OCRs
        slightly differently frame to frame. Threshold 0.5 came from real
        observed noise: noisy re-reads of one line scored 0.57-0.67 against
        each other, while genuinely distinct short replies ('네' vs '넵')
        scored 0.0 — Korean syllable blocks are atomic codepoints, so
        unrelated short messages essentially never partially match.
        """
        now = time.monotonic()
        new = []
        for raw, user, message in parsed:
            msg_key = ocr.normalize_for_dedup(message)
            user_key = ocr.normalize_for_dedup(user or "")
            if not msg_key:
                continue
            match = None
            for old_user, old_msg in self.seen:
                if self._same_message(user_key, msg_key, old_user, old_msg):
                    match = (old_user, old_msg)
                    break
            if match is not None:
                self.seen[match] = now       # still on screen -> stay suppressed
            else:
                self.seen[(user_key, msg_key)] = now
                new.append((raw, user, message))

        cutoff = float(self.settings.DEDUP_ABSENCE_SECONDS)
        for key in [k for k, seen_at in self.seen.items() if now - seen_at > cutoff]:
            del self.seen[key]
        return new

    # System notices carry no "speaker :" prefix either, so "has no colon"
    # cannot by itself mean "is a continuation". These are the forms seen in
    # real capture; the width test below is the general guard.
    _NOTICE_RE = re.compile(
        r"(?:has logged (?:in|out)|logged in|logged out|clan member|"
        r"has joined|has left|entered the|님이\s|입장|퇴장)", re.I)

    MAX_KNOWN_NAMES = 60

    def _remember_speaker(self, user):
        """Track who has spoken, most-recent-last.

        The speaker prefix is stripped before translation, so a nickname only
        causes trouble when it appears in the BODY of someone else's line —
        "gemi반갑고", "gemi다만듬?". Knowing the roster is what lets those be
        protected instead of translated as English nouns.
        """
        if not user:
            return
        user = user.strip()
        if not (2 <= len(user) <= 20) or not re.search(r"[A-Za-z0-9]", user):
            return
        self.known_names.pop(user, None)
        self.known_names[user] = True
        while len(self.known_names) > self.MAX_KNOWN_NAMES:
            self.known_names.popitem(last=False)

    @staticmethod
    def _display_width(text):
        """Width in screen columns, not characters.

        Hangul and CJK glyphs occupy two columns, so len() understates them by
        ~2x relative to Latin. That matters because the wrap test below
        compares a line against the widest line in the frame, and real GunZ
        chat mixes scripts — a captured frame had a Tagalog line at 46
        characters / 46 columns beside the Korean line that actually wrapped at
        49 characters / 74 columns. By len() those two look about the same
        size, so a slightly longer Latin line would have become "the widest"
        and the genuinely-wrapped Korean line would have failed the test
        (49 < 0.8 * 62) and been left in fragments. By column count the Korean
        line is correctly the widest by a distance.
        """
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
                   for c in text)

    @classmethod
    def _merge_continuations(cls, lines):
        """Join a wrapped chat message back together.

        GunZ wraps a long message onto the next line, and the wrapped part has
        no "speaker :" prefix. Left alone it is translated as its own sentence,
        which produces a meaningless fragment AND leaves the first half cut
        off mid-thought — e.g. "…10년 전만해도 컵라면이나" / "과자 정도만
        팔았는데" instead of one sentence about what shops used to sell.

        A colon-less line is appended to the line above it, guarded twice,
        because "no colon" also describes system notices:

          * the line above must itself be a real "speaker : message" line —
            a notice never continues another notice; and
          * that line must be long enough to have actually REACHED the wrap
            width. A short message cannot have wrapped, so a notice following
            one is left alone. Width is judged relative to the longest line in
            the same frame, because the wrap column depends on the capture
            region the user dragged, which we don't otherwise know.
        """
        if not lines:
            return []
        widest = max(cls._display_width(l) for l in lines)
        out = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            is_continuation = (
                out                                        # something to join to
                and not _CHAT_LINE_RE.match(stripped)      # no speaker of its own
                and _CHAT_LINE_RE.match(out[-1])           # previous IS a message
                and cls._display_width(out[-1]) >= 0.8 * widest   # reached the wrap
                and not cls._NOTICE_RE.search(stripped))   # not a system notice
            if is_continuation:
                out[-1] = out[-1].rstrip() + " " + stripped
            else:
                out.append(stripped)
        return out

    @staticmethod
    def _split_user_message(line):
        """'Syudo : 있는데' -> ('Syudo', '있는데'). No colon (system lines
        like clan-login notices) -> (None, line)."""
        m = _CHAT_LINE_RE.match(line)
        if not m:
            return None, line
        return m.group(1).strip(), m.group(2).strip()

    # ----- capture + OCR + translate loop ------------------------------------
    def capture_worker(self):
        loaded_ocr = False
        while not self.stop_evt.is_set():
            region = self.settings.CAPTURE_REGION
            if not region:
                time.sleep(0.5)
                continue
            if not loaded_ocr:
                self.overlay.set_status("loading OCR model (first run only)…")
                loaded_ocr = True
            try:
                lang = self.lang()
                lines = ocr.read_lines(
                    tuple(region), lang,
                    upscale=int(self.settings.UPSCALE),
                    min_confidence=float(self.settings.OCR_MIN_CONFIDENCE),
                    contrast_boost=bool(self.settings.OCR_CONTRAST_BOOST),
                    text_cutoff=int(self.settings.OCR_TEXT_CUTOFF))
            except ocr.OcrModelMissing as e:
                # Actionable on its own — don't bury it in a traceback dump.
                self.overlay.set_status(str(e), ok=False)
                time.sleep(max(5.0, float(self.settings.POLL_SECONDS)))
                continue
            except Exception as e:
                # paddleocr wraps the real cause and shows only a vague summary
                # ("A dependency error occurred during pipeline creation"), so
                # keep the full chain — in a windowed .exe there is no console
                # and this log is the only way to ever diagnose it.
                import traceback
                review_log.record("ocr_error", error=str(e),
                                  traceback=traceback.format_exc()[-2000:])
                self.overlay.set_status(f"OCR error: {e}", ok=False)
                time.sleep(float(self.settings.POLL_SECONDS))
                continue

            # Dedup on the RAW OCR'd line (that's "is this the same line still
            # on screen"), THEN split user/message and drop anything with no
            # Korean in it — an English-only line needs no translation.
            # Split "user : message" BEFORE deduping — dedup compares the
            # message and speaker separately (see _same_message).
            # Rejoin wrapped messages BEFORE parsing, so a continuation is
            # never seen as its own speakerless message.
            lines = self._merge_continuations(lines)
            parsed = [(raw, *self._split_user_message(raw))
                      for raw in lines if raw.strip()]
            for _raw, _user, _msg in parsed:
                self._remember_speaker(_user)
            names = set(self.known_names)
            self.translator.known_names = names
            if getattr(self.translator, "reviewer", None) is not None:
                self.translator.reviewer.known_names = names
            # Player nicknames are Latin and would drag the ratio down —
            # "kimtaewon 굿" is a Korean message, not an English one — so
            # discount them before judging how much of the line is Korean.
            def _worth(msg):
                probe = msg
                for name in self.known_names:
                    probe = probe.replace(name, " ")
                return lang.worth_translating(probe)

            # Three outcomes per line: the source language (Korean -> the
            # path below, with spacing/glossary/context), another language
            # (-> translate_foreign, generic), or English/unrecognised, which
            # is left alone. Routing keeps frame order for display.
            def _route(message):
                if _worth(message):
                    return "source"
                if (bool(self.settings.TRANSLATE_FOREIGN)
                        and foreign.translatable_text(message)):
                    return "foreign"
                return None

            routed = [(raw, user, message, route)
                      for raw, user, message in self._take_new(parsed)
                      for route in [_route(message)] if route]
            candidates = [r[:3] for r in routed if r[3] == "source"]
            foreigners = [r[:3] for r in routed if r[3] == "foreign"]

            done = {}
            if candidates:
                messages = [c[2] for c in candidates]
                # Players type Korean without spaces, and the translator's
                # tokenizer then picks the wrong word boundaries — "gemi다만듬?"
                # parsed as 다만 ("however") instead of 다 ("all") + 만듬,
                # giving "Can you tidy up gemi?" for "did you make them all?".
                # Kiwi is fed the glossary and the nickname roster so it knows
                # the vocabulary this chat actually uses. The RAW line is still
                # what gets shown as the original — this only changes what the
                # model is asked to translate.
                if lang.ocr_lang == "korean":
                    spacing.add_words(translator_glossary_words())
                    messages = [spacing.space(m) for m in messages]
                # Each line gets the one before it as background; the first
                # gets the last line of the previous frame. Korean drops
                # subjects and the previous line is often the only thing that
                # says whether "별로 안 강함" is about a player or a gun.
                contexts = [self._last_line] + messages[:-1]
                try:
                    translations = self.translator.translate_batch(
                        messages, contexts=contexts)
                    self._last_translate = time.monotonic()
                    self.overlay.set_status("Waiting", ok=True)
                except TranslatorError as e:
                    translations = messages
                    self.overlay.set_status(f"translator error: {e}", ok=False)
                    self._recover_ollama(e)
                for (raw, user, message), trans in zip(candidates, translations):
                    # Korean surviving into the English output means the model
                    # echoed rather than translated. Note it for later review
                    # (see review_log) — this is how the glossary gets targeted
                    # at real failures instead of invented test cases.
                    if lang.script_differs_from_english and lang.has_text(trans):
                        review_log.record("untranslated",
                                          direction=f"{lang.ocr_lang}->en",
                                          source=message, output=trans)
                    done[id(raw)] = trans
                self._last_line = messages[-1]

            # Other languages: one call each (a frame rarely has more than a
            # line or two of them), and nothing is shown when the model hands
            # the line back unchanged — that means it wasn't really foreign.
            for raw, user, message in foreigners:
                try:
                    trans = self.translator.translate_foreign(message)
                    self._last_translate = time.monotonic()
                    self.overlay.set_status("Waiting", ok=True)
                except TranslatorError as e:
                    trans = ""
                    self.overlay.set_status(f"translator error: {e}", ok=False)
                    self._recover_ollama(e)
                if trans and not foreign.is_same_text(message, trans):
                    done[id(raw)] = trans

            # Show both routes in the order they appeared on screen.
            for raw, user, _message, _route in routed:
                if id(raw) in done:
                    self.overlay.enqueue({"original": raw, "user": user,
                                          "text": done[id(raw)]})
            if not routed and loaded_ocr:
                self.overlay.set_status("Waiting", ok=True)

            time.sleep(float(self.settings.POLL_SECONDS))

    # ----- settings changes -------------------------------------------------
    def on_settings_saved(self, changed_keys):
        changed = set(changed_keys)
        if changed & TRANSLATOR_KEYS:
            self.translator = self._build_translator()
            self.reverse_translator = self._build_translator(reverse=True)
            self._report_health_async()
        if changed & {"HOTKEY", "HOTKEY_TYPE"}:
            self.overlay.register_hotkeys(self.settings.HOTKEY, self.settings.HOTKEY_TYPE)
        if "GAMING_MODE" in changed and getattr(self, "pipeline", None) is not None \
                and hasattr(self.pipeline, "set_gaming_mode"):
            self.pipeline.set_gaming_mode(bool(self.settings.GAMING_MODE))

    def _prompt_region_if_needed(self):
        if not self.settings.CAPTURE_REGION:
            self.overlay.enqueue({
                "original": "",
                "text": "No chat region set yet. Click the gear icon, then "
                        "'Select chat region…', and drag a box around the chat messages."})
            self.overlay.set_locked(False)
            self.overlay.open_settings()

    # ----- lifecycle --------------------------------------------------------
    def start(self):
        if str(getattr(self.settings, "PIPELINE", "classic")).lower() == "agentic":
            # GemiOppagentic: vision reader + translator + editor agent.
            from agentic.pipeline import AgenticPipeline
            self.pipeline = AgenticPipeline(self)
            self.pipeline.start()
        else:
            threading.Thread(target=self.capture_worker, daemon=True).start()
        threading.Thread(target=self._keep_warm_worker, daemon=True).start()
        self.overlay.register_hotkeys(self.settings.HOTKEY, self.settings.HOTKEY_TYPE)
        self._report_health_async()
        self.overlay.after(400, self._prompt_region_if_needed)
        return self.overlay.run()

    def shutdown(self):
        self.stop_evt.set()


def main():
    # One copy only: two would share the hotkey and the GPU, and the hidden one
    # answers instead of the one on screen.
    from PySide6.QtWidgets import QApplication
    import single_instance
    qapp0 = QApplication.instance() or QApplication(sys.argv)      # noqa: F841 (keeps Qt alive)
    if single_instance.already_running(wait_for_exit="--restarted" in sys.argv):
        return 0
    settings = Settings()

    # First run on a fresh PC: install Ollama + the model before building the
    # overlay, otherwise the user just sees an app that silently doesn't work.
    # On a set-up machine is_ready() is a fast no-op and we skip straight past.
    import bootstrap
    if not bootstrap.quick_start():
        from PySide6.QtWidgets import QApplication
        from setup_window import SetupWindow
        qapp = QApplication.instance() or QApplication(sys.argv)
        import gui
        gui.install_app_icon(qapp)
        proceed = {"ok": False}

        def done():
            proceed["ok"] = True
            qapp.quit()

        win = SetupWindow(done)
        win.show()
        qapp.exec()
        if not proceed["ok"]:
            return 0          # user closed setup — nothing to run yet

    app = App(settings)
    guard = single_instance.listen(app.overlay.bring_back)      # noqa: F841
    try:
        return app.start()
    finally:
        app.shutdown()


if __name__ == "__main__":
    sys.exit(main())
