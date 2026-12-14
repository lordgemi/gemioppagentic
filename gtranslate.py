"""Google Translate escape hatch, triggered by typing -GT in the compose box.

Why this exists: when the usual engine produces Korean that looks wrong, the
fastest fix is a second opinion from a completely different translator, chosen
per message rather than per session.

It is deliberately NOT the default. Measured against the local model and
Gemini on typed replies, Google Translate is good on plain sentences and bad
on the things this app exists for:

    cant sleep      gemini 잠이 안 와      GT 잠을 못 자다   (dictionary form)
    i was busy      gemini 나 바빴어       GT 나는 바빴다    (written form)
    that was close  gemini 아슬아슬했네     GT 그거 가까웠어  (literal distance)
    not really      gemini 별로           GT 설마          (wrong: "no way")
    im lagging      gemini 렉 걸렸어       GT 나 늦었어     (wrong: "I'm late")

but better on straightforward ones:

    can you open a room   GT 방 좀 열어줄래?
    i'll be right back    GT 곧 돌아올게

A -GT message bypasses the glossary and both models entirely. That is the
point: if the glossary still fired, you could not tell which engine produced
the Korean, and the whole value of a second opinion is knowing where it came
from.

Uses the keyless `translate_a/single` endpoint (client=gtx), the same one the
web widget uses. No API key, no billing, no account. It is not a documented
API, so it can change without notice — every failure path here falls back to
the normal translator rather than losing the message.
"""

import re
import json
import urllib.parse
import urllib.request

# Matches a standalone -GT switch anywhere in the line, any case. The
# surrounding \B/\b dance keeps it from eating part of a real word: "-gt"
# inside "sig-gtx" is not a switch.
_MARKER = re.compile(r"(?:(?<=\s)|^)-GT(?=\s|$)", re.I)

_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
# The endpoint rejects requests with no User-Agent.
_HEADERS = {"User-Agent": "Mozilla/5.0"}


# PaddleOCR's language codes are not Google's. Most happen to agree once
# truncated, but several do not ("ch" is Chinese to Paddle and Chamorro to
# Google), so map them explicitly rather than slicing strings.
_GT_CODE = {
    "korean": "ko", "japan": "ja", "ch": "zh-CN", "chinese_cht": "zh-TW",
    "en": "en", "ru": "ru", "es": "es", "pt": "pt", "fr": "fr", "de": "de",
    "it": "it", "vi": "vi", "id": "id", "tr": "tr", "pl": "pl", "th": "th",
    "ar": "ar",
}


def code_for(ocr_lang, default="ko"):
    """Google Translate's code for one of languages.py's OCR codes."""
    return _GT_CODE.get(str(ocr_lang or "").strip().lower(), default)


class GoogleTranslateError(Exception):
    pass


def wanted(text):
    """Did the user ask for Google Translate on this message?"""
    return bool(_MARKER.search(text or ""))


def strip_marker(text):
    """The message with the -GT switch removed, ready to translate."""
    return re.sub(r"\s{2,}", " ", _MARKER.sub(" ", text or "")).strip()


def translate(text, source="en", target="ko", timeout=15):
    """Translate `text`, or raise GoogleTranslateError.

    Never returns the input unchanged on failure — the caller needs to be able
    to tell "Google had nothing" from "Google agreed with you".
    """
    text = (text or "").strip()
    if not text:
        return ""
    query = urllib.parse.urlencode(
        {"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": text})
    req = urllib.request.Request(f"{_ENDPOINT}?{query}", headers=_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        raise GoogleTranslateError(str(e)) from e
    try:
        # Shape: [[[translated, original, ...], ...], ...]. Long input comes
        # back as several segments that have to be joined in order.
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
    except (TypeError, IndexError, KeyError) as e:
        raise GoogleTranslateError(f"unexpected response shape: {e}") from e
    out = out.strip()
    if not out:
        raise GoogleTranslateError("empty translation")
    return out
