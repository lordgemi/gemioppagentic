"""Screen-region capture + OCR, tuned for GunZ: The Duel's small bitmap chat font.

Uses PaddleOCR with Baidu's dedicated Korean recognition weights. Everything
here was picked by measuring against a real GunZ chat screenshot, not by
assumption — see the notes on each setting below, and the project memory for
the full comparison tables.

IMPORTANT — enable_mkldnn=False is load-bearing, not a tuning knob:
with Paddle's oneDNN kernels active, predict() dies with
    NotImplementedError: (Unimplemented) ConvertPirAttribute2RuntimeAttribute
    not support [pir::ArrayAttribute<pir::DoubleAttribute>]
        (.../new_executor/instruction/onednn/onednn_instruction.cc:118)
on paddlepaddle 3.3.1. Setting FLAGS_use_mkldnn=0 in the environment does NOT
avoid it; only the constructor argument does. Don't "clean this up".

Both model names are pinned explicitly. Passing text_detection_model_name on
its own silently swaps the RECOGNIZER to PP-OCRv6_medium_rec (a non-Korean
model), which drops Korean text entirely while still looking like it works —
so the two names travel together.
"""

import os
import re
import sys
from PIL import Image, ImageGrab

import languages

_ocr = None       # lazy singleton: model load is slow, do it once per language
_ocr_lang = None  # which ocr_lang the singleton above was built for

# Above OCR_MIN_CONFIDENCE (so we still use the text) but low enough to be
# worth reviewing later. Good reads on this font score 0.89-0.99, so anything
# under this is unusual.
LOW_CONFIDENCE = 0.75


class OcrModelMissing(Exception):
    """Weights aren't bundled and couldn't be fetched. Carries advice, because
    PaddleOCR's own message ('Encounter exception when download model from
    bos') means nothing to the person staring at it."""


def _bundle_root():
    """Folder holding the model weights shipped WITH the app.

    PyInstaller unpacks --add-data into sys._MEIPASS, which is not where
    __file__ points, so both cases have to be handled."""
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(
        os.path.abspath(__file__))), "models")


def _bundled_dir(model_name):
    """Local path for a model we ship, or None if this one isn't shipped.

    The onnxruntime engine loads the "_onnx" build of each model, which is a
    SEPARATE download from the Paddle-format one -- so these directory names
    carry the suffix and are not interchangeable with the plain ones.
    """
    d = os.path.join(_bundle_root(), model_name + "_onnx")
    return d if os.path.isfile(os.path.join(d, "inference.onnx")) else None


def _get_ocr(lang):
    """Build (or reuse) the pipeline for `lang`, a languages.Language.

    Rebuilds when the language changes. The singleton used to be keyed on
    nothing at all, so switching source language kept silently OCRing in the
    OLD language -- the setting appeared to apply because the prompt changed,
    while the recognizer never did.
    """
    global _ocr, _ocr_lang
    if _ocr is not None and _ocr_lang == lang.ocr_lang:
        return _ocr

    det_dir = _bundled_dir(languages.DET_MODEL)
    rec_dir = _bundled_dir(lang.rec_model)
    # Passing model_dir keeps PaddleOCR entirely offline. Without it the first
    # OCR call reaches out to Baidu's model host, which is what failed on a
    # fresh PC with: "Encounter exception when download model from bos. No
    # model source is available!" -- the app looked installed and simply never
    # OCR'd anything. Korean ships bundled; other languages still download.
    extra = {}
    if det_dir:
        extra["text_detection_model_dir"] = det_dir
    if rec_dir:
        extra["text_recognition_model_dir"] = rec_dir

    from paddleocr import PaddleOCR
    try:
        _ocr = PaddleOCR(
            lang=lang.ocr_lang,
            # ONNX Runtime instead of Paddle's own CPU engine: measured 15x
            # faster on this workload (~180ms vs ~2800ms per pass) with
            # byte-identical text output. This is what makes near-real-time
            # polling viable - OCR used to be 99% of the cycle. Needs the
            # `onnxruntime` package; PaddleOCR raises a clear error without it.
            engine="onnxruntime",
            # The mobile detector is ~37% faster than the default server one
            # with identical accuracy on this font.
            text_detection_model_name=languages.DET_MODEL,
            text_recognition_model_name=lang.rec_model,
            enable_mkldnn=False,          # see module docstring - required
            use_textline_orientation=False,
            # We feed a clean cropped screenshot, not a photo of a page, so
            # the doc orientation/unwarp stages are pure overhead.
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            **extra,
        )
    except Exception as e:
        if "download" in str(e).lower() or "model source" in str(e).lower():
            raise OcrModelMissing(
                f"couldn't download the {lang.display} text-recognition model. "
                f"Check the internet connection and try again - only Korean "
                f"works offline.") from e
        raise
    _ocr_lang = lang.ocr_lang
    return _ocr


