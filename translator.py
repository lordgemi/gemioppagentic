"""Batch/per-line translator. Local Ollama model (hy-mt2-fixed by default).

Exposes translate_batch(texts) -> list[str], health_check() -> (ok, msg),
and a .label string. Uses only the standard library (urllib) — lightweight.

Adapted from the douyin-translator project's translator.py: same shape, but
without the Chinese-specific slang glossary / emoji-tag stripping (GunZ chat
doesn't use Douyin's [中文] emoji shortcodes).
"""

import json
import threading
import re
import time
import collections
import concurrent.futures

import foreign
import urllib.request
import urllib.error

SYSTEM_PROMPT = (
    "You are a real-time translation engine for a video game's chat. "
    "Translate EACH numbered line into natural, casual, grammatically "
    "correct {lang}.\n"
    "RULES:\n"
    "- Output {lang} ONLY. Your output must contain no {src} characters at "
    "all. Translate everything; if a word is a name, romanize it.\n"
    "- Never echo the original. Always produce a real translation, even for "
    "short messages or slang.\n"
    "- Keep each translation short and conversational, like a real player.\n"
    "- Output ONLY the translations, one per line, each prefixed with its "
    "number and a period. No notes, no original text."
)

_LINE_RE = re.compile(r"^\s*(\d+)\s*[.):\]]\s*(.*\S)?\s*$")

# HY-MT models leak their own control tokens into the answer, and they come
# out MANGLED — the bracket character varies, so matching on it is a trap.
# Real observed samples:
#     'I think so too.<｠|hy_End_of_sentence｠>'   (U+FF60, not U+FF5C)
#     'Got it.<|hy_End_of_sentence||'             (ASCII, unterminated)
#     'To make it more aggressive.<|hy_BeginOfDaySentence||>'
# So key off the token NAME ("hy…" / "end of sentence") rather than the
# punctuation around it, and cut from that '<' to the end. Requiring the name
# nearby keeps a legitimate "<" in real text (e.g. "a < b") from being eaten.
_SPECIAL_TOKEN = re.compile(
    r"<(?=[^<>]{0,12}?(?:hy[_a-z]|end.{0,2}of.{0,2}sentence)).*", re.I | re.S)


# The model also emits stray HTML into translations (observed "<br>" mid-line
# and a trailing "</td>"). The overlay escapes text before rendering, so these
# show up literally as "<br>" rather than doing anything — just noise to cut.
# Requires a letter after "<" so "a < b" and "<3" survive.
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")


# ---------------------------------------------------------------------------
# Korean chat shortcuts and gaming jargon.
#
# Why this exists: the MT model is fine on sentences but mangles Korean
# internet shorthand, because these are culture tokens rather than language.
# Measured on hy-mt2:7b before this table: ㄱㅅ ("thanks") came out as "BS.
# Stop talking nonsense.", ㅈㅅ ("sorry") as "BS.", ㅇㅇ ("yeah") as 'Just
# "EE"? That's all?', 팅겼어 ("I got disconnected") as "I hit him", and
# 딜 좀 넣어 ("deal some damage") as "Add some deals." A bigger model does not
# reliably fix this; a lookup does, and skips inference entirely.
#
# TIER 1 (_KO_ABBREV) BYPASSES the model, so entries here are limited to ones
# confirmed by at least two independent sources (Busanpedia, TEUIDA, FluentU,
# GoodJobKorean). Deliberately EXCLUDED: ㅃㄹ — sources disagree (빠이빠이
# "bye" vs 빨리 "hurry"), and a confident wrong answer is worse than letting
# the model try.
_KO_ABBREV = {
    "ㅇㅇ": "yeah",              # 응응
    "ㄴㄴ": "nope",              # 노노
    "ㄱㅅ": "thanks",            # 감사
    "ㅈㅅ": "sorry",             # 죄송
    "ㅇㅋ": "ok",                # 오케이
    "ㅅㄱ": "nice work",         # 수고
    "ㅂㅂ": "bye",               # 바이바이
    "ㅎㅇ": "hi",                # 하이
    "ㄷㄷ": "whoa",              # 덜덜 (trembling — shock/awe)
    "ㄱㅊ": "it's fine",         # 괜찮
    "ㅁㄹ": "dunno",             # 몰라
    "ㅇㅈ": "true",              # 인정 (agreeing)
    "ㄹㅇ": "for real",          # 레알/리얼
    "ㅊㅋ": "congrats",          # 축하
    "ㅁㅊ": "insane",            # 미친
    "ㄱㄱ": "let's go",          # 고고 — NOT "GG"; that's ㅈㅈ
    "ㅈㅈ": "gg",                # 항복/good game
    # Added 2026-08-31, each confirmed by GoodJobKorean AND FluentU:
    "ㄱㄷ": "wait",              # 기달/기다리다
    "ㅇㄷ": "where are you?",    # 어디
    "ㄴㄱ": "who?",              # 누구
    "ㄹㄷ": "ready?",            # 레디
}

# English -> Korean, for the reverse direction. Mostly the inverse of the
# table above, so it inherits the same sourcing: typing "thanks" should send
# what a Korean player actually types (ㄱㅅ), not a stiff textbook 감사합니다.
_EN_TO_KO = {
    "thanks": "ㄱㅅ", "thank you": "ㄱㅅ", "thx": "ㄱㅅ", "ty": "ㄱㅅ",
    "sorry": "ㅈㅅ", "my bad": "ㅈㅅ",
    "ok": "ㅇㅋ", "okay": "ㅇㅋ", "k": "ㅇㅋ",
    "yes": "ㅇㅇ", "yeah": "ㅇㅇ", "yep": "ㅇㅇ", "yup": "ㅇㅇ",
    "no": "ㄴㄴ", "nope": "ㄴㄴ", "nah": "ㄴㄴ",
    "hi": "ㅎㅇ", "hey": "ㅎㅇ", "hello": "ㅎㅇ",
    "bye": "ㅂㅂ", "bye bye": "ㅂㅂ", "cya": "ㅂㅂ", "see you": "ㅂㅂ",
    "wait": "ㄱㄷ", "hold on": "ㄱㄷ", "one sec": "ㄱㄷ", "wait up": "ㄱㄷ",
    "where are you": "ㅇㄷ", "where r u": "ㅇㄷ", "where you at": "ㅇㄷ",
    "who": "ㄴㄱ", "who is that": "ㄴㄱ",
    "ready": "ㄹㄷ", "you ready": "ㄹㄷ", "ready?": "ㄹㄷ",
    "gg": "ㅈㅈ", "good game": "ㅈㅈ",
    "lets go": "ㄱㄱ", "let's go": "ㄱㄱ", "go go": "ㄱㄱ",
    "congrats": "ㅊㅋ", "congratulations": "ㅊㅋ",
    "lol": "ㅋㅋㅋ", "haha": "ㅋㅋㅋ", "lmao": "ㅋㅋㅋ",
    "brb": "금방 올게",           # "I'll be right back"
    "afk": "잠수",                # source-confirmed gamer term for idle/away
    "nice shot": "굿샷",          # source-confirmed transliteration in use
    "nice": "굿", "good job": "ㅅㄱ", "well played": "잘했어",
    "one more": "한판 더", "one more round": "한판 더", "again": "한판 더",
    "i'm a newbie": "뉴비임", "noob": "뉴비",
    "im lagging": "렉 걸렸어", "i'm lagging": "렉 걸렸어", "lag": "렉",
    "i got disconnected": "팅겼어", "disconnected": "팅겼어",
}

