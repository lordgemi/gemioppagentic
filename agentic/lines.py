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


def group_messages(img, bands):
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
    heights = sorted(b - a for a, b in bands)
    text_h = heights[len(heights) // 2] or 1          # typical line height
    new_gap = max(4, round(0.8 * text_h))
    groups = []
    prev_bottom = None
    for a, b in bands:
        gap = a - prev_bottom if prev_bottom is not None else a
        starts = prev_bottom is None or gap >= new_gap or (b - a) >= 1.2 * text_h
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
        groups[0]["cut_top"] = (b - a) < 1.2 * text_h
    return groups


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
    """Same pixels -> same key, regardless of where the line sits now."""
    g = np.asarray(crop.convert("L"), dtype=np.uint8) >> 5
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
