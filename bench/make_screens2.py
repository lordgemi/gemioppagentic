"""Multilingual chat screenshots (v2), rendered with Qt so complex scripts
(Thai, Arabic, Hindi) are shaped correctly -- Pillow here has no raqm.

40 screenshots (20 Twitch-dark, 20 SOOP-light), 8 lines each, from every
language in cases.py plus English chat. Font size 12-14 and a capture scale
of 0.85 / 1.0 / 1.25 vary per image, like real stream captures.

Writes bench/screens2/<id>.png and truth.json:
  {id: [[user, message, lang, y_top, y_bottom], ...]}   (pixel rows per line)

Runs offscreen (no window). usage: python bench/make_screens2.py
"""
import json
import os
import random
import re
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cases import CASES  # noqa: E402

from PySide6.QtCore import Qt, QRectF  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter  # noqa: E402

FAMILY = {"Japanese": "Yu Gothic UI", "Chinese": "Microsoft YaHei",
          "Traditional Chinese": "Microsoft JhengHei", "Korean": "Malgun Gothic",
          "Thai": "Leelawadee UI", "Hindi": "Nirmala UI"}
LATIN_NICKS = ["luquitas_ar", "MiggyBear", "Klipord", "nightowl_99", "xX_Sora_Xx",
               "pedrinhoBR", "taco_tuesday", "Hikari_jp", "danny_mx", "Zorvax", "coconut",
               "kimtaewon", "blond", "Syud0", "mochi_mochi", "Mathis_fr", "der_jonas",
               "minh_anh", "bayu_id", "jomar_ph", "somchai_th", "ahmed99", "vova_ru"]
CJK_NICKS = ["ひかり", "小明", "고양이짱", "阿杰"]
KO_NICKS = ["고양이짱", "치킨러버", "밤샘장인", "노을빛", "민트초코", "게임하는곰",
            "새벽감성", "뽀로로", "킹갓제너럴", "별빛소녀"]
ENGLISH = ["gg", "that was insane", "LETS GOOO", "what rank are you?",
           "first time here, love the stream", "lmao", "how long have you played?",
           "W streamer", "can you play ranked next?", "chat is wild today"]
TW_COLORS = ["#ff4a4a", "#1e90ff", "#00ff7f", "#daa520", "#ff69b4", "#9acd32",
             "#8a2be2", "#ff7f50", "#5f9ea0", "#d2691e"]


def pool():
    items = [(lang, text) for lang, text, _c, _m in CASES
             if not re.fullmatch(r"[ㄱ-ㅎㅏ-ㅣ]+", text)]
    items += [("Korean", t) for t in ["ㅋㅋㅋㅋ", "ㅇㅇ", "ㄱㄱ", "ㅠㅠ"]]
    items += [("English", t) for t in ENGLISH] * 2      # English is the common case
    return items


def qfont(lang, size, bold):
    f = QFont()
    fams = ["Segoe UI"]
    if lang in FAMILY:
        fams.insert(0 if lang in ("Japanese", "Chinese", "Traditional Chinese") else 1, FAMILY[lang])
    fams += ["Malgun Gothic", "Segoe UI Symbol"]
    f.setFamilies(fams)
    f.setPixelSize(size)
    f.setBold(bold)
    f.setHintingPreference(QFont.PreferFullHinting)
    return f


def render(style, lines, rnd, size):
    lh, pad, width = size + 9, 8, 400
    h = pad * 2 + lh * len(lines)
    img = QImage(width, h, QImage.Format_RGB32)
    dark = style == "twitch"
    img.fill(QColor("#18181b" if dark else "#ffffff"))
    fg = QColor("#efeff1" if dark else "#222222")
    p = QPainter(img)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    rows = []
    y = pad
    for user, msg, lang in lines:
        x = pad
        if dark and rnd.random() < 0.4:
            p.fillRect(x, y + 3, size, size, QColor(rnd.choice(TW_COLORS)))
            x += size + 4
        ufont = qfont(lang if re.search(r"[^\x00-\x7f]", user) else "English", size, dark)
        p.setFont(ufont)
        p.setPen(QColor(rnd.choice(TW_COLORS)) if dark else QColor("#7a7a7a"))
        p.drawText(QRectF(x, y, 300, lh), Qt.AlignLeft | Qt.AlignVCenter, user)
        x += QFontMetricsF(ufont).horizontalAdvance(user)
        if dark:
            p.setPen(fg)
            p.drawText(QRectF(x, y, 30, lh), Qt.AlignLeft | Qt.AlignVCenter, ": ")
            x += QFontMetricsF(ufont).horizontalAdvance(": ")
        else:
            x += 6
        mfont = qfont(lang, size, False)
        p.setFont(mfont)
        p.setPen(fg)
        p.drawText(QRectF(x, y, width - x, lh), Qt.AlignLeft | Qt.AlignVCenter, msg)
        x += QFontMetricsF(mfont).horizontalAdvance(msg)
        if dark and rnd.random() < 0.15:
            p.fillRect(int(x + 4), y + 1, lh - 2, lh - 2, QColor("#c9a227"))
        rows.append((y, y + lh))
        y += lh
    p.end()
    return img, rows


def main():
    QGuiApplication.instance() or QGuiApplication([])
    rnd = random.Random(11)
    items = pool()
    out = os.path.join(HERE, "screens2")
    os.makedirs(out, exist_ok=True)
    truth = {}
    for style in ("twitch", "soop"):
        for i in range(20):
            size = rnd.choice([12, 13, 13, 14])
            scale = rnd.choice([0.85, 1.0, 1.0, 1.25])
            lines = []
            by = {}
            for lg, t in items:
                by.setdefault(lg, []).append(t)
            others = [lg for lg in by if lg not in ("English", "Korean")]
            picked = []
            while len(picked) < 8:
                r = rnd.random()
                lg = "English" if r < 0.2 else "Korean" if r < 0.42 else rnd.choice(others)
                t = rnd.choice(by[lg])
                if (lg, t) not in picked:
                    picked.append((lg, t))
            for lang, msg in picked:
                if style == "soop" and rnd.random() < 0.6:
                    user = rnd.choice(KO_NICKS)
                elif rnd.random() < 0.08:
                    user = rnd.choice(CJK_NICKS)
                else:
                    user = rnd.choice(LATIN_NICKS)
                lines.append((user, msg, lang))
            img, rows = render(style, lines, rnd, size)
            if scale != 1.0:
                img = img.scaled(int(img.width() * scale), int(img.height() * scale),
                                 Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            sid = f"{style}_{i:02d}"
            img.save(os.path.join(out, sid + ".png"))
            truth[sid] = [[u, m, l, round(a * scale), round(b * scale)]
                          for (u, m, l), (a, b) in zip(lines, rows)]
    with open(os.path.join(out, "truth.json"), "w", encoding="utf-8") as f:
        json.dump(truth, f, ensure_ascii=False, indent=1)
    langs = {}
    for v in truth.values():
        for r in v:
            langs[r[2]] = langs.get(r[2], 0) + 1
    print(f"wrote {len(truth)} screenshots, {sum(langs.values())} lines:", dict(sorted(langs.items())))


if __name__ == "__main__":
    main()