# Runs of a single jamo: ㅋㅋㅋㅋ, ㅎㅎ, ㅠㅠㅠ …
# Plain words, not "(sad)" — these double as sentence PREFIXES
# ("ㅠㅠ 미안해" -> "Aw, sorry"), where a parenthetical would read wrong.
_KO_REPEAT = {"ㅋ": "lol", "ㅎ": "haha", "ㅠ": "aw", "ㅜ": "aw"}

# TIER 2 (_KO_JARGON) only adds a hint to the prompt — the model still does
# the translating — so a slightly-off gloss degrades gracefully instead of
# hard-overriding. 어그로 / 고인물 / 뉴비 / 버스 / 잠수 are source-confirmed;
# the rest are widely-used gaming terms worth having a Korean speaker
# sanity-check.
_KO_JARGON = {
    "어그로": "aggro (pulling enemy attention, or attention-seeking)",
    "고인물": "a hardcore veteran player",
    "뉴비": "a newbie",
    "버스": "being carried by a stronger player",
    "잠수": "going AFK / idle",
    "현질": "spending real money in-game",
    "팅기": "getting disconnected",
    "팅겼": "got disconnected",
    "렉": "lag",
    "딜": "damage (DPS)",
    "핵": "hacking / cheating",
    "트롤": "trolling / throwing the game",
    "만렙": "max level",
    "눕": "noob",
    # From real captured chat 2026-08-31: "이거 디코 못들가나" came out as
    # "Can't we go into Deco?" — it transliterated instead of recognising the
    # app name.
    "디코": "Discord (the voice-chat app)",
    # "scrim" first on purpose: with "in-house" leading, the model reached for
    # "skirmish" half the time, which reads like a history book rather than
    # chat. Word ORDER inside a gloss steers the output. 4/4 "scrim" after.
    "내전": "a scrim (in-house match between friends)",
    "겜": "game",
    "톡": "KakaoTalk / a chat message",
    # From real captured chat 2026-08-31: "맥콜도 가끔 먹으면 맛있잖음" came out
    # as "It's great for feeding back." and, on a retry, "if you eat MacCallum
    # too" — the model doesn't know the brand and invents a word that sounds
    # like it. It's a drink, so the sentence is about taste, not people.
    "맥콜": "McCol (a Korean barley-flavoured soft drink)",
    # --- subject recovery -------------------------------------------------
    # Korean drops subjects, and with none stated the model defaults to "it",
    # which turns a remark about a PLAYER into one about an object:
    # "별로 안 강함" ("he's not that strong") came out as "It's not that
    # strong" 3 times out of 3.
    #
    # TWO general prompt hints were tried for this and BOTH were rejected —
    # one left this line unchanged while inverting "방 팠어", the other made
    # "You killed me" and "I killed you" produce the same sentence. A
    # per-word Tier 2 hint works where a global rule could not, because it
    # fires only on the handful of words where the ambiguity actually bites.
    #
    # Worded as "with no stated subject" on purpose, so an explicit subject
    # still wins: verified that "이 총 강함" stays "This gun's really strong"
    # and "이 무기 별로 안 강함" stays "This weapon isn't that strong".
    "강함": "strong; with no stated subject this is usually about a player's skill",
    "잘하네": "plays well; with no stated subject this is about a person",
    "못하네": "plays badly; with no stated subject this is about a person",
    # Confirmed by the user (a GunZ player) 2026-09-03: in this game "잘 잡혀"
    # is about HIT REGISTRATION, not catching something. It came out as "Is it
    # catching well!?" next to a question about ping, which is the giveaway.
    "잡혀": "hits registering / connection holding up",
    "잘 잡혀": "hits register well",
}

# OCR reads a STANDALONE Hangul jamo as its Latin look-alike, because at chat
# sizes they are the same glyph: ㅇ and "o" are both just a circle. Real
# captured example: '"ㅇㅇ" 이건 무슨 뜻인거 같아?' arrived as '"oo"이건 ...',
# so the ㅇㅇ entry in _KO_ABBREV could never fire.
#
# This is NOT a capture-resolution problem and cannot be fixed by grabbing
# more pixels: rendering the same line at 11, 13, 16, 20 and 26 px and OCRing
# each produced "ㅇ ㅇ", "ㅇ o", "o o", "ㅇo" and "o o" respectively — the
# confusion is total at every size, because there is no extra information in a
# bigger circle. It has to be repaired in text.
# U+25CB is the geometric circle; U+110B is the "initial position" form of
# ieung, which is a different codepoint that renders identically.
_LOOKALIKE_TO_JAMO = {"o": "ㅇ", "O": "ㅇ", "0": "ㅇ",
                      "○": "ㅇ", "ᄋ": "ㅇ"}


def _repair_jamo(token):
    """Map a short OCR'd look-alike token back to the jamo it must have been.

    Deliberately conservative: the result is only accepted when it lands on a
    KNOWN entry in the verified Tier 1 table. That guard is what makes this
    safe to run on every message — an English "o" or "oo" that isn't a real
    abbreviation simply converts to nothing and is left alone.
    """
    if not token or len(token) > 3:
        return None
    fixed = "".join(_LOOKALIKE_TO_JAMO.get(c, c) for c in token)
    return fixed if fixed != token and fixed in _KO_ABBREV else None

_PUNCT = re.compile(r"[\s.!?~,ㆍ·…\"'()]+")

# Sentences whose SUBJECT is the listener — "you got a new fan", "u killed me".
# Only the leading position counts: "I killed you" and "Did you see that?" have
# "you" elsewhere and must NOT match, which is exactly what keeps the hint in
# _source_hint from firing where its bias would be wrong. "your aim is good"
# doesn't match either, since  won't split "you" from "your".
_YOU_SUBJECT = re.compile(r"^\s*(?:and\s+|but\s+|so\s+)?(?:you|u)\b", re.I)


def ko_shortcut(text):
    """Exact-match a whole message against the Tier 1 table. Returns None when
    it isn't a pure shorthand message, so the model handles it normally."""
    t = _PUNCT.sub("", text)
    if not t:
        return None
    if len(set(t)) == 1 and t[0] in _KO_REPEAT and len(t) >= 2:
        return _KO_REPEAT[t[0]]
    return _KO_ABBREV.get(t)


