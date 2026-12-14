"""Korean automatic spacing (띄어쓰기) for OCR'd game chat.

Players type Korean with the spaces left out — "그거잘잡혀!?핑문제는없어!?",
"사람들이많이물어보는데" — and the translator's tokenizer cannot segment that.
It picks whichever word boundary it can find, which is routinely the wrong one:

    gemi다만듬?   ->  다만 ("however") + 듬        ->  "Can you tidy up gemi?"
    gemi 다 만듬?  ->  다 ("all") + 만듬 ("made")   ->  "Did gemi finish it already?"

The second is what was actually said. One missing space inverted the meaning,
and this is the normal way people type, not an edge case.

Kiwi (kiwipiepy) is a compiled Korean morphological analyser with a `space()`
method. Chosen over the alternatives because it needs no TensorFlow — the
other well-known Python spacer, PyKoSpacing, would have pulled a deep-learning
stack into a build that is already 775 MB — and because it runs in about
0.1 ms per line, which is nothing next to the ~200 ms translation.

USER WORDS ARE NOT OPTIONAL. Out of the box Kiwi scored 6/11 on real captured
lines and mangled exactly the vocabulary this app exists to handle:

    좀더어그로끌려고  ->  "좀 더어 그로 끌려고"   (어그로 split across words)
    이거디코못들가나  ->  unchanged               (디코 unknown, so no boundary)
    gemi다만듬?      ->  "gemi 다만듬?"          (만듬 unknown)

Feeding it the glossary already in translator.py, plus the nicknames the app
has seen speaking, takes it to 9/11 and fixes every one of those. The two
remaining misses are harmless boundary shifts inside a verb ending.

Everything degrades to a no-op if kiwipiepy is missing, so the app still runs;
translations just go back to being parsed from unspaced text.
"""

import re

_kiwi = None
_added = set()          # user words already registered on the instance above
_unavailable = False    # remember an import failure; don't retry every line

# Hangul syllables — a line with none of these needs no Korean spacing.
_HANGUL = re.compile(r"[가-힣]")

# A run of BARE jamo (ㅇㅇ, ㄱㅅ, ㅋㅋㅋ) immediately followed by a real syllable
# is always two tokens: the chat abbreviation, then the sentence. Kiwi leaves
# "ㅇㅇ그래가자" as "ㅇㅇ그래 가자" because bare jamo aren't words to it, and
# that glued form stops translator.ko_split_leading_abbrev from recognising the
# prefix at all. Splitting it here is safe — Korean never writes a standalone
# jamo flush against a syllable except in exactly this shorthand.
_JAMO_PREFIX = re.compile(r"^([ㄱ-ㅎㅏ-ㅣ]{1,6})(?=[가-힣])")

# Unbroken runs of Hangul, used to decide whether a line is actually run
# together or already fine.
_HANGUL_RUN = re.compile(r"[가-힣]+")


def needs_spacing(text, min_run=6):
    """Only re-space a line that is genuinely missing spaces.

    Kiwi re-spaces whatever it is given, and on text that was ALREADY correct
    it sometimes makes it worse: "맥콜도 가끔 먹으면 맛있잖음" came back as
    "… 맛있잖 음", splitting a verb ending off the stem. Since the whole point
    is to repair run-together chat, run it only where there is something to
    repair — an unbroken Hangul run too long to be one word, or a line with no
    spaces at all (which catches short ones like "gemi다만듬?" and "해석해줘").
    """
    runs = _HANGUL_RUN.findall(text or "")
    if not runs:
        return False
    if max(len(r) for r in runs) >= min_run:
        return True
    return " " not in (text or "").strip()


def _get_kiwi():
    global _kiwi, _unavailable
    if _kiwi is not None or _unavailable:
        return _kiwi
    try:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
    except Exception:
        # Missing wheel, or a model that failed to load. Not fatal: space()
        # becomes a pass-through and the app behaves as it did before.
        _unavailable = True
        return None
    return _kiwi


def add_words(words):
    """Teach Kiwi vocabulary it would otherwise split apart.

    Incremental on purpose: the nickname roster grows as people talk, and
    rebuilding the analyser for each new name would cost ~0.7s every time.
    """
    kiwi = _get_kiwi()
    if kiwi is None:
        return
    for w in words or ():
        w = (w or "").strip()
        # Kiwi only needs the Korean vocabulary; Latin nicknames are already
        # separated from Hangul by protect_names() in translator.py.
        if not w or w in _added or not _HANGUL.search(w):
            continue
        try:
            kiwi.add_user_word(w, "NNG")
            _added.add(w)
        except Exception:
            _added.add(w)   # don't retry a word Kiwi rejected


def space(text):
    """Insert missing spaces. Returns the input unchanged if that isn't possible.

    Already-spaced text is left essentially alone — Kiwi re-spaces the whole
    line, but on correctly spaced input that is a no-op.
    """
    if not text or not _HANGUL.search(text):
        return text
    # Judge the ORIGINAL line, before the jamo split below inserts a space of
    # its own — otherwise "ㅇㅇ그래가자" becomes "ㅇㅇ 그래가자", then looks
    # already-spaced, and "그래가자" never gets separated.
    broken = needs_spacing(text)
    text = _JAMO_PREFIX.sub(r"\1 ", text)
    if not broken:
        return text          # already spaced properly — don't let Kiwi touch it
    kiwi = _get_kiwi()
    if kiwi is None:
        return text
    try:
        out = kiwi.space(text)
    except Exception:
        return text
    # A spacer that returns nothing, or mangles the content away, is worse
    # than no spacer. Only the spaces should differ.
    if not out or out.replace(" ", "") != text.replace(" ", ""):
        return text
    return out


def available():
    """Whether spacing is actually active (for status/diagnostics)."""
    return _get_kiwi() is not None
