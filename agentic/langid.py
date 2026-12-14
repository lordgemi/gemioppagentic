"""Which language is a chat message in? Script first (exact), then lingua for
Latin-script text, then the viewer's history for lines too short to tell."""
import re

_SCRIPTS = [
    (re.compile(r"[가-힣ㄱ-ㆎ]"), "Korean"),
    (re.compile(r"[぀-ヿ]"), "Japanese"),
    (re.compile(r"[一-鿿]"), "Chinese"),
    (re.compile(r"[฀-๿]"), "Thai"),
    (re.compile(r"[؀-ۿ]"), "Arabic"),
    (re.compile(r"[Ѐ-ӿ]"), "Russian"),
    (re.compile(r"[ऀ-ॿ]"), "Hindi"),
]
_TRAD = set("實這個們來說會對時為過還發點樣東開關車長門問聽見親學體當")
_LATIN = ["English", "Spanish", "Portuguese", "French", "German", "Italian", "Polish",
          "Turkish", "Vietnamese", "Indonesian", "Tagalog", "Dutch", "Malay"]
_EN_CHAT = set("""gg ez lol lmao lmfao omg wtf pog poggers kekw lul w l ty thx np gl hf
brb afk wp nice good great insane chat stream streamer bro dude yo hi hey hello lets
go what why how is are you the a i this that was it so ok okay yes no yeah nah
""".split())

_detector = None


def _lingua():
    global _detector
    if _detector is None:
        try:
            from lingua import Language, LanguageDetectorBuilder
            langs = [getattr(Language, n.upper()) for n in _LATIN]
            _detector = LanguageDetectorBuilder.from_languages(*langs).build()
        except Exception:
            _detector = False
    return _detector or None


def detect(text, history=None):
    """-> (language name, confident: bool)"""
    for rx, name in _SCRIPTS:
        if rx.search(text):
            if name == "Chinese":
                if re.search(r"[぀-ヿ]", text):
                    return "Japanese", True
                if any(c in _TRAD for c in text):
                    return "Traditional Chinese", True
            return name, True
    words = re.findall(r"[^\W\d_]+", text.lower())
    if not words:
        return "unknown", False
    if all(w in _EN_CHAT for w in words):
        return "English", len(words) >= 2
    det = _lingua()
    if det is not None:
        vals = det.compute_language_confidence_values(text)
        if vals:
            top = vals[0]
            name = top.language.name.title()
            sure = top.value > 0.6 and len(text) >= 8
            if not sure and history:
                return history, False
            return name, sure
    return (history or "unknown"), False