def en_shortcut(text):
    """Whole-message English -> the Korean a player would actually type."""
    t = text.strip().lower().rstrip("!.?~ ")
    t = " ".join(t.split())
    return _EN_TO_KO.get(t)


# Few-shot examples were TRIED AND REJECTED (2026-08-31). Adding three
# hand-checked example pairs to the prompt made things WORSE on held-out
# lines: "방 팠어" ("I made a room") became "I left the room", and worst of
# all an English input came back untranslated — "are you practicing?" ->
# "are you practicing?" — i.e. the examples pulled the model back into the
# echo failure the output marker exists to prevent. Left here as a signpost
# so it isn't re-attempted without a proper A/B on held-out lines.
_FEWSHOT = {"ko-en": [], "en-ko": []}


def ko_split_leading_abbrev(text):
    """Split a leading chat abbreviation off the rest of a message.

    'ㅇㅇ 이거 번역되는지 봐줘' -> ('yeah', '이거 번역되는지 봐줘')

    These prefixes are extremely common ("ㅇㅇ 그래", "ㄱㅅ 잘가") and the model
    can't read them: it passed the ㅇㅇ through as mangled jamo, producing
    "Check if this ㅍㄹ can be translated." Peeling the prefix off and glossing
    it from the verified table leaves the model a clean sentence to translate.
    Returns (None, text) when there's no such prefix.
    """
    parts = text.split(None, 1)
    if len(parts) != 2:
        return None, text
    head, rest = parts
    # A QUOTED opening token is being talked ABOUT, not used as a prefix.
    # Real captured line: '"ㅇㅇ" 이건 무슨 뜻인거 같아?' = "what do you think
    # ㅇㅇ means?" — stripping the quoted token and glossing it turned that
    # into "Yeah, what do you think this means?", deleting the very word the
    # question was about. Leave quoted tokens in place; ko_jargon_hint
    # explains them to the model instead.
    if head[:1] in _QUOTE_CHARS:
        return None, text
    key = _PUNCT.sub("", head)
    gloss = _KO_ABBREV.get(key)
    if gloss is None:
        repaired = _repair_jamo(key)          # "oo" that was really ㅇㅇ
        if repaired:
            gloss = _KO_ABBREV.get(repaired)
    if gloss is None and key and len(set(key)) == 1 and key[0] in _KO_REPEAT:
        # Laughter/crying runs are just as common as a prefix ("ㅋㅋㅋ 진짜 웃겨")
        # and equally unreadable to the model.
        gloss = _KO_REPEAT[key[0]]
    if gloss and rest.strip():
        return gloss, rest.strip()
    return None, text


_QUOTE_CHARS = "\"'“”‘’「『"
_QUOTED = re.compile(r"[\"'“‘「『]\s*([^\"'“”‘’」』]{1,4}?)\s*"
                     r"[\"'”’」』]")


# The placeholder has to clear THREE bars, each one measured:
#   1. survive the round trip verbatim — "____" came back with the wrong
#      number of underscores, so it must not be punctuation;
#   2. not read as gibberish — "QQZZ" survived fine but made the model
#      editorialise instead of translate ('"QQZZ" 이건 무슨 뜻인거 같아?' ->
#      "I think \"QQZZ\" is some kind of code or abbreviation."), the same
#      answering-instead-of-translating failure the prompt is built to avoid.
#      An ordinary word in the same sentence translates correctly, so it is
#      the token's strangeness that trips it, not the grammar;
#   3. never plausibly appear in real chat, since restore rewrites it.
# "Zorvax" is word-shaped enough for bar 2 and alien enough for bar 3:
# measured 5/5 survival and 0/5 editorialising across five sentence forms.
_PLACEHOLDER = "Zorvax"
_PLACEHOLDER_RE = re.compile(
    r"[\"“‘]?\s*(Zorvax[A-Z]?)\s*[\"”’]?")



# Player names inside a message body, protected the same way quoted
# abbreviations are — the model otherwise reads them as common nouns and
# translates them. Real capture: "gemi다만듬?" (Syudo asking gemi whether
# they'd finished making them all) became "Just shaping gems?" — the user's
# OWN nickname turned into "gems", 4 times out of 4.
#
# TWO things are wrong there and a placeholder alone fixes only one. Measured:
#   "gemi다만듬?"      -> "Just shaping gems?"          (4/4)
#   "gemi 다 만듬?"    -> "Got the gemi all done?"      (4/4) name kept, but
#                                                       still read as a noun
#   "Zorvax다만듬?"    -> "Just shaping Zorvax?"         even a name-shaped
#                                                       token fails unspaced
#   "Kestrin 다 만듬?" -> "Did Kestrin finish it already?" (4/4) correct
# So the substitution ALSO inserts spaces: Korean is written without spaces
# around a Latin nickname, and the tokenizer cannot segment "gemi다만듬".
#
# Placeholders are person-shaped, not thing-shaped: "Zorvax 다 만듬?" came back
# as "Almost done with Zorvax?" — read as an object rather than someone being
# addressed — while "Kestrin"/"Marlow"/"Davin" read as people.
_NAME_PLACEHOLDERS = ["Kestrin", "Marlow", "Davin", "Rowan"]


def _name_pattern(name):
    """Match a nickname even when Korean is jammed against it ("gemi다"),
    but not inside a longer Latin word ("gemini")."""
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])",
                      re.I)


def protect_names(text, names):
    """Swap known player names for person-shaped placeholders, spaced out.

    Only names carrying an ASCII letter or digit are protected: those are the
    ones the model mistakes for English nouns (gemi -> gems, coconut -> the
    coconut). Longest first, so a nickname containing another one still wins.
    Returns (text_for_model, [(placeholder, original), ...]).
    """
    subs = []
    for name in sorted((n for n in names or ()), key=len, reverse=True):
        if len(name) < 3 or not re.search(r"[A-Za-z0-9]", name):
            continue
        if len(subs) >= len(_NAME_PLACEHOLDERS):
            break
        pat = _name_pattern(name)
        m = pat.search(text)
        if not m:
            continue
        ph = _NAME_PLACEHOLDERS[len(subs)]
        # Spaces are part of the fix, not cosmetic - see the note above.
        text = pat.sub(" " + ph + " ", text)
        subs.append((ph, m.group(0)))
    return re.sub(r"[ ]{2,}", " ", text).strip(), subs


def restore_names(out, subs):
    """Put the real nicknames back, exactly as they were written."""
    for ph, original in subs:
        out = re.sub(r"(?<![A-Za-z0-9])" + ph + r"(?![A-Za-z0-9])",
                     original.replace(chr(92), chr(92) * 2), out)
    return out


