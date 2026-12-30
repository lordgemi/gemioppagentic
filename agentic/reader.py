"""Vision reader: a small VLM reads each new chat line (bake-off winner:
qwen3.5:4b on a 2x-zoomed, right-trimmed line crop, 95% on 19 languages,
~0.35 s per line, two lines in parallel)."""
import concurrent.futures as cf
import re

from PIL import Image

from . import ollama

PROMPT = "Transcribe the chat text in this image exactly. Output only the text."
_NAME = re.compile(r"^([^:：\s][^:：]{0,40}?)\s*[:：]\s*(.*)$")
_URLISH = re.compile(r"(https?|www)$|[»«]", re.I)
_TIME = re.compile(r"^\d{1,2}:\d{2}(\s*[AaPp][Mm])?\s+")         # "4:25 name: ..."
# A short badge read as text in front of the real name: "Vi: name: text".
_BADGE_PREFIX = re.compile(r"^[A-Za-z0-9]{1,3}\s*[:：]\s*(?=[\w.\-]{3,30}\s*[:：])")
# What a model writes for a picture: [image], (emote), <emoji>, or just "name:".
_PICTURE_ONLY = re.compile(r"[\[(<]?\s*(image|emote|emoji|picture|gif|sticker|img)s?\s*[\])>]?"
                           r"|[\w.\-]{3,30}\s*[:：]", re.I)
_CLOCK = re.compile(r"\d{1,2}:\d{2}(:\d{2})?(\s*[AaPp][Mm])?")
_MENTION_START = re.compile(r"^@\S+\s*[:：]")
_QUOTE = re.compile(r"^(quote|quoted|reply preview)\s*:", re.I)
_REPLY = re.compile(r"^(repl\w* to|reply to|in reply to|antwort an|respondiendo a|"
                    r"respondendo a|en réponse à|risposta a|답장|返信|回复|回覆)", re.I)
_CUT_MENTION = re.compile(r"@\S+\s*[:：].*(\.\.\.|…)\s*$")


def _looks_quoted(text):
    """Text evidence that a line quotes another message: a reply phrase,
    or an @name: followed by text that was cut off with '...'."""
    return bool(_REPLY.match(text) or _CUT_MENTION.search(text))


REGION_PROMPT = (
    "This is a live-stream chat (any site: Twitch, YouTube, Kick, SOOP...). Transcribe "
    "every chat message exactly, without translating, top to bottom, ONE ROW PER MESSAGE "
    "(a message may wrap over several screen lines: join them), as:\n"
    "username | colour | message\n"
    "- username: exactly as written. Badges and icons before it are not part of it, even "
    "badges with letters (VI, MOD, VIP). Ignore timestamps.\n"
    "- colour: the username's text colour in one word (red, orange, yellow, green, teal, "
    "blue, purple, pink, white, grey).\n"
    "- Keep @mentions and links.\n"
    "- A line that only quotes an earlier message (a reply preview like 'Replying to @x: "
    "...') is not a message: write it as QUOTE | - | <text>.\n"
    "- A message that is only an emote/picture: message [emote].\n"
    "- If the first line has no username (its start is above the image): ? | - | <text>.\n"
    "- System notices without a username: SYSTEM | - | <text>.\n"
    "Output only these rows.")
# For a box over a game or video. It may well have no text in it at all, and
# asked for "every chat message" the model then invents some (with the "@x" and
# "?" of the instructions above): these say so, and leave both out.
PICTURE_PROMPT = (
    "This is a small part of a game or video screen. Chat may be written over the "
    "picture, or there may be no text at all.\n"
    "Transcribe each chat line exactly, without translating, top to bottom, ONE ROW PER "
    "LINE, as:\n"
    "username | colour | message\n"
    "- username: exactly as written, without the colon after it.\n"
    "- colour: the username's text colour in one word.\n"
    "- A line without a username (a notice): SYSTEM | - | <text>.\n"
    "- If there is no readable text in the image, output only: NONE\n"
    "Write only text you can see. Output only these rows.")
