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


def _left_height(mask):
    """Ink height of the first blob of a line (40 px at most)."""
    cols = np.nonzero(mask.any(axis=0))[0]
    if not len(cols):
        return 0
    left = mask[:, cols.min():cols.min() + 40]
    rows = np.nonzero(left.any(axis=1))[0]
    return int(rows.max() - rows.min() + 1) if len(rows) else 0


def _colored(px):
    """Mostly coloured (a username), not white/grey text? ClearType fringes
    are coloured even on white text, so only the letters' bright core counts."""
    if len(px) < 8:
        return False
    mx = px.max(axis=1)
    med = np.median(px[mx >= np.percentile(mx, 60)], axis=0)
    # Measured: white words 0.07-0.15, usernames 0.38-0.85, links ~0.45.
    return (med.max() - med.min()) / max(med.max(), 1) >= 0.3


def _starts_message(arr, mask, text_h):
    """Does this line begin a chat message? Looks at the start of the line:
    badges (pictures taller than text) or a coloured name, optionally after
    one short white timestamp ("4:25"). A wrapped line starts with ordinary
    white words, even when an emote follows them."""
    blobs = _blobs(mask)
    plain = 0
    for x0, x1, top, bh in blobs[:4]:
        if bh >= 1.2 * text_h and (x1 - x0) >= 0.6 * bh:
            return True                               # badge before the name
        if (x1 - x0) <= 16 * text_h and _colored(arr[:, x0:x1][mask[:, x0:x1]]):
            return True                               # coloured username (a link
                                                      # running across the line is not)
        if plain == 0 and (x1 - x0) <= 3 * text_h:   # a short timestamp first
            plain += 1
            continue
        return False
    return False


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


def _message_gap(bands, text_h, gap_history):
    """The spacing that separates two messages, learned from this chat.

    Every chat site spaces wrapped lines tighter than separate messages, but
    by different amounts, so no fixed number. Gaps seen so far fall into two
    clusters (two-means); the threshold is the midpoint. Until enough gaps
    were seen, ~one text height is the starting guess."""
    gaps = [b[0] - a[1] for a, b in zip(bands, bands[1:]) if b[0] - a[1] > 0]
    pool = list(gap_history or []) + gaps
    if gap_history is not None:
        gap_history.extend(gaps)
    guess = max(4, round(0.92 * text_h))
    if len(pool) < 12:
        return guess
    pool = sorted(pool)
    lo, hi = pool[0], pool[-1]
    if hi - lo < 4:
        return guess                      # one cluster only: no information
    for _ in range(20):                   # two-means on 1-D gaps
        mid = (lo + hi) / 2
        a = [g for g in pool if g <= mid] or [lo]
        b = [g for g in pool if g > mid] or [hi]
        lo, hi = sum(a) / len(a), sum(b) / len(b)
    # Gap alone only decides when it is clearly a message gap (near the
    # message cluster's mean). Ambiguous gaps defer to what the line starts
    # with (badges, a coloured name): those decide in _starts_message.
    return max(4, int((max(a) + min(b)) / 2 + 0.5), int(hi) - 2)