def capture(region):
    """region: (left, top, right, bottom) in absolute desktop pixels."""
    left, top, right, bottom = region
    # all_screens: without it Pillow only sees the MAIN monitor, and a chat box
    # on a second one came back black (no text, nothing ever translated).
    return ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)


def boost_text(img, cutoff=110):
    """Drop the scenery behind light-on-dark chat text.

    Everything darker than `cutoff` becomes black and what remains is
    rescaled across the full range, so the 3D world behind the chat stops
    competing with the glyphs. Soft-clipping beats hard binarising here
    (97.5% vs 89.2% on text over a busy background) because it keeps the
    anti-aliased edges the recogniser relies on. See config.OCR_TEXT_CUTOFF
    for the full comparison.
    """
    import numpy as np
    g = np.array(img.convert("L")).astype("int16")
    span = max(1, 255 - cutoff)
    g = np.clip((g - cutoff) * (255.0 / span), 0, 255).astype("uint8")
    return Image.fromarray(np.stack([g] * 3, -1))


def read_lines(region, lang=None, upscale=2, min_confidence=0.15,
               y_tolerance=None, contrast_boost=False, text_cutoff=110):
    """Capture region, OCR it, and return chat lines as plain strings, top to
    bottom, left to right within each line.

    upscale=2 is the measured sweet spot for PaddleOCR on this font: 2x read
    every test line correctly, while 4x started splitting lines into
    fragments and losing trailing characters. (EasyOCR, previously used here,
    wanted 4x — the optimum is per-model, so re-measure before changing it.)
    """
    lang = lang or languages.DEFAULT
    img = capture(region).convert("RGB")
    if contrast_boost:
        # Before upscaling: the cutoff is about the captured pixels, and
        # resampling first would blend scenery into the glyph edges.
        img = boost_text(img, text_cutoff)
    if upscale > 1:
        w, h = img.size
        img = img.resize((w * upscale, h * upscale), Image.LANCZOS)

    import numpy as np
    results = _get_ocr(lang).predict(np.array(img))

    boxes = []
    for res in results:
        texts = res.get("rec_texts", []) or []
        scores = res.get("rec_scores", []) or []
        rec_boxes = res.get("rec_boxes")
        if rec_boxes is None:
            continue
        for text, score, box in zip(texts, scores, rec_boxes):
            text = (text or "").strip()
            if not text or score < min_confidence:
                continue
            # Kept, but noted: a shaky read still becomes a confident-sounding
            # English sentence downstream, so flag it for later review.
            if score < LOW_CONFIDENCE:
                try:
                    import review_log
                    review_log.record("low_ocr_confidence",
                                      text=text, confidence=round(float(score), 2))
                except Exception:
                    pass
            # box is [x1, y1, x2, y2] in the UPSCALED image's pixel space.
            y_center = (float(box[1]) + float(box[3])) / 2.0
            boxes.append((y_center, float(box[0]), text))

    if y_tolerance is None:
        # Tolerance lives in upscaled-pixel space, so it has to track upscale.
        y_tolerance = 6 * max(1, upscale)
    return _group_into_lines(boxes, y_tolerance)


def _group_into_lines(boxes, y_tolerance):
    """Cluster detected boxes into lines by y-center proximity, then order
    each line's boxes left to right.

    PaddleOCR usually returns a whole chat line as one box (unlike EasyOCR,
    which split it per word), so this is often a no-op — but it still fires
    when detection splits a line, so it stays."""
    if not boxes:
        return []
    boxes = sorted(boxes, key=lambda b: b[0])
    lines = [[boxes[0]]]
    for b in boxes[1:]:
        if abs(b[0] - lines[-1][-1][0]) <= y_tolerance:
            lines[-1].append(b)
        else:
            lines.append([b])
    out = []
    for line in lines:
        line_sorted = sorted(line, key=lambda b: b[1])
        out.append(" ".join(t for _, _, t in line_sorted))
    return out


def normalize_for_dedup(text):
    """Key used to decide whether a line was already seen — OCR noise can
    shift a space by one character frame-to-frame, so whitespace is ignored."""
    return re.sub(r"\s+", "", text)
