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


def flatness(img):
    """Share of the box's edge that has the background colour. A chat panel is
    mostly one colour there (0.8 to 1); a game or video behind the chat isn't."""
    a = np.asarray(img.convert("RGB"))
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).reshape(-1, 3)
    vals, counts = np.unique(edge // 8, axis=0, return_counts=True)
    bg = vals[counts.argmax()] * 8 + 4
    return float((np.abs(edge.astype(int) - bg).sum(axis=1) <= INK).mean())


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


def name_color(img, band, with_width=False, with_start=False):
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
    name, width, followed, name_end = None, 0, False, 0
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
            width, name_end = x1 - x0, x1
        elif name is not None:
            break
    if name is not None:
        # Message text after the name? Any white letter counts (a two-letter
        # "xd" too), the colon doesn't (narrower than a letter), and neither
        # do emotes (pictures, taller than text).
        x = name_end + 1
        while x < len(text_col):
            if not text_col[x]:
                x += 1
                continue
            r0, gap = x, 0
            while x < len(text_col) and gap < 2:
                gap = 0 if text_col[x] else gap + 1
                x += 1
            r1 = x - gap
            px = arr[:, r0:r1][ink[:, r0:r1]]
            if r1 - r0 >= 0.5 * word_h and len(px) and not _colored(px):
                followed = True
                break
    if name is None:
        if with_start:
            return None, 0, False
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
    if with_start:
        return hexc, width, followed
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


def _settle(msgs, known, vote, weight=1):
    """One colour per user: votes over the session's reads (a sure pairing
    counts 3, a fuzzy alignment 1), so one bad read can't stick. While a
    read streams, a user's established colour wins over this read's guess."""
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
                votes[h] = votes.get(h, 0) + weight
    for m in msgs:
        votes = known.get(m["name"])
        if votes:
            m["hex"] = max(votes, key=votes.get)
        elif by_user.get(m["name"]):
            got = by_user[m["name"]]
            m["hex"] = max(set(got), key=got.count)
    return msgs


def _place(img, sampled, msgs, known, vote):
    """Put every message on the line where it starts, the way text is laid
    out: messages follow each other, and each takes about as many screen
    lines as its length needs at this chat's width. A coloured-name message
    must start on a "coloured name + white text" line, a white-name message
    on a plain line, and no coloured start line may be skipped. The best
    placement (dynamic programming) gives each message its line's colour."""
    import math
    n_l, n_m = len(sampled), len(msgs)
    if not n_l or not n_m:
        return _settle(msgs, known, vote, weight=1)
    start = [bool(c and f) for c, _w, f in sampled]
    pairs = [(w, len(m.get("name") or "")) for (c, w, f) in sampled if c and f
             for m in msgs if m.get("name")]
    per_char = sorted(w / max(1, l) for w, l in pairs)[len(pairs) // 2] if pairs else 7.0
    usable = img.width * 0.92
    span = []
    for m in msgs:
        chars = len(m.get("name") or "") + 2 + len(m.get("text") or "")
        span.append(max(1, math.ceil((chars * per_char + 3 * per_char) / usable)))
    white_word = {"white", "grey", "gray"}

    def start_score(i, j):
        c, w, f = sampled[j]
        m = msgs[i]
        if start[j]:
            off = abs(math.log(max(1, w) / (per_char * max(1, len(m.get("name") or "")))))
            fit = 40 if off < 0.15 else 20 if off < 0.3 else 0 if off < 0.45 else -50
            word = m.get("colour")
            hue = 10 if word not in _HUES else 25 - 0.25 * _hue_distance(c, word)
            return 30 + fit + hue
        return 20 if (m.get("colour") in white_word or not m.get("colour")) else -25

    NEG = float("-inf")
    best = [[NEG] * n_l for _ in range(n_m)]
    back = [[None] * n_l for _ in range(n_m)]
    for j in range(n_l):                        # the first message: anywhere, lines
        skipped = sum(start[:j])                # above it may be context
        best[0][j] = start_score(0, j) - 5 * skipped
    for i in range(1, n_m):
        lo, hi = max(1, span[i - 1] - 1), span[i - 1] + 2      # wrap estimate +- quote lines
        for j in range(n_l):
            for j0 in range(max(0, j - hi), j - lo + 1):
                if best[i - 1][j0] == NEG:
                    continue
                skipped = sum(start[j0 + 1:j])  # a coloured start inside a message: wrong
                v = best[i - 1][j0] + start_score(i, j) - 45 * skipped
                if v > best[i][j]:
                    best[i][j], back[i][j] = v, j0
    j = max(range(n_l), key=lambda x: best[n_m - 1][x])
    if best[n_m - 1][j] == NEG:
        return _settle(msgs, known, vote, weight=1)
    for i in range(n_m - 1, -1, -1):
        if start[j]:
            msgs[i]["hex"] = sampled[j][0]
        j = back[i][j] if i else j
    return _settle(msgs, known, vote, weight=2)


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
    sampled = [name_color(img, band, with_start=True) for band in bands]
    msgs = [m for m in messages if m.get("kind") == "msg"]
    for m in messages:
        m["hex"] = None
    # A coloured name FOLLOWED BY white text on the same line is exactly one
    # message start; links, emote-only messages, reply quotes and notices
    # don't look like that, and the model leaves those out too. Same count
    # as the model's named messages (the usual case): pair them in order.
    starts = [c for c, _w, followed in sampled if c and followed]
    if starts and len(starts) == len(msgs):
        for m, c in zip(msgs, starts):
            m["hex"] = c
        return _settle(msgs, known, vote, weight=3)
    return _place(img, sampled, msgs, known, vote)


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


class ChatFloor:
    """Where the chat ends inside the capture box, learned from what scrolls.

    A box often includes the site's own input field or a "Followers-Only
    Chat" bar. Text changing there (you typing or pasting) looked like a new
    message and hid the real ones above it until the field was empty again.
    Chat lines move up; the site's bar and field stay put. So a line that
    stayed in place while the lines above it moved up, twice, is where chat
    ends, and everything from there down is ignored. If a line from below
    ever scrolls up past it, it was chat after all and the floor is dropped."""

    def __init__(self):
        self.y, self._prev, self._cand, self._hits = None, {}, None, 0

    def cut(self, bands, keys):
        """-> how many of the bands (from the top) are chat."""
        now = {}
        for (a, _b), k in zip(bands, keys):
            now[k] = None if k in now else a          # None: not unique
        both = [(self._prev[k], a) for k, a in now.items()
                if a is not None and self._prev.get(k) is not None]
        if now != self._prev:
            self._prev = now
        moved = [(p, a) for p, a in both if p - a > 1]
        if self.y is not None and any(p >= self.y - 1 and a < self.y - 1 for p, a in moved):
            self.y, self._cand, self._hits = None, None, 0
        if len(moved) >= 2:
            low = max(a for _p, a in moved)
            still = sorted(a for p, a in both if abs(p - a) <= 1 and a > low)
            if still:
                same = self._cand is not None and abs(self._cand - still[0]) <= 1
                self._hits = self._hits + 1 if same else 1
                self._cand = still[0]
                if self._hits >= 2:
                    self.y = still[0]
        if self.y is None:
            return len(bands)
        return sum(1 for a, _b in bands if a < self.y - 1)


def follow(prev, keys):
    """Where the chat went between two captures. -> (first_new, end) or None
    when the two can't be lined up (jumped a whole screen, all pixels changed).

    Lines are matched by their ORDER, not by "seen before": the same viewer
    saying the same thing again is a new line further down, even though it
    looks exactly like the earlier one."""
    # A site's bar or input field under the chat stays put while chat moves.
    still = 0
    while still < min(len(prev), len(keys)) and prev[-1 - still] == keys[-1 - still]:
        still += 1
    best = None
    for s in range(len(prev)):
        for t in ((0, still) if still else (0,)):
            end = len(keys) - t
            n = min(len(prev) - t - s, end)
            hits = [i for i in range(n) if keys[i] == prev[i + s]]
            score = 2 * len(hits) - n              # matches minus mismatches
            if hits and score > 0 and (best is None or score > best[0]):
                best = (score, hits[-1] + 1, end)
    return best and best[1:]


def still_shown(rows, recent, same):
    """Which of the rows just read were in the box before: {index}.
    recent: the rows of the last few reads. A row is the old one when an
    earlier read has the same text AND it stood at the same height or lower
    there (chat only moves up). Said again: it is there twice, or lower down."""
    old = set()
    for before in recent:
        free = list(range(len(before)))
        for j, row in enumerate(rows):
            i = next((i for i in free if i >= j - 1 and same(before[i], row)), None)
            if i is not None:
                free.remove(i)
                old.add(j)
        # Lines the model glued together this time ("lol Nuts has left").
        whole = "".join(u + t for u, t in before).replace(" ", "")
        for j, (u, t) in enumerate(rows):
            glued = (u + t).replace(" ", "")
            if j not in old and glued in whole and not any(
                    glued in (a + b).replace(" ", "") for a, b in before):
                old.add(j)
    return old


def already_read(log, read, same):
    """Lost the place in the chat: line up the messages just read with the
    list of messages read before, by order. -> (how many of `read`, from the
    top, are old, whether that reaches the newest known message).

    One message that happens to say the same as an old one proves nothing
    (people repeat themselves); a run of them in the same order does."""
    n, m = len(log), len(read)
    score = [[0] * (m + 1) for _ in range(n + 1)]
    best = (0, 0, 0)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            hit = 2 if same(log[i - 1], read[j - 1]) else -1
            score[i][j] = max(0, score[i - 1][j - 1] + hit, score[i - 1][j] - 1, score[i][j - 1] - 1)
            if hit == 2 and (score[i][j], i) >= best[:2]:
                best = (score[i][j], i, j)
    sc, i, j = best
    if sc >= 3 or (sc == 2 and i == n and j == 1):
        return j, i == n
    return 0, True