def ko_protect_quoted_abbrevs(text):
    """Swap a QUOTED chat abbreviation out for a placeholder before translating.

    Someone asking '"ㅇㅇ" 이건 무슨 뜻인거 같아?' needs the token itself to
    reach the reader — it is the subject of the question. The model cannot
    deliver that. Measured on this 7B:

      * left alone, it CORRUPTS the jamo: "ㄱㅅ" came back as "ㄱㅈ",
        "ㅇㅇ" as "ㅇㅁ" — the one word the sentence is about, altered.
      * given the meaning as a prompt hint, it substitutes the meaning INTO
        the quotes: 'What do you think "yeah" means?' — circular, and the
        reader still never learns what was asked.

    So the token never goes to the model at all. We translate around a
    placeholder and splice the real token plus its gloss back in ourselves,
    which is exact by construction. OCR look-alikes are repaired first, so
    the far more common '"oo"이건 무슨 뜻...' is handled too.

    Returns (text_for_model, [(placeholder, token, gloss), ...]).
    """
    subs = []
    def _swap(m):
        key = _PUNCT.sub("", m.group(1))
        gloss = _KO_ABBREV.get(key)
        token = key
        if gloss is None:
            repaired = _repair_jamo(key)
            if not repaired:
                return m.group(0)          # not a known abbrev — leave it be
            gloss, token = _KO_ABBREV.get(repaired), repaired
        if not gloss:
            return m.group(0)
        ph = _PLACEHOLDER + (chr(ord("A") + len(subs)) if subs else "")
        subs.append((ph, token, gloss))
        return f'"{ph}"'
    return _QUOTED.sub(_swap, text), subs


def ko_restore_quoted_abbrevs(out, subs):
    """Put the real token and its meaning back where the placeholder went."""
    for ph, token, gloss in subs:
        if ph in out:
            out = _PLACEHOLDER_RE.sub(
                lambda m, t=token, g=gloss: f'"{t}" ({g})'
                if m.group(1) == ph else m.group(0), out)
        else:
            # The model dropped the placeholder entirely — still tell the
            # reader what the token meant rather than losing it silently.
            out = out.rstrip() + f"  [{token} = {gloss}]"
    return out


def ko_jargon_hint(text):
    """Gloss line for any gaming jargon present, to append to the prompt."""
    hits = [f"{k} = {v}" for k, v in _KO_JARGON.items() if k in text]
    if not hits:
        return ""
    return " Game-chat terms: " + "; ".join(hits) + "."


# The model intermittently emits a curly apostrophe where a SPACE belongs,
# gluing two words together: observed "from time to’time too" and "Back in
# the’ten years ago". Only split when what follows is a real word — the same
# character is a legitimate apostrophe in "It’s", "don’t", "you’re",
# "we’ll", so those suffixes are left alone.
_CONTRACTIONS = {"s", "t", "d", "m", "re", "ve", "ll", "em"}
_GLUED_APOSTROPHE = re.compile(r"(?<=[A-Za-z])’([A-Za-z]+)")

# The model answering the chat line instead of translating it opens in a very
# consistent way — first-person speculation about the content. Real captures:
# "I think \"ㅇㅇ\" is some kind of code name or alias", "I'm not sure what
# \"ㅇㅇ\" means-have you checked any dictionaries or forums?". The second one
# is why a question-mark test alone is not enough: it answers WITH a question.
_ANSWERING = re.compile(
    r"^\s*(?:i think\b|i\'?m not sure\b|i\'?m pretty sure\b|it\'?s (?:likely|probably)\b"
    r"|probably\b|that (?:sounds|seems) like\b|maybe it\b)", re.I)


# Characters that ride along invisibly when a key is pasted from a web page,
# a chat message or a PDF. An HTTP header is encoded as latin-1, so ANY of
# these makes http.client raise
#   UnicodeEncodeError: 'latin-1' codec can't encode character '​'
# which reaches the user as an unreadable "latin" error that says nothing
# about the real problem: the key has junk in it.
_KEY_INVISIBLES = dict.fromkeys(
    map(ord, "​‌‍﻿ ⁠"), None)
_KEY_QUOTES = "\"'“”‘’«»"


def clean_api_key(raw):
    """Make a pasted key usable, or leave it visibly wrong.

    Strips surrounding quotes, invisible characters and ALL whitespace — an
    API key never legitimately contains any of them, so removing them can only
    rescue a paste, never corrupt a valid key.
    """
    s = (raw or "").translate(_KEY_INVISIBLES)
    s = s.strip().strip(_KEY_QUOTES).strip()
    return "".join(ch for ch in s if not ch.isspace())


def looks_unreliable(source, out, source_is_korean):
    """Did the local model probably get this wrong?

    Used by the hybrid backend to decide whether a line is worth spending a
    cloud call on. Deliberately conservative — a false positive costs a few
    tokens, a false negative shows the user a bad translation.

    Every signal here is one already known to correlate with a real failure:
    an empty or degenerate answer, the source echoed back untranslated, source
    script surviving into English, or the model answering a question instead
    of translating it.
    """
    out = (out or "").strip()
    if not out or _looks_like_garbage(out):
        return True
    if out == (source or "").strip():
        return True                       # echoed the input
    if source_is_korean and re.search(r"[가-힣]", out):
        return True                       # Korean survived into the English
    if (source or "").rstrip().endswith(("?", "？")) and _ANSWERING.match(out):
        return True                       # answered instead of translating
    return False


def _scrub_key(text, key):
    """Never let an API key reach a status bar, a log file, or review_log."""
    if key and key in text:
        text = text.replace(key, "<api key>")
    return text


def _fix_glued_apostrophe(text):
    return _GLUED_APOSTROPHE.sub(
        lambda m: m.group(0) if m.group(1).lower() in _CONTRACTIONS
        else " " + m.group(1), text)


def _strip_special(out):
    out = _SPECIAL_TOKEN.sub("", out)
    # <br> was a line break, so it becomes a space; other tags just vanish.
    out = _HTML_TAG.sub(
        lambda m: " " if m.group(0).lower().lstrip("<").startswith("br") else "", out)
    out = _fix_glued_apostrophe(out)
    return re.sub(r"[ \t]+", " ", out).strip()


def _looks_like_garbage(out):
    """True only if the model clearly rambled — echoed our instructions, looped
    on a repeated word, or ran away to the token cap."""
    low = out.lower()
    if any(p in low for p in ("only the translation", "no explanation",
                              "original text", "no commentary", "as per instruction",
                              "translation engine", "translate the user")):
        return True
    words = out.split()
    if len(words) >= 8:
        top = collections.Counter(words).most_common(1)[0][1]
        if top / len(words) > 0.35:          # degenerate repetition loop
            return True
    return len(out) > 360                      # near the num_predict cap = runaway


class TranslatorError(Exception):
    pass


