"""PLaMo 3 Translate (pfnet, Dec 2026) on bench/cases.py, using its native
options: target_lang=en, the previous chat line as context (after ---), and
glossary entries from slang_lexicon when --lexicon is given.

usage: python bench/translate_plamo.py <ollama-model> [--lexicon] [--holdout]
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from cases import CASES  # noqa: E402
from slang_lexicon import lookup  # noqa: E402

URL = "http://127.0.0.1:11434/v1/chat/completions"


def translate(model, text, ctx, lex):
    sysmsg = "[plamo-translate]\ntarget_lang=en"
    if lex:
        for term, _lang, meaning in lookup(text):
            sysmsg += f"\nglossary={term} => {meaning.split(' (')[0].split(' / ')[0].strip()}"
    if ctx:
        sysmsg += "\n---\n" + ctx
    body = {"model": model, "temperature": 0, "max_tokens": 120, "keep_alive": "10m",
            "stop": ["<|plamo:tag|>", "<|plamo:bos|>"],
            "messages": [{"role": "system", "content": sysmsg},
                         {"role": "user", "content": text}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"].strip()


def main():
    model = sys.argv[1]
    lex = "--lexicon" in sys.argv
    cases = CASES
    if "--holdout" in sys.argv:
        from agent_holdout import S
        cases = [(s["lang"], s["ocr"], None, s["keywords"][0]) for s in S]
    translate(model, "안녕", None, False)       # warm
    out = []
    for lang, text, ctx, meaning in cases:
        t0 = time.perf_counter()
        try:
            res = translate(model, text, ctx, lex)
        except Exception as e:
            res = f"<ERROR {e}>"
        dt = time.perf_counter() - t0
        out.append({"lang": lang, "text": text, "context": ctx, "meaning": meaning,
                    "output": res, "seconds": round(dt, 3)})
        print(f"{dt:5.2f}s [{lang[:2]}] {text} -> {res}", flush=True)
    name = re.sub(r"[^\w.-]+", "_", model) + ("_lex" if lex else "") + \
        ("_holdout" if "--holdout" in sys.argv else "") + "_v2"
    with open(os.path.join(HERE, "results", f"translate_{name}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
