"""Run the CURRENT GemiOppa text pipeline over bench/cases.py with one model.

Korean lines take the real Korean path (Kiwi spacing + glossary + subject hints
+ previous-line context); other languages take translate_foreign, exactly as
main.py routes them. Writes bench/results/translate_<model>.json.

usage: python bench/translate_bench.py <ollama-model> [--warm]
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import spacing  # noqa: E402
from main import translator_glossary_words  # noqa: E402
from translator import Translator  # noqa: E402
from cases import CASES  # noqa: E402

URL = "http://127.0.0.1:11434"


def main():
    model = sys.argv[1]
    spacing.add_words(translator_glossary_words())
    out = []
    by_lang = {}
    cases = CASES
    if "--holdout" in sys.argv:
        sys.path.insert(0, HERE)
        from agent_holdout import S
        cases = [(s["lang"], s["ocr"], None, s["keywords"][0]) for s in S]
    for lang, text, ctx, meaning in cases:
        tr = by_lang.get(lang)
        if tr is None:
            tr = by_lang[lang] = Translator(model, URL, lang, "English", 90,
                                            keep_alive="10m", retries=1,
                                            mt_mode=True, casual=True)
        t0 = time.perf_counter()
        try:
            lx = None
            if "--lexicon" in sys.argv:
                from slang_lexicon import lookup
                h = lookup(text)
                if h:
                    lx = "Chat slang: " + "; ".join(f"{t} = {mn}" for t, _l, mn in h)
            if lang == "Korean":
                spaced = spacing.space(text)
                c = "; ".join(x for x in (ctx, lx) if x) or None
                res = tr.translate_batch([spaced], contexts=[c])[0]
            elif lx:
                res = tr.translate_batch([text], contexts=[lx])[0]
            else:
                res = tr.translate_foreign(text)
        except Exception as e:  # keep going, record the failure
            res = f"<ERROR {e}>"
        dt = time.perf_counter() - t0
        out.append({"lang": lang, "text": text, "context": ctx,
                    "meaning": meaning, "output": res, "seconds": round(dt, 3)})
        print(f"{dt:5.2f}s  [{lang[:2]}] {text}  ->  {res}", flush=True)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", model) + ("_lex" if "--lexicon" in sys.argv else "") + ("_holdout" if "--holdout" in sys.argv else "") + "_v2"
    with open(os.path.join(HERE, "results", f"translate_{name}.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