def _build_user_prompt(texts, lang):
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    return f"Translate these {len(texts)} game-chat lines to {lang}:\n{numbered}"


def _parse_numbered(raw, texts):
    by_index = {}
    for line in raw.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        by_index[int(m.group(1))] = (m.group(2) or "").strip()
    return [by_index.get(i + 1) or original for i, original in enumerate(texts)]


class _BaseTranslator:
    label = "translator"

    def __init__(self, lang, timeout, retries=1):
        self.lang = lang
        self.timeout = timeout
        self.retries = retries

    def translate_batch(self, texts):
        if not texts:
            return []
        user_prompt = _build_user_prompt(texts, self.lang)
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                return _parse_numbered(self._generate(user_prompt), texts)
            except TranslatorError as e:
                last_err = e
                if attempt < self.retries:
                    time.sleep(0.6)
        raise last_err

    def _generate(self, user_prompt):
        raise NotImplementedError

    # ----- non-Korean chat (ported from GemiTok) ---------------------------
    def translate_foreign(self, text):
        """Translate one NON-Korean line, clause by clause, then join.

        A verbatim port of GemiTok's pipeline (see foreign.py), which was
        measured line by line on real Spanish stream chat. Korean never comes
        here — main.py keeps sending it down the Korean path, which has the
        spacing fix, glossary and subject hints this one deliberately lacks.
        Returns "" when the model didn't really translate it, and the caller
        then shows nothing.

        Whole-line translation lost track of WHO: with another person named
        earlier in the line, the model handed the speaker's own request to
        them ("ese pata juega bravazo, me saludas?" -> "...give HIM a
        shoutout?"). By clause: "...Can you give ME a shoutout?"
        """
        src = foreign.normalize_slang(text)
        # A leading laugh is translated as agreement: "jajaja se debe poder"
        # -> "Sure, it should work." (3/3). Without it: "It should work."
        laugh = ""
        m = foreign._LEADING_LAUGH.match(src)
        if m and src[m.end():].strip():
            laugh, src = "Haha, ", src[m.end():].strip()
        # Same at the end: "…? jaja" came back as "…? Jaja, right?" — the
        # model invents around a bare laugh.
        tail = ""
        m = foreign._TRAILING_LAUGH.search(src)
        if m and src[:m.start()].strip():
            tail, src = " haha", src[:m.start()].rstrip(" ,")
        parts = [p.strip() for p in foreign._CLAUSE_SPLIT.split(src) if p.strip()]
        if len(parts) < 2 or len(parts) > 4:
            parts = [src]          # long lines: one call, not four
        tagalog = foreign.looks_tagalog(text)
        spanish = foreign.foreign_language(text) == "es" and not tagalog
        outs = []
        for part in parts:
            out = self._foreign_clause(part.rstrip(", "), spanish, tagalog)
            if not out:
                return ""      # one bad clause would make the whole line wrong
            if part.rstrip().endswith(",") and out[-1:] not in ",.!?":
                out += ","
            if outs and outs[-1].endswith(",") and part[:1].islower():
                first = out.split(None, 1)[0]
                if not (first == "I" or first.startswith("I'")):
                    out = out[:1].lower() + out[1:]
            outs.append(out)
        joined = " ".join(outs)
        if laugh:
            first = joined.split(None, 1)[0] if joined else ""
            if not (first == "I" or first.startswith("I'")):
                joined = joined[:1].lower() + joined[1:]
            joined = laugh + joined
        return joined + tail

    def _foreign_clause(self, src, spanish, tagalog=False):
        """One clause. The prompt shape is this project's own (naming
        video-game chat, and the trailing marker for the model to complete),
        which is what keeps the 7B translating questions instead of answering
        them — Tencent's documented prompt forms replied to most of a bait
        set ("de donde eres?" -> "I'm from China")."""
        # Splitting creates short bare questions ("me ayudas?"), which the
        # model then answered ("Sure! What do you need help with?"). Asking
        # for the output to stay a question fixed all 7 such cases.
        question = src.rstrip().endswith("?")
        marker = ("English (casual, natural, still a question):" if question
                  else "English (casual, natural):")
        # GATED on the clause containing me/te: ungated it pushed unrelated
        # lines toward I/you, and on "conmigo" it produced "Casement with me!"
        # for "cásate conmigo" (3/3) instead of "Marry me."
        hint = (' Spanish "me" refers to the player who wrote the line (I/me), '
                'and "te"/"tú" refers to the player being spoken to (you).'
                ) if spanish and foreign._ME_TE.search(src) else ""
        # Taglish that tripped a Spanish marker ("lupet naman te": "te" is
        # "ate", sis) must NOT get the Spanish hint, which turned it into
        # "Hey there!" instead of "That's insane!".
        if tagalog:
            hint = " The chat may be Tagalog/Taglish (Filipino slang)."
        ref = ""
        if (foreign._SHOUTOUT_REQ.search(src)
                and not re.search(r"\bdesde\b", src, re.I)):
            ref = ("Reference the following translations:\n"
                   "saludo translates to shoutout\n"
                   "saludas translates to give a shoutout\n\n")
        prompt = (ref + "Translate the following line of video-game chat into "
                  f"English. Output only the translation.{hint}"
                  f"\n\n{src}\n\n{marker}")
        try:
            out = self._complete(prompt, 0.2)
        except urllib.error.URLError as e:
            raise TranslatorError(f"Ollama unreachable: {e}") from e
        out = _strip_special(out or "").strip().strip('"').strip()
        # Much longer than its source means rambling; a chatbot phrase means
        # it answered the line instead of translating it.
        if len(out) > 4 * len(src) + 40 or foreign._REPLY.search(out):
            return ""
        return out

    def _complete(self, prompt, temperature):
        raise NotImplementedError

    def health_check(self):
        raise NotImplementedError


_CONF_TLS = threading.local()


