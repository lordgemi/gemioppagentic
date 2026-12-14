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


def find_bands(img, min_h=6, max_gap=1):
    """[(top, bottom)] pixel rows of each text line, top to bottom."""
    arr = np.asarray(img.convert("RGB"))
    rows = _ink_mask(arr).any(axis=1)
    bands, start, gap = [], None, 0
    for y, ink in enumerate(rows):
        if ink:
            if start is None:
                start = y
            gap = 0
        elif start is not None:
            gap += 1
            if gap > max_gap:
                end = y - gap + 1
                if end - start >= min_h:
                    bands.append((start, end))
                start, gap = None, 0
    if start is not None and len(rows) - start >= min_h:
        bands.append((start, len(rows)))
    # Very tall bands are two lines touching (emote images): split at the
    # thinnest row near the middle.
    out = []
    typical = sorted(b - a for a, b in bands)[len(bands) // 2] if bands else 0
    for a, b in bands:
        if typical and b - a > 1.8 * typical:
            mid = a + (b - a) // 2
            out += [(a, mid), (mid, b)]
        else:
            out.append((a, b))
    return out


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
