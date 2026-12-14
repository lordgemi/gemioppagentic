"""Vision reader: a small VLM reads each new chat line (bake-off winner:
qwen3.5:4b on a 2x-zoomed, right-trimmed line crop, 95% on 19 languages,
~0.35 s per line, two lines in parallel)."""
import concurrent.futures as cf
import re

from PIL import Image

from . import ollama

PROMPT = "Transcribe the chat text in this image exactly. Output only the text."
# Whole messages (wrapped over several lines) are read in one go.
MESSAGE_PROMPT = (
    "This is part of a live-stream chat. Transcribe it exactly, without translating. "
    "Each chat message starts with a username (after small badge icons; ignore the badges). "
    "Lines that do not start with a username continue the message above them. "
    "Output one line per chat message, as: username: message. "
    "Keep @mentions. Skip emote pictures, timestamps, and 'Replying to ...' lines "
    "(they quote an older message). Output only the transcription.")


_NAME = re.compile(r"^([^:：\s][^:：]{0,40}?)\s*[:：]\s*(.*)$")


_TIME = re.compile(r"^\d{1,2}:\d{2}(\s*[AaPp][Mm])?\s+")         # "4:25 name: ..."
_REPLY = re.compile(r"^(replying to|reply to|antwort an|respondiendo a)\b", re.I)
_URLISH = re.compile(r"(https?|www)$|[»«]", re.I)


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

    def read_messages(self, crop, zoom=None):
        """A crop holding whole chat messages -> ([(name, text)], confidence, seconds).
        name is None when the reader saw no username."""
        z = zoom or self.zoom
        if z != 1:
            crop = crop.resize((int(crop.width * z), int(crop.height * z)), Image.LANCZOS)
        msg, info = ollama.chat(self.model, [{"role": "user", "content": MESSAGE_PROMPT,
                                              "images": [ollama.png_b64(crop)]}],
                                num_predict=220, logprobs=True, url=self.url)
        out = []
        for raw in (msg.get("content") or "").splitlines():
            line = _TIME.sub("", raw.strip(" `*"))
            if not line or _REPLY.match(line):
                continue
            m = _NAME.match(line)
            if m and not m.group(2).strip():
                continue                     # "name:" + emote picture only
            if m and not m.group(2).startswith("//") and not _URLISH.search(m.group(1)):
                out.append((m.group(1).strip(), m.group(2).strip()))
            elif out:                        # model wrapped a message itself
                out[-1] = (out[-1][0], out[-1][1] + " " + line)
            else:
                out.append((None, line))
        return out, (info["min_prob"] if info["min_prob"] is not None else 0.0), info["seconds"]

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