class Translator(_BaseTranslator):
    """Local Ollama backend."""

    def __init__(self, model, url, source_lang, lang, timeout, keep_alive="30m",
                 retries=1, mt_mode=False, max_parallel=8, casual=True):
        super().__init__(lang, timeout, retries)
        self.model = model
        self.source_lang = source_lang
        self.casual = casual
        # Nicknames seen speaking in this session; main.py keeps it current.
        self.known_names = set()
        # Optional second opinion for lines this one probably got wrong. Set
        # by main.py in hybrid mode; None means "no second opinion".
        self.reviewer = None
        self.url = url.rstrip("/")
        self.keep_alive = keep_alive
        # Dedicated MT models (e.g. hy-mt2/qwen3.5-mt) can't handle a numbered
        # batch reliably — they echo or hallucinate it. In mt_mode we
        # translate each line on its own request, several CONCURRENTLY.
        self.mt_mode = mt_mode
        self.max_parallel = max(1, int(max_parallel))
        self.label = f"ollama {model}"

    def translate_batch(self, texts, contexts=None):
        """contexts[i] is the line that came BEFORE texts[i] in chat, or None.

        Korean drops subjects, and which subject was dropped is frequently
        recoverable only from the previous line. Measured on pairs where the
        same sentence has opposite subjects:
            "저 사람 어때?"  / "별로 안 강함" -> "They're not that strong."
            "이 총 어때?"    / "별로 안 강함" -> "It's not that strong."
        With no background the model answers "they" to both and scores 1/4;
        with it, 4/4. A per-word glossary hint cannot do this — it has to
        commit to person OR thing for the word, and is wrong half the time.
        """
        if not self.mt_mode:
            return super().translate_batch(texts)
        if not texts:
            return []
        if contexts is None:
            # Default: within one captured frame the previous line really is
            # the previous line of chat, so use it.
            contexts = [None] + list(texts[:-1])
        pairs = list(zip(texts, list(contexts) + [None] * len(texts)))
        if len(texts) == 1:
            return [self._mt_one(pairs[0][0], pairs[0][1])]
        workers = min(self.max_parallel, len(texts))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(lambda pc: self._mt_one(pc[0], pc[1]), pairs))

    def _fewshot_block(self):
        """Worked examples for the prompt — currently empty on purpose, see
        the _FEWSHOT comment. Kept as a hook so the idea can be re-tested
        properly rather than re-implemented from scratch."""
        if self._from_korean() and self.lang.strip().lower().startswith("english"):
            pairs = _FEWSHOT["ko-en"]
        elif (self.lang.strip().lower().startswith("korean")
              and self.source_lang.strip().lower().startswith("english")):
            pairs = _FEWSHOT["en-ko"]
        else:
            return ""
        if not pairs:
            return ""
        lines = "\n".join(f"{src} -> {dst}" for src, dst in pairs)
        return f"\n\nExamples:\n{lines}"

    def _output_marker(self):
        """Trailing "<Target>:" line that the model completes.

        This is load-bearing for RELIABILITY, not just style: without it the
        model returned an empty completion 3 times out of 6 on one ordinary
        sentence (and empty means we fall back to echoing the input). With the
        marker: 0 out of 6.

        The tone hint lives HERE rather than in the instruction on purpose —
        putting "casual/informal" up in the instruction made the model ANSWER
        the line instead of translating it ("is korean too formal?" ->
        "아니요, 전혀 아닙니다!"), while in the marker it only shapes the
        register: "where are you from?" becomes 너 어디서 왔어? instead of the
        stiff 당신은 어디 출신이에요?.
        """
        if not self.casual:
            return f"{self.lang}:"
        if self.lang.strip().lower().startswith("korean"):
            return f"{self.lang} (informal, 반말):"
        return f"{self.lang} (casual, natural):"

    def _from_korean(self):
        return self.source_lang.strip().lower().startswith("korean")

    def _source_hint(self, text=""):
        """Grammar note about the SOURCE language, when it earns its place.

        Korean drops subjects, and the model consistently guessed wrong on
        requests: "이거 번역되는지 봐줘" ("check whether this translates" —
        addressed to YOU) came out as "Let me see if I can translate this",
        flipping who acts. Naming the "-줘" ending fixes that, and measurably
        improved two other lines as a side effect ("이런것도 번역이 되나" and
        "…검수 한번 해보시죠") with no regressions across the test set.
        Feeding the surrounding chat as context, by contrast, did NOT fix it.
        """
        if self._from_korean():
            return (" Korean omits subjects: a \"-줘\" ending means the speaker is "
                    "asking the LISTENER to do it, not doing it themselves. "
                    "Translate slang and abbreviations too.")
        # English -> Korean: "You got a new fan." came back as
        # "새로운 팬 생겼어." — the addressee vanished, and 생기다 with no
        # subject reads as being about the SPEAKER, so it inverts who the
        # sentence is about.
        #
        # This hint is GATED, and the gate is the whole point. Four ungated
        # phrasings were measured, and every one of them biased the model
        # toward whichever pronoun the hint named rather than teaching it to
        # read the subject:
        #   - naming 너/나      -> "You killed me" inverted to "너 죽였어"
        #                          ("I killed you") 3 times in 5;
        #   - naming roles      -> "You killed me" and "I killed you" produced
        #                          the IDENTICAL sentence;
        #   - naming 네가/내가   -> same collapse, 5/5, and "I'll carry you"
        #                          became "you'll carry me";
        #   - all of them also cost unrelated idiom ("that was close" went from
        #     "거의 됐어" to the literal-distance "꽤 가까웠어" 4 times in 5).
        # Applied ONLY where the English subject is demonstrably second
        # person, the 네가 bias is correct by construction, and every other
        # line keeps the untouched prompt. Measured that way: targets fixed
        # 5/5, and non-matching lines byte-identical to baseline.
        if _YOU_SUBJECT.match(text or ""):
            return (" If the English names who is doing the action, keep that "
                    "person in the Korean using the subject form 네가 (you) or "
                    "내가 (I). Leave everything else as a Korean player would "
                    "naturally say it.")
        return ""

    def _mt_one(self, text, context=None):
        clean = text.strip()
        if not clean:
            return text
        original = clean          # kept for the give-up path; `clean` gets
                                  # rewritten when a leading abbrev is split off
        # Korean shorthand: answer from the table and skip inference entirely —
        # both more accurate than the model and instant.
        prefix = ""
        if self._from_korean():
            shortcut = ko_shortcut(clean)
            if shortcut:
                return shortcut
            # "ㅇㅇ 이거 …" — gloss the abbreviation ourselves and hand the model
            # only the part it can actually read.
            gloss, rest = ko_split_leading_abbrev(clean)
            if gloss:
                prefix = gloss[0].upper() + gloss[1:] + ", "
                clean = rest
        elif self.lang.strip().lower().startswith("korean"):
            # Reverse direction: send what a Korean player actually types.
            direct = en_shortcut(clean)
            if direct:
                return direct
        # Instruction goes in the PROMPT, not a system message, and it names
        # video-game chat explicitly. Measured against the alternatives on real
        # GunZ lines: with a generic "you are a translation engine" system
        # prompt the 7B answers the chat line instead of translating it
        # ("연습중" -> "Great! Keep practicing and you'll improve faster."),
        # whereas this phrasing translates it ("Practicing") and also resolves
        # gamer slang correctly ("좀더어그로끌려고" -> "To attract more aggro"
        # instead of nonsense). Keep "Output only the translation."
        # A quoted abbreviation is the SUBJECT of the sentence, so it must
        # survive verbatim — the model can't be trusted with it (see
        # ko_protect_quoted_abbrevs). Swap it for a placeholder now, restore
        # it after generation.
        quoted_subs = []
        name_subs = []
        if self._from_korean():
            clean, quoted_subs = ko_protect_quoted_abbrevs(clean)
            clean, name_subs = protect_names(clean, self.known_names)
        jargon = ko_jargon_hint(clean) if self._from_korean() else ""
        # Tencent's own model card documents a "with context" prompt form:
        # give background first, then ask for the translation. Placed BEFORE
        # the instruction so the instruction stays adjacent to the text, which
        # is where the output marker's reliability comes from.
        background = ""
        if context and str(context).strip() and self._from_korean():
            background = ('Background: the previous line in this game chat was '
                          '"' + str(context).strip() + '".\n\n')
        prompt = (background
                  + f"Translate the following line of {self.source_lang} video-game "
                  f"chat into {self.lang}.{self._source_hint(clean)}{jargon} "
                  f"Output only the translation."
                  f"{self._fewshot_block()}"
                  f"\n\n{clean}\n\n{self._output_marker()}")
        # num_predict is a hard ceiling on rambling: a chat line's translation
        # is short, so this caps latency too. The stop list cuts generation at
        # HY's leaked control tokens so we don't pay to generate text
        # _strip_special would discard — they arrive mangled, hence several
        # spellings. The regex remains the actual guarantee; these are cheaper.
        # repeat_penalty 1.1 is llama.cpp's default. It was 1.3 here, inherited
        # from the douyin-translator project where a 1.8B model needed the
        # heavier hand to stop it degenerating — that was never re-justified
        # for this 7B, and it actively hurts: Korean reduplicates a lot
        # (가자 가자 가자, 진짜 진짜), and at 1.3 the model corrupts the repeat
        # rather than translating it ("Let's go! Let's go! Let't go!"). At 1.1
        # the same line comes out clean, and it also keeps dropped subjects
        # ("I died again" vs "Got killed again"). num_predict 120 leaves room
        # for a long chat line; _looks_like_garbage still catches runaways.
        last_err = None
        # At least two attempts regardless of the retries setting: the model
        # intermittently returns an EMPTY completion for a perfectly ordinary
        # line (verified — the identical prompt gave Korean on one call and ''
        # on the very next). Falling back to the input on the first empty is
        # what made reverse translation echo your English straight back.
        # A question whose translation contains no question mark is the
        # signature of the model ANSWERING the line instead of translating it
        # — the failure this prompt is built to avoid, which still slips
        # through on some forms. '"ㅇㅇ" 이건 무슨 뜻인거 같아?' came back as
        # "I think \"ㅇㅇ\" is some kind of code name" (a statement) roughly
        # half the time, and as the correct "What do you think ... means?" the
        # other half. It is worth spending a retry on, and one extra attempt
        # takes ~0.2s. Only fires on an explicit "?" in the source, so a
        # rhetorical line that legitimately becomes a statement is unaffected
        # unless it was punctuated as a question.
        asks_question = clean.rstrip().endswith(("?", "？"))
        attempts = max(3 if asks_question else 2, self.retries + 1)
        fallback = None
        for attempt in range(attempts):
            try:
                # Nudge sampling on a retry, otherwise a greedy decode just
                # reproduces the same empty result.
                out = _strip_special(
                    self._complete(prompt, 0.6 if attempt else 0.2).strip())
                if not out or _looks_like_garbage(out):
                    if attempt < attempts - 1:
                        time.sleep(0.15)
                        continue
                    # Give up: show the FULL original line, not the remainder
                    # left over after splitting a leading abbreviation off.
                    return original
                answered = asks_question and (
                    "?" not in out or _ANSWERING.match(out))
                if answered and attempt < attempts - 1:
                    # Keep the first such answer: if every attempt comes back a
                    # statement, that is better than showing untranslated
                    # Korean, so this is a preference and not a hard reject.
                    fallback = fallback or out
                    time.sleep(0.1)
                    continue
                if prefix and out:
                    # The model wrote a standalone sentence, so it starts with a
                    # capital; after "Yeah, " that reads wrong. Lowercase it,
                    # except "I"/"I'm", which must stay capitalised.
                    first = out.split(None, 1)[0]
                    if not (first == "I" or first.startswith("I'")):
                        out = out[0].lower() + out[1:]
                if quoted_subs:
                    out = ko_restore_quoted_abbrevs(out, quoted_subs)
                if name_subs:
                    out = restore_names(out, name_subs)
                final = prefix + out
                if self.reviewer is not None and looks_unreliable(
                        original, final, self._from_korean()):
                    # Only lines that failed a check reach the cloud, so the
                    # common case costs nothing. Falling back to the local
                    # answer on any error keeps chat flowing offline.
                    try:
                        second = self.reviewer.translate_batch(
                            [original], contexts=[context])[0]
                        if second and second.strip() != original.strip():
                            return second
                    except TranslatorError:
                        pass
                return final
            except urllib.error.URLError as e:
                last_err = TranslatorError(f"Ollama unreachable: {e}")
            except Exception as e:  # pragma: no cover
                last_err = TranslatorError(str(e))
            if attempt < self.retries:
                time.sleep(0.6)
        raise last_err

    def _generate(self, user_prompt):
        payload = {
            "model": self.model,
            "prompt": user_prompt,
            "system": SYSTEM_PROMPT.format(lang=self.lang, src=self.source_lang),
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {"temperature": 0.2, "num_predict": 320},
        }
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{self.url}/api/generate", data=data,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as e:
            raise TranslatorError(f"Ollama unreachable: {e}") from e
        except Exception as e:  # pragma: no cover
            raise TranslatorError(str(e)) from e
        return body.get("response", "") or ""

    def _complete(self, prompt, temperature):
        """One completion from Ollama. The ONLY backend-specific step in
        _mt_one — every other part (glossary, name protection, spacing-aware
        prompt, retries, question detection) is shared, so a second backend
        inherits all of it instead of re-deriving it badly."""
        options = {"temperature": temperature, "num_predict": 120,
                   # repeat_penalty 1.1 is llama.cpp's default. It was 1.3
                   # here, inherited from the douyin-translator project where a
                   # 1.8B needed the heavier hand; that was never re-justified
                   # for this 7B and it actively hurts, because Korean
                   # reduplicates a lot (가자 가자 가자) and at 1.3 the model
                   # corrupts the repeat ("Let's go! Let't go!").
                   "repeat_penalty": 1.1,
                   # Cut generation at HY's leaked control tokens rather than
                   # paying to generate text _strip_special would discard. They
                   # arrive mangled, hence several spellings; the regex remains
                   # the actual guarantee.
                   "stop": ["<|hy", "<｜hy", "<｠|hy", "<）|hy",
                            "hy_End_of_sentence", "hy_end_of_sentence",
                            # Hy-MT3 7B sometimes echoes the prompt's own
                            # label after the answer ("666\n\nEnglish (casual,
                            # natural):"). A blank line never belongs in a
                            # one-line chat translation.
                            "\n\n", "(casual, natural"]}
        payload = {"model": self.model, "prompt": prompt, "stream": False,
                   "keep_alive": self.keep_alive, "options": options,
                   # GemiOppagentic: the lowest token probability is the
                   # translator's own confidence, one of the flagger's signs.
                   "logprobs": True}
        req = urllib.request.Request(
            f"{self.url}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        lps = [t["logprob"] for t in (body.get("logprobs") or [])
               if str(t.get("token", "")).strip()]
        if lps:
            import math
            p = math.exp(min(lps))
            tls = _CONF_TLS
            tls.min_prob = p if getattr(tls, "min_prob", None) is None else min(tls.min_prob, p)
        return body.get("response", "") or ""

    @staticmethod
    def conf_reset():
        """Start tracking confidence for the translation about to run on this thread."""
        _CONF_TLS.min_prob = None

    @staticmethod
    def conf_min():
        """Lowest token probability since conf_reset() on this thread (None = unknown)."""
        return getattr(_CONF_TLS, "min_prob", None)

    def warm_up(self, timeout=180):
        """Load the model into VRAM now, instead of making the first real chat
        message pay for it.

        health_check only asks /api/tags, which lists what is INSTALLED — it
        does not load anything. So the app sat at "Waiting" with the model
        stone cold, and the first line someone typed in game took the full
        load. Measured: cold, a one-character message took 7.5s end to end and
        the load alone was 12.7s from fully evicted; once resident the same
        message takes 0.16s. Nothing about the translation got faster — the
        cost just moves to launch, where it is dead time anyway.

        An empty prompt with num_predict 1 is enough to trigger the load, and
        sending keep_alive with it starts that timer.
        """
        payload = {"model": self.model, "prompt": "", "stream": False,
                   "keep_alive": self.keep_alive, "options": {"num_predict": 1}}
        try:
            req = urllib.request.Request(
                f"{self.url}/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout):
                return True
        except Exception:
            # Never fatal: a failed warm-up just means the first message pays
            # what it used to.
            return False

    def placement(self):
        """(fraction_on_gpu, human_detail) for the loaded model, or (None, msg).

        Worth knowing because it changes latency by an order of magnitude and
        is invisible otherwise. If the model doesn't fit in VRAM, Ollama
        silently runs the overflow on CPU — every translation then takes
        seconds instead of milliseconds, with nothing in the UI to say why.
        Call after warm_up(); an unloaded model reports nothing.
        """
        try:
            with urllib.request.urlopen(f"{self.url}/api/ps", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            return None, str(e)
        for m in data.get("models", []):
            if m.get("name", "").startswith(self.model.split(":")[0]):
                total = float(m.get("size") or 0)
                vram = float(m.get("size_vram") or 0)
                if not total:
                    return None, "size unknown"
                return vram / total, (f"{vram/1e9:.1f} of {total/1e9:.1f} GB "
                                      f"on GPU")
        return None, "model not loaded"

    def health_check(self):
        try:
            with urllib.request.urlopen(f"{self.url}/api/tags", timeout=5) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            return False, f"Ollama not running? ({e})"
        names = {m.get("name", "") for m in tags.get("models", [])}
        if any(n == self.model or n.startswith(self.model) for n in names):
            return True, "ready"
        return False, f"model '{self.model}' not pulled"


class GeminiTranslator(Translator):
    """Google Gemini instead of the local model, for the same pipeline.

    Subclasses the Ollama translator on purpose: ONLY the network call
    differs. Everything that makes this app's translations good — the verified
    abbreviation tables, quoted-token protection, player-name protection,
    Kiwi spacing upstream, the answering-instead-of-translating retry — is
    shared. Measured why that matters: asked raw, the cheap model rendered
    "gemi반갑고" as "nice to meet you" (dropping the person entirely),
    "gemi다만듬?" as "gemini, are you there?", and "그거잘잡혀!?" as "Is that
    laggy?!". Those are exactly the failures the local pipeline already fixes,
    so a backend that bypassed it would be a downgrade dressed up as an
    upgrade.

    PRIVACY: this sends chat lines to Google. The local backend sends nothing
    anywhere. gui.py says so next to the toggle; don't quietly drop that.
    """

    _BASE = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key, model, source_lang, lang, timeout,
                 retries=1, mt_mode=True, max_parallel=8, casual=True):
        super().__init__(model, "", source_lang, lang, timeout,
                         retries=retries, mt_mode=mt_mode,
                         max_parallel=max_parallel, casual=casual)
        self.api_key = clean_api_key(api_key)

    def _complete(self, prompt, temperature):
        if not self.api_key:
            raise TranslatorError("no Gemini API key set")
        if not self.api_key.isascii():
            # Say what is actually wrong. Without this the failure surfaces as
            # a raw latin-1 UnicodeEncodeError from deep inside http.client.
            bad = sorted({ch for ch in self.api_key if not ch.isascii()})
            raise TranslatorError(
                "the Gemini API key contains characters that aren't valid in "
                "a key (%s) — re-copy it from aistudio.google.com/apikey"
                % ", ".join("U+%04X" % ord(c) for c in bad))
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                # Generous because THINKING TOKENS COME OUT OF THIS BUDGET on
                # the reasoning models. At 200 the answer was truncated
                # mid-word ("Did you finish making everything, G") and one line
                # came back untranslated, which looks like a bad translation
                # rather than a budget problem.
                "maxOutputTokens": 400,
            },
        }
        req = urllib.request.Request(
            f"{self._BASE}/models/{self.model}:generateContent",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            # Header, not ?key= — keeps the secret out of URLs, which are the
            # thing that ends up in logs and error messages.
            headers={"x-goog-api-key": self.api_key,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if "error" in data:
            raise TranslatorError(_scrub_key(str(data["error"].get("message", "")),
                                             self.api_key))
        return "".join(
            part.get("text", "")
            for cand in data.get("candidates", [])
            for part in cand.get("content", {}).get("parts", []))

    def warm_up(self, timeout=180):
        return True          # nothing to load; the model lives on Google's side

    def placement(self):
        return None, "cloud (Gemini)"   # no VRAM story to report

    def health_check(self):
        if not self.api_key:
            return False, "Gemini selected but no API key — open Settings"
        try:
            self._complete("Reply with the single word: ok", 0.0)
        except urllib.error.HTTPError as e:
            code = e.code
            if code in (401, 403):
                return False, "Gemini rejected that API key"
            if code == 404:
                return False, f"no such Gemini model: {self.model}"
            if code == 429:
                return False, "Gemini quota exceeded — try later or use the local model"
            return False, f"Gemini error {code}"
        except Exception as e:
            return False, _scrub_key(f"Gemini unreachable: {e}", self.api_key)
        return True, "ready"
