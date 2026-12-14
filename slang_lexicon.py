"""Seed lexicon of common live-stream chat slang, all languages.

Small models don't KNOW that 555 is Thai laughter or that 'helal olsun' means
'respect'. Looking it up is ~free and deterministic; the agent's learned
per-channel glossary grows on top of this. Entries: term -> (language, meaning).
Matching is whole-token / substring for CJK, case-insensitive for Latin.
"""
import re

LEXICON = {
    # laughter (every language has its own)
    "ㅋㅋ": ("Korean", "laughing (lol)"), "ㅎㅎ": ("Korean", "light laugh (hehe)"),
    "kkkk": ("Portuguese", "laughing (lol)"), "rsrs": ("Portuguese", "laughing (lol)"),
    "jaja": ("Spanish", "laughing (haha)"), "jsjs": ("Spanish", "laughing (haha)"),
    "555": ("Thai", "laughing (hahaha; 5 = 'ha' in Thai)"),
    "wkwk": ("Indonesian", "laughing (lol)"), "awokwok": ("Indonesian", "laughing (lol)"),
    "mdr": ("French", "lol (mort de rire)"), "ptdr": ("French", "lmao"),
    "www": ("Japanese", "laughing (lol)"), "草": ("Japanese", "lol (grass = laughing)"),
    "笑死": ("Chinese", "dying laughing (lol)"), "哈哈": ("Chinese", "haha"),
    "хаха": ("Russian", "haha"), "ахах": ("Russian", "haha"),
    "هههه": ("Arabic", "hahaha"), "xd": ("any", "laughing face"),
    # hype / praise
    "666": ("Chinese", "awesome / nice play"), "秀": ("Chinese", "flashy, skillful"),
    "稳了": ("Chinese", "it's in the bag / we got this"), "牛逼": ("Chinese", "awesome (crude)"),
    "厉害": ("Chinese", "so good / impressive"), "菜": ("Chinese", "bad / noob (lit. vegetable)"),
    "上手": ("Japanese", "skilled / good"), "ナイス": ("Japanese", "nice"),
    "強すぎ": ("Japanese", "too strong / OP"), "それな": ("Japanese", "exactly / right? / I know"),
    "おつ": ("Japanese", "thanks for the stream / good work"), "初見": ("Japanese", "first time here"),
    "crack": ("Spanish", "amazing person, a pro ('eres un crack' = you're amazing)"),
    "nmms": ("Spanish", "no way / wtf (Mexican, 'no mames')"), "q onda": ("Spanish", "what's up"),
    "tmj": ("Portuguese", "got your back / we're together"), "salve": ("Portuguese", "hi / shoutout"),
    "mano": ("Portuguese", "bro"),
    "helal olsun": ("Turkish", "well done / respect"), "kanka": ("Turkish", "bro"),
    "ehrenmann": ("German", "legend / real one (a person of honor)"), "digga": ("German", "dude / bro"),
    "изи": ("Russian", "easy (from English 'ez')"), "катка": ("Russian", "match / game round"),
    "кринж": ("Russian", "cringe"), "имба": ("Russian", "overpowered / OP"),
    "gà": ("Vietnamese", "noob / bad (lit. chicken)"), "đỉnh": ("Vietnamese", "awesome / top tier"),
    "kkk": ("Vietnamese/Portuguese", "laughing (lol)"),
    "mabar": ("Indonesian", "play together (main bareng)"), "bang": ("Indonesian", "bro (address)"),
    "jago": ("Indonesian", "skilled / good"),
    "lods": ("Tagalog", "idol / bro (from 'lodi' = idol)"), "lodi": ("Tagalog", "idol"),
    "pa-notice": ("Tagalog", "please notice me"), "kuya": ("Tagalog", "big bro (address)"),
    "galing": ("Tagalog", "skilled / so good"),
    "كفو": ("Arabic", "well done / legend"), "والله": ("Arabic", "I swear / for real"),
    "เก่ง": ("Thai", "skilled / good"),
    "bhai": ("Hindi", "bro"), "भाई": ("Hindi", "bro"),
    # Korean stream chat
    "킹받": ("Korean", "infuriating / so annoying"), "ㄹㅇ": ("Korean", "for real"),
    "ㅇㅇ": ("Korean", "yeah / yes"), "ㄱㄱ": ("Korean", "let's go"), "ㅠㅠ": ("Korean", "crying / sad"),
    "ㄴㄴ": ("Korean", "no no"), "방장": ("Korean", "the streamer (room owner)"),
    "별풍선": ("Korean", "star balloons (SOOP donation)"), "렉": ("Korean", "lag"),
    "딜": ("Korean", "damage (deal)"), "어그로": ("Korean", "aggro / attention-seeking"),
    # Twitch-wide English / emotes: never translate
    "gg": ("English", "good game (keep as is)"), "ez": ("English", "easy (keep as is)"),
    "kekw": ("emote", "laughing emote (keep as is)"), "lul": ("emote", "laughing emote (keep)"),
    "pog": ("emote", "hype/amazed (keep as is)"), "poggers": ("emote", "hype/amazed (keep as is)"),
    "w streamer": ("English", "the streamer is great (W = win; keep as is)"),
    "lmao": ("English", "laughing (keep)"), "copium": ("emote", "coping (keep)"),
}

_LATIN = re.compile(r"^[\w\s'.-]+$", re.ASCII)


def lookup(text, extra=None):
    """Entries whose term occurs in `text`. Latin terms must match whole words;
    CJK/Hangul/Thai/Arabic terms match as substrings. Repeated-character
    laughs (55555, wkwkwk, kkkkkk) match their short form."""
    low = text.lower()
    squashed = re.sub(r"(.{1,3}?)\1{2,}", r"\1\1\1", low)   # 55555555 -> 555, kkkkkk -> kkk
    hits = []
    items = list(LEXICON.items()) + list((extra or {}).items())
    for term, (lang, meaning) in items:
        t = term.lower()
        if _LATIN.match(t):
            pat = rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])"
            if re.search(pat, low) or re.search(pat, squashed) or \
               (t in ("wkwk", "jaja", "jsjs", "rsrs") and t in low):
                hits.append((term, lang, meaning))
        elif t in low or t in squashed:
            hits.append((term, lang, meaning))
    return hits


def whole_line(text, extra=None):
    """If the line is ONLY known slang (e.g. '55555555', 'wkwkwk', '草', 'mdr'),
    return its English meaning directly: no translator or agent needed."""
    hits = lookup(text, extra)
    if not hits:
        return None
    rest = text.lower()
    for term, _l, _m in sorted(hits, key=lambda h: -len(h[0])):
        rest = rest.replace(term.lower(), " ")
    rest = re.sub(r"(.)\1+", r"\1", rest)                 # leftover repeats of the laugh
    for term, _l, _m in hits:
        for ch in set(term.lower()):
            rest = rest.replace(ch, " ")
    if re.sub(r"[\s!?.~,]+", "", rest):
        return None
    if any("keep" in m for _t, _l, m in hits) and all(
            "keep" in m or "laugh" in m for _t, _l, m in hits):
        return text                                        # gg / KEKW: leave as is
    # Several terms ('ههههه والله'): say each meaning, in the order written.
    low = text.lower()
    order = sorted(hits, key=lambda h: low.find(h[0].lower()) if h[0].lower() in low else 99)
    parts = []
    for _t, _l, m in order:
        if "keep" in m:
            continue
        short = "lol" if ("laugh" in m or m.startswith("haha")) else m.split(" (")[0].split(" / ")[0]
        if short not in parts:
            parts.append(short)
    return ", ".join(parts)
