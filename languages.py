"""Source languages the overlay can read off the screen.

Each entry ties together the four things that have to AGREE for a language to
work end to end:

  ocr_lang   PaddleOCR's language code — this is what selects the recognition
             model, and a wrong one silently reads gibberish rather than
             failing.
  rec_model  that recognition model's name, pinned explicitly. ocr.py explains
             why both model names always travel together.
  name       what the translator is told the source language is.
  script     characters the language actually uses. A captured line containing
             none of them is skipped — it needs no translating. This used to
             be a hardcoded Hangul regex in main.py, which silently dropped
             EVERY line for any non-Korean source.

Before the dropdown these lived in three unrelated free-text settings that
could disagree with each other (SOURCE_LANG was editable but OCR_LANG wasn't
even persisted, so changing the language changed the prompt and left the OCR
still reading Korean). Selecting an entry here sets all of them at once.

Korean is the only language whose weights ship inside the app; the rest are
downloaded by PaddleOCR the first time they're selected, which needs a working
connection to Baidu's model host (see ocr.py).
"""

import re

# Latin-script languages all share one recognition model, so adding another
# European language is just another row here — no new download.
_LATIN = r"A-Za-zÀ-ɏ"

# (display name, ocr_lang, rec_model, translator name, script regex)
_TABLE = [
    ("Korean",               "korean",      "korean_PP-OCRv5_mobile_rec",
     "Korean",              r"[가-힣ᄀ-ᇿ㄰-㆏]"),
    ("Japanese",             "japan",       "PP-OCRv5_server_rec",
     "Japanese",            r"[぀-ヿ一-鿿]"),
    ("Chinese (Simplified)", "ch",          "PP-OCRv5_server_rec",
     "Chinese",             r"[一-鿿㐀-䶿]"),
    ("Chinese (Traditional)","chinese_cht", "PP-OCRv5_server_rec",
     "Traditional Chinese", r"[一-鿿㐀-䶿]"),
    ("English",              "en",          "en_PP-OCRv5_mobile_rec",
     "English",             r"[A-Za-z]"),
    ("Russian",              "ru",          "eslav_PP-OCRv5_mobile_rec",
     "Russian",             r"[Ѐ-ӿ]"),
    ("Spanish",              "es",          "latin_PP-OCRv5_mobile_rec",
     "Spanish",             f"[{_LATIN}]"),
    ("Portuguese",           "pt",          "latin_PP-OCRv5_mobile_rec",
     "Portuguese",          f"[{_LATIN}]"),
    ("French",               "fr",          "latin_PP-OCRv5_mobile_rec",
     "French",              f"[{_LATIN}]"),
    ("German",               "de",          "latin_PP-OCRv5_mobile_rec",
     "German",              f"[{_LATIN}]"),
    ("Italian",              "it",          "latin_PP-OCRv5_mobile_rec",
     "Italian",             f"[{_LATIN}]"),
    ("Vietnamese",           "vi",          "latin_PP-OCRv5_mobile_rec",
     "Vietnamese",          f"[{_LATIN}]"),
    ("Indonesian",           "id",          "latin_PP-OCRv5_mobile_rec",
     "Indonesian",          f"[{_LATIN}]"),
    ("Turkish",              "tr",          "latin_PP-OCRv5_mobile_rec",
     "Turkish",             f"[{_LATIN}]"),
    ("Polish",               "pl",          "latin_PP-OCRv5_mobile_rec",
     "Polish",              f"[{_LATIN}]"),
    ("Thai",                 "th",          "th_PP-OCRv5_mobile_rec",
     "Thai",                r"[฀-๿]"),
    ("Arabic",               "ar",          "arabic_PP-OCRv5_mobile_rec",
     "Arabic",              r"[؀-ۿݐ-ݿ]"),
]

# The detector is language-independent — one model reads boxes for every script.
DET_MODEL = "PP-OCRv5_mobile_det"


class Language:
    __slots__ = ("display", "ocr_lang", "rec_model", "name", "script")

    def __init__(self, display, ocr_lang, rec_model, name, script):
        self.display = display
        self.ocr_lang = ocr_lang
        self.rec_model = rec_model
        self.name = name
        self.script = re.compile(script)

    def has_text(self, s):
        """Does this line contain any characters of this language's script?"""
        return bool(self.script.search(s or ""))

    def worth_translating(self, s, min_ratio=0.25, min_chars=3):
        """Is there enough of this language here to be worth translating?

        `has_text` fires on a SINGLE character, which is too weak in practice:
        OCR misreads a glyph in an English line as one stray Hangul syllable,
        the line goes to the model anyway, and the model — given something it
        cannot translate — invents. Real capture: an English job title
        "Senior SAP ABAP / Forms Developer" came back as "Can you give me the
        Senior SAP ABAP / Forms Developer role?", a sentence nobody wrote.

        So require either a real proportion of the line (letters only; digits,
        spaces and punctuation are script-neutral and would skew it) or a few
        source characters outright, so a genuine Korean phrase inside a mostly
        Latin line still gets through.
        """
        text = s or ""
        script_chars = len(self.script.findall(text))
        if script_chars >= min_chars:
            return True
        letters = sum(1 for c in text if c.isalpha())
        if not letters:
            return False
        return (script_chars / letters) >= min_ratio

    @property
    def script_differs_from_english(self):
        """True when source script and English don't overlap.

        Used to decide whether "source characters survived into the English
        output" is evidence the model echoed instead of translating. For
        Korean it is; for French it's meaningless, since correct English
        output is made of the very same letters — without this guard every
        Latin-script line would be logged as a failed translation.
        """
        return not self.has_text("the quick brown fox")


ALL = [Language(*row) for row in _TABLE]
DISPLAY_NAMES = [l.display for l in ALL]
DEFAULT = ALL[0]                       # Korean — what the app is built around

_BY_NAME = {l.name.lower(): l for l in ALL}
_BY_DISPLAY = {l.display.lower(): l for l in ALL}
_BY_CODE = {l.ocr_lang.lower(): l for l in ALL}


def resolve(value):
    """Find a language from a display name, translator name, or OCR code.

    Tolerant on purpose: SOURCE_LANG in an existing settings.json was free
    text, so an upgraded install can arrive here with anything in it. An
    unknown value falls back to Korean rather than leaving OCR unconfigured.
    """
    key = str(value or "").strip().lower()
    return (_BY_DISPLAY.get(key) or _BY_NAME.get(key)
            or _BY_CODE.get(key) or DEFAULT)