def group_messages(img, bands, history=None, gap_history=None):
    """Wrapped lines -> one chat message each.

    Chats put more space between two messages than between the wrapped lines
    of one message, and a message's first line is usually taller (badges,
    emotes). Measured on real Twitch chat: wrapped lines 6-10 px apart, new
    messages 12-19 px, text 12-14 px tall, badge lines 15-18 px.
    -> [{"top", "bottom", "bands", "cut_top", "cut_bottom"}] top to bottom.
    The reader still gets the final say: a group holding two messages comes
    back as two lines."""
    if not bands:
        return []
    arr = np.asarray(img.convert("RGB")).astype(int)
    ink = _ink_mask(arr)
    left_h = {band: _left_height(ink[band[0]:band[1]]) for band in bands}
    # Text height = the typical WORD height (most blobs on any line are
    # words; badges and emotes are the minority), so it holds even when
    # nearly every line carries badges. The chat's font doesn't change, so
    # `history` (a deque kept by the caller) carries it across frames.
    word_h = {}
    for band in bands:
        hs = sorted(x[3] for x in _blobs(ink[band[0]:band[1]]))
        word_h[band] = hs[len(hs) // 2] if hs else 0
    hv = [h for h in word_h.values() if h >= 6]
    if history is not None:
        history.extend(hv)
        hv = list(history)
    hv = sorted(hv) or [12]
    text_h = hv[len(hv) // 2]

    new_gap = _message_gap(bands, text_h, gap_history)
    groups = []
    prev_bottom = None
    for a, b in bands:
        gap = a - prev_bottom if prev_bottom is not None else a
        # Tall at the START of the line = badges before a name. A tall emote
        # at the end of a wrapped line used to split a message in two.
        starts = (prev_bottom is None or gap >= new_gap
                  or _starts_message(arr[a:b], ink[a:b], text_h))
        if starts:
            groups.append({"top": a, "bottom": b, "bands": [(a, b)],
                           "cut_top": prev_bottom is None and a < new_gap})
        else:
            groups[-1]["bottom"] = b
            groups[-1]["bands"].append((a, b))
        prev_bottom = b
    for g in groups:
        g["cut_bottom"] = g["bottom"] >= img.height - 1
    # A first line without room above it may be the tail of a message whose
    # start scrolled away; tall first lines (badges) are real starts.
    if groups and groups[0]["cut_top"]:
        a, b = groups[0]["bands"][0]
        groups[0]["cut_top"] = a <= 1 or not _starts_message(arr[a:b], ink[a:b], text_h)
    return groups


def name_color(img, group):
    """The username's colour, as '#rrggbb', or None for plain white/grey names.

    The name is the first coloured text on a message's first line. Badge icons
    come before it: they are roughly square, solid blobs, so leading blobs of
    that shape are skipped. Only the bright core of each letter is sampled
    (ClearType fringes are coloured even on white text)."""
    a, b = group["bands"][0]
    arr = np.asarray(img.crop((0, a, img.width, b)).convert("RGB")).astype(int)
    ink = _ink_mask(arr)
    cols = ink.any(axis=0)
    runs, x = [], 0                       # [x0, x1) blobs split by >= 3 empty columns
    while x < len(cols):
        if cols[x]:
            x0 = x
            gap = 0
            while x < len(cols) and gap < 3:
                gap = 0 if cols[x] else gap + 1
                x += 1
            runs.append((x0, x - gap))
        else:
            x += 1
    h = b - a
    plain = 0
    for x0, x1 in runs[:6]:
        w = x1 - x0
        blob = ink[:, x0:x1]
        rows = np.nonzero(blob.any(axis=1))[0]
        bh = rows.max() - rows.min() + 1 if len(rows) else 0
        if 0.6 * bh <= w <= 1.6 * bh and blob.mean() > 0.35 and bh >= 0.7 * h:
            continue                      # badge
        px = arr[:, x0:x1][blob]
        if len(px) < 8:
            continue
        mx = px.max(axis=1)
        core = px[mx >= np.percentile(mx, 60)]
        sat = (core.max(axis=1) - core.min(axis=1)) / np.maximum(core.max(axis=1), 1)
        colored = core[sat > 0.3]
        if len(colored) < 0.4 * len(core):
            plain += 1                    # a white timestamp ("4:25") comes first;
            if plain > 1:                 # a second white blob: the name is white
                return None
            continue
        q = (colored // 16) * 16 + 8      # most common colour, not an average
        vals, counts = np.unique(q, axis=0, return_counts=True)
        r, g, bb = (int(v) for v in vals[counts.argmax()])
        # The overlay is dark: lift very dark name colours so they stay readable.
        lift = max(0, 150 - max(r, g, bb))
        r, g, bb = (min(255, v + lift) for v in (r, g, bb))
        return f"#{r:02x}{g:02x}{bb:02x}"
    return None


def crop_group(img, group, pad=2):
    return crop_line(img, (group["top"], group["bottom"]), pad)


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