COLOURS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "white", "grey")


def _clean_name(name):
    """'luisgfee:' -> 'luisgfee'; 'Vi melicv_' (a letter badge read as part
    of the name) -> 'melicv_'."""
    name = name.strip().rstrip(":：").strip()
    # Badges the model wrote out in front of the name: letters (VI, MOD) or
    # emoji. Drop short leading tokens while a plausible name remains.
    while " " in name:
        first, rest = name.split(None, 1)
        if (re.fullmatch(r"[A-Za-z0-9]{1,3}", first) or not re.search(r"\w", first)) \
                and re.search(r"\w{2}", rest):
            name = rest
        else:
            break
    return name


# The game's own line, which the model likes to hang on the message above it.
_GAME_NOTICE = re.compile(r"\s*(\S+ has (?:joined|left) the (?:game|room|match|server)\b[.!]?)\s*", re.I)


def _split_notices(messages):
    """'Ana: gg Nuts has joined the game.' -> Ana's 'gg' and the notice."""
    out = []
    for m in messages:
        parts = [p.strip() for p in _GAME_NOTICE.split(m["text"])]
        if sum(bool(p) for p in parts) < 2:
            out.append(m)
            continue
        for i, p in enumerate(parts):           # odd ones are the notices
            if p:
                out.append({"name": None, "colour": None, "text": p, "kind": "system"} if i % 2
                           else dict(m, text=p))
    return out


def parse_region(text, apart=False):
    """The model's 'username | colour | message' rows -> messages:
    [{"name": str|None, "colour": word|None, "text": str, "kind": "msg"|"cut"|"system"}]
    'name: message' rows (format drift) are accepted too. Reply quotes are
    dropped only when the model labels them QUOTE *and* the text reads as a
    quote, or the text has a reply phrase *and* an @mention.
    apart: nameless rows are messages of their own (the names couldn't be told
    from the text), not pieces of one message cut off at the top."""
    out = []
    for raw in text.splitlines():
        row = raw.strip(" `*-\u2022")
        if not row or (apart and row.strip(" .|?-") == "NONE"):
            continue                              # NONE: the model's "nothing written here"
        parts = [p.strip() for p in row.split("|")]
        if len(parts) >= 3:
            name, colour, body = parts[0], parts[1].lower(), "|".join(parts[2:]).strip()
        elif len(parts) == 2:
            name, colour, body = parts[0], "", parts[1]
        else:
            m = _NAME.match(row)
            if m and not m.group(2).startswith("//") and not _URLISH.search(m.group(1)):
                name, colour, body = m.group(1), "", m.group(2)
            elif out and out[-1]["kind"] in ("msg", "cut"):
                out[-1]["text"] += " " + row          # a wrapped line on its own row
                continue
            else:
                name, colour, body = "?", "", row
        name, body = _clean_name(_TIME.sub("", name)), _TIME.sub("", body).strip()
        if _CLOCK.fullmatch(name) or not re.search(r"\w", name):
            name = ""                             # a timestamp or icons in the name column
        if name in ("?", "") and body:
            # The model sometimes leaves the name column empty and writes
            # "name: message" in the message column.
            m = _NAME.match(body)
            cand = _clean_name(m.group(1)) if m else ""
            if m and m.group(2).strip() and cand and " " not in cand \
                    and not m.group(2).startswith("//"):
                name, body = cand, m.group(2).strip()
        body = body.lstrip(": ") or body
        head, colon, rest = body.partition(":")
        if colon and rest.strip() and _clean_name(head.strip()).lower() == name.lower() != "":
            body = rest.strip()                   # "Ana | Ana : hello": the name was written twice
        colour = colour if colour in COLOURS else None
        upper = name.upper()
        if upper == "SYSTEM" and _MENTION_START.match(body):
            continue                              # labelled SYSTEM AND opens with "@name:": a reply quote
        if upper == "QUOTE" or (_REPLY.match(name) and "@" in name) or \
                (_REPLY.match(body) and "@" in body):
            if upper != "QUOTE" or _looks_quoted(body):
                continue
            name = "SYSTEM"                       # labelled QUOTE but reads like a message
        if name in ("?", ""):
            if not apart and out and out[-1]["kind"] == "cut":
                out[-1]["text"] += " " + body     # nameless rows in a row: one cut-off message
            else:
                out.append({"name": None, "colour": None, "text": body, "kind": "cut"})
        elif upper == "SYSTEM":
            out.append({"name": None, "colour": None, "text": body, "kind": "system"})
        else:
            out.append({"name": name, "colour": colour, "text": body, "kind": "msg"})
    if apart:
        out = _split_notices(out)
    return [m for m in out if re.search(r"\w", m["text"])          # emoji/emote-only: nothing to translate
            and not _PICTURE_ONLY.fullmatch(m["text"].strip())]


