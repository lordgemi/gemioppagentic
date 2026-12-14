"""Render synthetic stream-chat screenshots with exact ground truth.

Two looks, both modelled on the real sites at 100% zoom:
  twitch - dark panel, coloured bold usernames, "name: message", ~13px text,
           a badge square before some names, emote squares inside some lines
  soop   - light panel, grey nickname then message, ~13px text, Korean nicks

Mixed-script lines are drawn run-by-run with the right font per script
(Pillow has no font fallback). Writes bench/screens/<id>.png and
bench/screens/truth.json -> {id: [[user, message], ...]}.
"""
import json
import os
import random
import re
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cases import CASES  # noqa: E402

F = "C:/Windows/Fonts/"
FONTS = {"latin": F + "segoeui.ttf", "latin_b": F + "segoeuib.ttf",
         "ko": F + "malgun.ttf", "ko_b": F + "malgunbd.ttf",
         "ja": F + "YuGothM.ttc", "ja_b": F + "YuGothB.ttc",
         "zh": F + "msyh.ttc", "zh_b": F + "msyhbd.ttc"}
_cache = {}


def font(kind, size):
    key = (kind, size)
    if key not in _cache:
        _cache[key] = ImageFont.truetype(FONTS[kind], size)
    return _cache[key]


def script(ch):
    o = ord(ch)
    if 0xAC00 <= o <= 0xD7A3 or 0x3130 <= o <= 0x318F or 0x1100 <= o <= 0x11FF:
        return "ko"
    if 0x3040 <= o <= 0x30FF:
        return "ja"
    if 0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF:
        return "cjk"
    return "latin"


def runs(text, cjk_hint):
    """Split into (font-kind, text) runs. Han chars use the line's language."""
    out = []
    for ch in text:
        s = script(ch)
        if s == "cjk":
            s = cjk_hint
        if out and out[-1][0] == s:
            out[-1][1] += ch
        else:
            out.append([s, ch])
    return out


def draw_text(d, x, y, text, size, fill, bold, cjk_hint):
    for kind, chunk in runs(text, cjk_hint):
        f = font(kind + ("_b" if bold else ""), size)
        d.text((x, y), chunk, font=f, fill=fill)
        x += d.textlength(chunk, font=f)
    return x


LATIN_NICKS = ["luquitas_ar", "MiggyBear", "Klipord", "nightowl_99", "xX_Sora_Xx",
               "pedrinhoBR", "taco_tuesday", "Hikari_jp", "danny_mx", "Zorvax",
               "coconut", "kimtaewon", "blond", "Syud0", "mochi_mochi"]
KO_NICKS = ["고양이짱", "치킨러버", "밤샘장인", "노을빛", "민트초코", "게임하는곰",
            "새벽감성", "뽀로로", "킹갓제너럴", "별빛소녀"]
ENGLISH = ["gg", "that was insane", "LETS GOOO", "what rank are you?",
           "first time here, love the stream", "lmao", "how long have you played?",
           "W streamer", "can you play ranked next?", "chat is wild today"]
TW_COLORS = ["#ff4a4a", "#1e90ff", "#00ff7f", "#daa520", "#ff69b4", "#9acd32",
             "#8a2be2", "#ff7f50", "#5f9ea0", "#d2691e"]
CJK_HINT = {"Japanese": "ja", "Chinese": "zh"}


def pool():
    items = [(lang, text) for lang, text, _c, _m in CASES
             if not re.fullmatch(r"[ㄱ-ㅎㅏ-ㅣ]+", text)]  # jamo-only: covered by Kiwi path
    items += [("Korean", t) for t in ["ㅋㅋㅋㅋ", "ㅇㅇ", "ㄱㄱ", "ㅠㅠ"]]
    items += [("English", t) for t in ENGLISH]
    return items


def render(style, lines, rnd):
    size = 13
    width, lh, pad = 340, 22, 8
    h = pad * 2 + lh * len(lines)
    if style == "twitch":
        bg, fg = "#18181b", "#efeff1"
    else:
        bg, fg = "#ffffff", "#222222"
    img = Image.new("RGB", (width, h), bg)
    d = ImageDraw.Draw(img)
    y = pad
    for user, msg, lang in lines:
        x = pad
        hint = CJK_HINT.get(lang, "zh")
        if style == "twitch":
            if rnd.random() < 0.4:  # badge
                d.rectangle([x, y + 4, x + 13, y + 17], fill=rnd.choice(TW_COLORS))
                x += 17
            x = draw_text(d, x, y, user, size, rnd.choice(TW_COLORS), True, hint)
            x = draw_text(d, x, y, ": ", size, fg, False, hint)
        else:
            x = draw_text(d, x, y, user, size, "#7a7a7a", False, "ko")
            x += 6
        x = draw_text(d, x, y, msg, size, fg, False, hint)
        if style == "twitch" and rnd.random() < 0.15:  # trailing emote image
            d.rectangle([x + 4, y + 2, x + 22, y + 20], fill="#c9a227")
        y += lh
    return img


def main():
    rnd = random.Random(7)
    items = pool()
    out_dir = os.path.join(HERE, "screens")
    os.makedirs(out_dir, exist_ok=True)
    truth = {}
    n = 0
    for style in ("twitch", "soop"):
        for i in range(12):
            picked = rnd.sample(items, 8)
            lines = []
            for lang, msg in picked:
                if style == "soop" and rnd.random() < 0.6:
                    user = rnd.choice(KO_NICKS)
                else:
                    user = rnd.choice(LATIN_NICKS)
                lines.append((user, msg, lang))
            img = render(style, lines, rnd)
            if i % 4 == 3:  # some captures are scaled/compressed like a stream
                img = img.resize((int(img.width * 0.85), int(img.height * 0.85)),
                                 Image.LANCZOS)
            sid = f"{style}_{i:02d}"
            img.save(os.path.join(out_dir, sid + ".png"))
            truth[sid] = [[u, m, lang] for u, m, lang in lines]
            n += 1
    with open(os.path.join(out_dir, "truth.json"), "w", encoding="utf-8") as f:
        json.dump(truth, f, ensure_ascii=False, indent=1)
    print(f"wrote {n} screenshots to {out_dir}")


if __name__ == "__main__":
    main()
