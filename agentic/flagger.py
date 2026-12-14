"""Warning signs: which shown lines does the agent look at?

Only lines with concrete evidence of a problem. On unseen slang the agent's
edits were a coin flip (14 Dec held-out test), so lines that merely COULD be
better are left alone. Each sign is cheap (< 5 ms in total).
"""
import re

import foreign

_ANSWER = re.compile(r"\b(i'?m not sure|here'?s|translation|as an ai|i can'?t|you can check|"
                     r"thank you for|sure!|of course|let me know|i don'?t know what)\b", re.I)
_EN_PRONOUN_START = re.compile(r"^(he|she|they|it|i|you|we)\b|^(he's|she's|they're|it's|i'm|you're)\b", re.I)
_KO_SUBJECT = re.compile(r"(나|내가|너|니가|네가|저|제가|우리|걔|쟤|그 사람|이 사람|저 사람|방장|님)")
_LAUGHS = ("lol", "lmao", "haha", "hah", "laugh", "xd", "rofl", "dying", "dead")
# Look-alike symbols a vision model types for Korean consonant chat
# (ㅇㅇ -> ○○, ㅋㅋ -> ㄟㄟ, ㅠㅠ -> ππ): a sure sign the read went wrong.
_ODD = re.compile(r"[\u25a0-\u25ff\u3100-\u312f\u0370-\u03ff\u2460-\u24ff]")
_NON_LATIN = re.compile(r"[^\x00-ɏḀ-ỿ\s\d\W]")


def signs(entry, lexicon_hits, prev_lines, reader_disagree=False):
    """-> list of short reasons (empty = leave the line alone)."""
    src, eng, lang = entry["source"], entry["english"] or "", entry["lang"]
    out = []
    if entry.get("reader_conf", 1.0) < 0.3:
        out.append("vision read unsure")
    if _ODD.search(src) and lang not in ("Russian",):
        out.append("odd symbols in the read (likely a misread)")
    if reader_disagree:
        out.append("readers disagree")
    if eng and (foreign.is_same_text(src, eng) or
                (lang not in ("English", "unknown") and _NON_LATIN.search(eng)
                 and _NON_LATIN.search(src))):
        out.append("still untranslated")
    if eng and _ANSWER.search(eng) and len(eng) > 2 * len(src) + 10:
        out.append("reads like an answer, not a translation")
    for term, _l, meaning in lexicon_hits:
        if len(term) == 1:                 # single CJK characters: too ambiguous to judge
            continue
        low = eng.lower()
        if any(w in meaning.lower() for w in ("laugh", "lol", "haha")) and any(w in low for w in _LAUGHS):
            continue
        if "keep" in meaning and term.lower() in low:
            continue
        keys = [w for w in re.findall(r"[a-z']+", meaning.lower()) if len(w) > 2][:4]
        if keys and not any(k in low for k in keys):
            out.append(f"slang '{term}' = {meaning.split(' (')[0]} not reflected")
            break
    if (lang == "Korean" and prev_lines and _EN_PRONOUN_START.match(eng)
            and not _KO_SUBJECT.search(src)):
        out.append("Korean dropped the subject; English guessed one")
    if entry.get("mt_conf") is not None and entry["mt_conf"] < 0.2:
        out.append("translator unsure")
    if not entry.get("lang_sure", True) and len(src.strip()) <= 4:
        out.append("too short to tell the language")
    return out