class VisionReader:
    def __init__(self, model, url=ollama.URL, parallel=2, zoom=2):
        self.model, self.url, self.zoom = model, url, zoom
        self.pool = cf.ThreadPoolExecutor(max_workers=max(1, parallel))

    def read(self, crop, zoom=None):
        """-> (text, confidence 0-1 = lowest token probability, seconds)"""
        z = zoom or self.zoom
        if z != 1:
            crop = crop.resize((int(crop.width * z), int(crop.height * z)), Image.LANCZOS)
        msg, info = ollama.chat(self.model, [{"role": "user", "content": PROMPT,
                                              "images": [ollama.png_b64(crop)]}],
                                num_predict=80, logprobs=True, url=self.url)
        text = " ".join(l.strip(" `") for l in (msg.get("content") or "").splitlines()
                        if l.strip(" `"))
        return text, (info["min_prob"] if info["min_prob"] is not None else 0.0), info["seconds"]

    def read_region(self, crop, n_lines, on_message=None, zoom=None, apart=False):
        """Everything new in the chat in one call -> (messages, seconds).

        Streamed: on_message(index, message) fires as soon as a message is
        complete (the next row has started, or the reply ended), so the first
        message is translated while the model is still reading the rest."""
        z = zoom or self.zoom
        img = crop
        if z != 1:
            img = img.resize((int(img.width * z), int(img.height * z)), Image.LANCZOS)
        rows, final = [], []          # final: the message objects handed out, kept as is

        def on_line(line):
            rows.append(line)
            found = parse_region("\n".join(rows), apart)
            while len(final) < len(found) - 1:                 # all but the last are final
                final.append(found[len(final)])
                if on_message:
                    on_message(len(final) - 1, final[-1])

        text, seconds = ollama.chat_lines(
            self.model, [{"role": "user", "content": PICTURE_PROMPT if apart else REGION_PROMPT,
                          "images": [ollama.png_b64(img)]}],
            on_line, num_predict=60 + 45 * n_lines, url=self.url)
        found = parse_region(text, apart)
        while len(final) < len(found):
            final.append(found[len(final)])
            if on_message:
                on_message(len(final) - 1, final[-1])
        return final, seconds

    def read_many(self, crops):
        """Read several lines at once (Ollama serves them in parallel)."""
        return list(self.pool.map(self.read, crops))


class PaddleSecondOpinion:
    """Optional 16 ms second reader (PaddleOCR Korean model, CPU). It never
    replaces the vision read; a disagreement only becomes a warning sign."""

    def __init__(self):
        self._ocr = None

    def read(self, crop):
        try:
            import numpy as np
            import languages
            import ocr
            if self._ocr is None:
                self._ocr = ocr._get_ocr(languages.DEFAULT)
            big = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
            res = list(self._ocr.predict(np.array(big.convert("RGB"))))[0]
            pairs = sorted(zip(res["rec_boxes"], res["rec_texts"], res["rec_scores"]),
                           key=lambda p: float(p[0][0]))
            text = " ".join(t for _b, t, _s in pairs if t.strip())
            score = min([float(s) for _b, t, s in pairs if t.strip()] or [0.0])
            return text, score
        except Exception:
            return "", 0.0
