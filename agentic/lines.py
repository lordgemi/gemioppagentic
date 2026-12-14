"""Split a captured chat box into text lines and tell which ones are new.

No OCR here: a line is a band of rows that contain ink. A chat line that only
scrolled keeps exactly the same pixels, so a hash of its (trimmed, quantised)
pixels says "already read" without calling any model.
"""
import collections
import hashlib

import numpy as np

INK = 60            # summed RGB difference from the background that counts as ink


def _ink_mask(arr):
    h, w, _ = arr.shape
    border = np.concatenate([arr[0], arr[-1], arr[:, 0], arr[:, -1]]).reshape(-1, 3)
    vals, counts = np.unique(border // 8, axis=0, return_counts=True)
    bg = vals[counts.argmax()] * 8 + 4
    return np.abs(arr.astype(int) - bg).sum(axis=2) > INK


def _blobs(mask, min_gap=3):
    """Word/picture blobs on one line: [(x0, x1, top, height)], split by
    at least min_gap empty columns."""
    cols = mask.any(axis=0)
    out, x = [], 0
    while x < len(cols):
        if not cols[x]:
            x += 1
            continue
        x0, gap = x, 0
        while x < len(cols) and gap < min_gap:
            gap = 0 if cols[x] else gap + 1
            x += 1
        x1 = x - gap
        rows = np.nonzero(mask[:, x0:x1].any(axis=1))[0]
        out.append((x0, x1, int(rows.min()), int(rows.max() - rows.min() + 1)))
    return out


def _pictures(mask):
    """Blobs that are pictures (badges, emotes, animated GIFs), not words:
    clearly taller than the line's words. Measured on Twitch: words 11-14 px,
    badges 17-18, emotes 25+."""
    blobs = _blobs(mask)
    if not blobs:
        return []
    hs = sorted(b[3] for b in blobs)
    word_h = hs[len(hs) // 2] if len(blobs) > 2 else min(hs)
    return [b for b in blobs if b[3] >= 1.3 * word_h and (b[1] - b[0]) >= 0.6 * b[3]]


def _colored(px):
    """Mostly coloured (a username), not white/grey text? ClearType fringes
    are coloured even on white text, so only the letters' bright core counts."""
    if len(px) < 8:
        return False
    mx = px.max(axis=1)
    med = np.median(px[mx >= np.percentile(mx, 60)], axis=0)
    # Measured: white words 0.07-0.15, usernames 0.38-0.85, links ~0.45.
    return (med.max() - med.min()) / max(med.max(), 1) >= 0.3


def find_bands(img, min_h=6):
    """[(top, bottom)] pixel rows of each text line, top to bottom.

    A row only counts as ink when more than ~1% of it is ink: a descender or
    a badge edge touching the next line no longer glues two lines together."""
    arr = np.asarray(img.convert("RGB"))
    cnt = _ink_mask(arr).sum(axis=1)
    rows = cnt > max(2, 0.01 * arr.shape[1])
    bands, start = [], None
    for y, ink in enumerate(rows):
        if ink and start is None:
            start = y
        elif not ink and start is not None:
            if y - start >= min_h:
                bands.append((start, y))
            start = None
    if start is not None and len(rows) - start >= min_h:
        bands.append((start, len(rows)))
    # Still-tall bands are lines touching (emote images): split at the row
    # with the least ink near the middle.
    out = []
    typical = sorted(b - a for a, b in bands)[len(bands) // 2] if bands else 0
    for a, b in bands:
        if typical and b - a > 2.2 * typical:
            lo, hi = a + typical // 2, b - typical // 2
            mid = lo + int(np.argmin(cnt[lo:hi])) if hi > lo else a + (b - a) // 2
            out += [(a, mid), (mid, b)]
        else:
            out.append((a, b))
    return out


def name_color(img, band, with_width=False):
    """The username's colour on the line where a message starts, as
    '#rrggbb', or None for white/grey names. The name is the first coloured
    word on the line; pictures (badges, emotes: taller than the words) and a
    white timestamp before it are passed over."""
    a, b = band
    arr = np.asarray(img.crop((0, a, img.width, b)).convert("RGB")).astype(int)
    ink = _ink_mask(arr)
    blobs = _blobs(ink)
    hs = sorted(x[3] for x in blobs) or [1]
    word_h = hs[len(hs) // 2]
    # Badges/emotes are taller than the letters, column by column (even when
    # a badge touches the name). Drop those columns; what is left are words.
    rows = np.arange(ink.shape[0])[:, None]
    top = np.where(ink, rows, ink.shape[0]).min(axis=0)
    bot = np.where(ink, rows, -1).max(axis=0)
    text_col = ink.any(axis=0) & ((bot - top + 1) <= 1.15 * word_h)
    words, x = [], 0
    while x < len(text_col) and len(words) < 8:
        if not text_col[x]:
            x += 1
            continue
        x0, gap = x, 0
        while x < len(text_col) and gap < 3:
            gap = 0 if text_col[x] else gap + 1
            x += 1
        x1 = x - gap
        span = np.nonzero(ink[:, x0:x1].any(axis=1))[0]
        tall = (span.max() - span.min() + 1) if len(span) else 0
        # Text only: as tall as letters (a divider rule is a pixel or two)
        # and wider than a square badge.
        if x1 - x0 >= 1.6 * word_h and tall >= 0.6 * word_h:
            words.append((x0, x1))
    # "name: message": the name is the coloured text right BEFORE the first
    # white word of the message. Badges sit further left, a white timestamp
    # may come first. So: skip leading white words, then take the last
    # coloured word before white text resumes.
    name, width = None, 0
    for x0, x1 in words:
        if x0 > arr.shape[1] // 2:
            break                                # a name starts a line, not its right half
        px = arr[:, x0:x1][ink[:, x0:x1]]
        if _colored(px):
            # A badge touching the name merges into one blob; the badge is on
            # the left, the name ends at the colon: sample the right half.
            mid = x0 + (x1 - x0) // 2
            right = arr[:, mid:x1][ink[:, mid:x1]]
            name = right if _colored(right) else px
            width = x1 - x0
        elif name is not None:
            break                                # white text after the name: done
    if name is None:
        return (None, 0) if with_width else None
    mx = name.max(axis=1)
    core = name[mx >= np.percentile(mx, 60)]
    sat = (core.max(axis=1) - core.min(axis=1)) / np.maximum(core.max(axis=1), 1)
    q = (core[sat > 0.3] // 16) * 16 + 8 if (sat > 0.3).any() else (core // 16) * 16 + 8
    vals, counts = np.unique(q, axis=0, return_counts=True)
    r, g, bb = (int(v) for v in vals[counts.argmax()])
    lift = max(0, 150 - max(r, g, bb))           # keep dark colours readable on the overlay
    r, g, bb = (min(255, v + lift) for v in (r, g, bb))
    hexc = f"#{r:02x}{g:02x}{bb:02x}"
    return (hexc, width) if with_width else hexc


_HUES = {"red": (345, 15), "orange": (15, 45), "yellow": (45, 70), "green": (70, 165),
         "teal": (165, 195), "blue": (195, 250), "purple": (250, 290), "pink": (290, 345)}


def _hue(hex_colour):
    import colorsys
    r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hsv(r, g, b)[0] * 360


def _hue_distance(hex_colour, word):
    """Degrees between a sampled colour and the colour range a word names."""
    lo, hi = _HUES[word]
    h = _hue(hex_colour)
    inside = lo <= h <= hi if lo < hi else (h >= lo or h <= hi)
    if inside:
        return 0.0
    return min(min(abs(h - x), 360 - abs(h - x)) for x in (lo, hi))


def assign_colours(img, bands, messages, known=None, vote=False):
    """Each message's exact name colour, from the pixels.

    Messages come in chat order and so do the lines that carry a name
    colour, so the two sequences are ALIGNED (best total fit, like aligning
    two strings): a message may match a line whose hue is near the colour
    word the model gave; lines can be skipped (links, dividers) and so can
    messages. One bad guess therefore can't shift every colour after it.
    Then each user gets one colour: their most common one in this read, or
    the one remembered from earlier (`known`: user -> '#rrggbb')."""
    known = known if known is not None else {}
    sampled = [name_color(img, band, with_width=True) for band in bands]
    lines_c = [c for c, _w in sampled if c]
    widths = [w for c, w in sampled if c]
    msgs = [m for m in messages if m.get("kind") == "msg"]
    # Pixels per character of a name on this screen: a name's width grows
    # with its length, which tells "xnodensack" (10) from "puregesundheit"
    # (14) with no help from colour words. Estimated from all pairings.
    import math
    lens = [max(1, len(m.get("name") or "")) for m in msgs]
    ratios = sorted(w / l for w in widths for l in lens) or [1.0]
    per_char = ratios[len(ratios) // 2]
    for m in messages:
        m["hex"] = None
    n, k = len(msgs), len(lines_c)
    NEG = float("-inf")

    def score(i, j):
        # Coloured name lines and messages are both in chat order; the
        # model's colour word only breaks ties (models call gold "white" or
        # purple "grey"): near hue = strong match, no/neutral word = weak
        # match, a clearly different named hue = don't.
        # Order decides: every pairing scores well, so the alignment matches
        # as many messages to coloured lines as it can, in order. The model's
        # colour word (often wrong: it reads badges, calls gold "white") only
        # nudges which message is left out when there are fewer coloured lines
        # than messages (white names).
        # Two independent checks: the name's width must fit its length, and
        # the model's colour word (unreliable) nudges. A clear width misfit
        # (another user's line) is refused.
        off = abs(math.log(max(1, widths[j]) / (per_char * lens[i])))
        fit = 50 if off < 0.15 else 25 if off < 0.3 else 5 if off < 0.45 else -60
        w = msgs[i].get("colour")
        hue = 15 if w not in _HUES else 30 - 0.3 * _hue_distance(lines_c[j], w)
        return fit + hue

    best = [[0.0] * (k + 1) for _ in range(n + 1)]
    move = [[None] * (k + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(k + 1):
            if i == 0 and j == 0:
                continue
            opts = []
            if i and j:
                sc = score(i - 1, j - 1)
                if sc > 0:
                    opts.append((best[i - 1][j - 1] + sc, "m"))
            if i:
                opts.append((best[i - 1][j], "skip_msg"))
            if j:
                opts.append((best[i][j - 1], "skip_line"))
            best[i][j], move[i][j] = max(opts)
    i, j = n, k
    while i or j:
        mv = move[i][j]
        if mv == "m":
            msgs[i - 1]["hex"] = lines_c[j - 1]
            i, j = i - 1, j - 1
        elif mv == "skip_msg":
            i -= 1
        else:
            j -= 1
    by_user = {}
    for m in msgs:
        if m["hex"]:
            by_user.setdefault(m["name"], []).append(m["hex"])
    # One colour per user: a vote over the session's reads, so one misaligned
    # read can't stick (known: user -> {'#rrggbb': votes}). Votes are cast
    # once per read (vote=True, on the finished read); while a read is still
    # streaming, a user's established colour wins over this read's guess.
    if vote:
        for name, hexes in by_user.items():
            votes = known.setdefault(name, {})
            for h in hexes:
                votes[h] = votes.get(h, 0) + 1
    for m in msgs:
        votes = known.get(m["name"])
        if votes:
            m["hex"] = max(votes, key=votes.get)
        elif by_user.get(m["name"]):
            got = by_user[m["name"]]
            m["hex"] = max(set(got), key=got.count)
    return messages


def crop_line(img, band, pad=2):
    """The line, padded, with the empty right side trimmed (fewer image tokens)."""
    a, b = band
    c = img.crop((0, max(0, a - pad), img.width, min(img.height, b + pad)))
    arr = np.asarray(c.convert("RGB"))
    cols = np.nonzero(_ink_mask(arr).any(axis=0))[0]
    if len(cols):
        c = c.crop((0, 0, min(c.width, int(cols.max()) + 8), c.height))
    return c


def line_key(crop):
    """Same pixels -> same key, regardless of where the line sits now.
    Pictures (badges, emotes) are left out: an animated emote changes every
    frame and made an old message look new, so it was read again and again."""
    g = np.asarray(crop.convert("L"), dtype=np.uint8) >> 5
    pics = _pictures(_ink_mask(np.asarray(crop.convert("RGB"))))
    if pics:
        g = g.copy()
        for x0, x1, _t, _h in pics:
            g[:, x0:x1] = 0
    return hashlib.blake2b(g.tobytes() + bytes(str(g.shape), "ascii"), digest_size=12).hexdigest()


class SeenLines:
    """Keys of lines already read, so a line that only scrolled is skipped."""

    def __init__(self, cap=600):
        self._d = collections.OrderedDict()
        self.cap = cap

    def __contains__(self, key):
        if key in self._d:
            self._d.move_to_end(key)
            return True
        return False

    def add(self, key, value=None):
        self._d[key] = value
        self._d.move_to_end(key)
        while len(self._d) > self.cap:
            self._d.popitem(last=False)
