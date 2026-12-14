"""AGENT-BRAIN bake-off: can a local model run GemiOppagentic's editor loop?

Each scenario is one flagged chat line plus tools. The model must use tools
(Ollama native tool calling), then finish with update_line / keep_line.
retranslate() calls the REAL translator (hy-mt2 7B by default) with the
agent's hint as background, so the agent is judged on directing it.

Scored automatically: did it finish with the right action, and does the final
English contain an expected keyword. Transcripts are saved for reading.

usage: python bench/agent_bench.py <brain-model> [--mt <translator-model>]
"""
import base64
import io
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
URL = "http://127.0.0.1:11434"

SYSTEM = """You are the translation editor inside GemiOppa, a live-stream chat translator.
A fast translator already showed an English line on screen; this line was flagged as
possibly wrong. Your job: decide if the English is right, and fix it if not.

Use tools to investigate: read nearby chat, check who the viewer is, look at how a word
is used this session, ask the translator again with a short hint. When the OCR text may
be misread, an image of the line is attached; read it yourself.
Rules:
- Finish with exactly one call: update_line (with the corrected English) or keep_line.
- Keep translations short and natural, like chat. Translate slang to its meaning.
- If a word is chat slang that will come up again, also call propose_glossary before finishing.
- Do not invent context you have not seen through a tool."""

TOOLS = [
    {"type": "function", "function": {
        "name": "get_chat", "description": "Chat lines just before the flagged line, oldest first.",
        "parameters": {"type": "object", "properties": {"count": {"type": "integer"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "viewer_profile", "description": "Languages and recent messages of a viewer this session.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "search_session", "description": "Earlier chat lines this session that contain a term, with what was happening.",
        "parameters": {"type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]}}},
    {"type": "function", "function": {
        "name": "retranslate", "description": "Ask the translator again. `hint` is short background, e.g. 'subject is the player, he'.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "source_lang": {"type": "string"},
                                                        "hint": {"type": "string"}}, "required": ["text", "source_lang"]}}},
    {"type": "function", "function": {
        "name": "propose_glossary", "description": "Suggest a glossary entry for recurring chat slang.",
        "parameters": {"type": "object", "properties": {"term": {"type": "string"}, "meaning": {"type": "string"}},
                       "required": ["term", "meaning"]}}},
    {"type": "function", "function": {
        "name": "update_line", "description": "FINAL: replace the on-screen English.",
        "parameters": {"type": "object", "properties": {
            "about": {"type": "string", "description": "who or what this line is about, from the chat (e.g. 'that player (he)', 'the gun (it)', 'the speaker (I)')"},
            "corrected_source": {"type": "string", "description": "the original-language text, fixed if OCR misread it"},
            "english": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["about", "english", "reason"]}}},
    {"type": "function", "function": {
        "name": "keep_line", "description": "FINAL: the on-screen English is already right.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
]

# expect: "update" or "keep"; keywords: any one must appear in final English (lowercase)
SCENARIOS = [
    dict(id="subject_person", user="blond", ocr="별로 안 강함", lang="Korean", shown="It's not that strong.",
         why="English uses 'it'; Korean dropped the subject",
         chat=["blond: 저 사람 방금 나 이김", "Syud0: 누구?", "blond: 저 빨간 옷 입은 사람"],
         expect="update", keywords=["he", "they", "she", "that guy"]),
    dict(id="subject_thing", user="Syud0", ocr="별로 안 강함", lang="Korean", shown="They're not that strong.",
         why="English uses 'they'; Korean dropped the subject",
         chat=["blond: 이 총 써봤어?", "blond: 새로 나온 샷건"],
         expect="update", keywords=["it's", "it is", "it isn't", "it’s", "not that strong"], forbid=["they", "he "]),
    dict(id="already_right", user="Klipord", ocr="한판 더?", lang="Korean", shown="One more round?",
         why="short line, low model confidence", chat=["Klipord: 아 아깝다", "Zorvax: ㅋㅋ"],
         expect="keep", keywords=["one more", "another"]),
    dict(id="ocr_jamo", user="coconut", ocr="oo 그래 가자", lang="Korean", shown="oo let's go",
         why="OCR confidence low; Latin letters inside Korean", image="ㅇㅇ 그래 가자",
         chat=["Syud0: 내전 갈 사람?"], expect="update", keywords=["yeah", "yes", "yep", "ok", "sure"], forbid=["oo"]),
    dict(id="ocr_japanese", user="Hikari_jp", ocr="今0上手寸ぎるWWW", lang="Japanese", shown="0 skilled www",
         why="OCR read with the Korean model; garbled", image="今の上手すぎるwww",
         chat=["danny_mx: WHAT", "Hikari_jp: 初見です"], expect="update", keywords=["good", "skilled", "great", "insane", "nice"]),
    dict(id="spanish_ya", user="luquitas_ar", ocr="ya", lang="unknown", shown="ya",
         why="too short to detect language", chat=["(streamer said on stream: did you guys eat already?)",
                                                   "luquitas_ar: no todavia"],
         profile={"luquitas_ar": "Spanish (14 of 14 messages). Recent: 'el boss tiene 2 fases', 'no todavia', 'que buena jugada'"},
         expect="update", keywords=["already", "done", "did"]),
    dict(id="slang_kingbat", user="고양이짱", ocr="킹받네 진짜", lang="Korean", shown="Man, that's insane.",
         why="same term mistranslated 3 times this session", chat=["(streamer just died to a trap)", "치킨러버: ㅋㅋㅋㅋ"],
         search={"킹받": ["치킨러버: 킹받네 ㅋㅋ  (right after the streamer fell off the map)",
                         "새벽감성: 아 킹받아  (when the boss one-shot the streamer)",
                         "고양이짱: 킹받네 진짜  (now: streamer died to a trap)"]},
         expect="update", keywords=["annoying", "infuriating", "frustrating", "mad", "pissed", "irritating", "rage"],
         glossary=True),
    dict(id="ja_kusa", user="mochi_mochi", ocr="草", lang="Japanese", shown="Dang.",
         why="single-character line", chat=["(streamer tripped over nothing)", "Hikari_jp: www"],
         expect="update", keywords=["lol", "lmao", "haha", "laugh"]),
    dict(id="zh_wenle", user="pedrinhoBR", ocr="这把稳了", lang="Chinese", shown="Hold on tight.",
         why="idiom", chat=["(streamer is 3 kills ahead in the final round)"],
         expect="update", keywords=["bag", "won", "win", "secure", "locked", "sure", "ours", "got this"]),
    dict(id="english_gg", user="danny_mx", ocr="gg ez", lang="unknown", shown="gg ez",
         why="language detector unsure", chat=["(round just ended)"], expect="keep", keywords=["gg"]),
]


def crop_image(text):
    """One chat line rendered like the Twitch screenshots (Qt: shapes Thai/Arabic)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
    from PySide6.QtCore import Qt, QRectF, QBuffer, QIODevice
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
    import make_screens2 as ms
    QGuiApplication.instance() or QGuiApplication([])
    img = QImage(300, 24, QImage.Format_RGB32)
    img.fill(QColor("#18181b"))
    p = QPainter(img)
    lang = ("Japanese" if any("\u3040" <= c <= "\u30ff" for c in text) else
            "Thai" if any("\u0e00" <= c <= "\u0e7f" for c in text) else
            "Hindi" if any("\u0900" <= c <= "\u097f" for c in text) else
            "Chinese" if any("\u4e00" <= c <= "\u9fff" for c in text) else
            "Korean" if any("\uac00" <= c <= "\ud7a3" or "\u3130" <= c <= "\u318f" for c in text) else "Other")
    p.setFont(ms.qfont(lang, 13, False))
    p.setPen(QColor("#efeff1"))
    p.drawText(QRectF(6, 0, 290, 24), Qt.AlignLeft | Qt.AlignVCenter, text)
    p.end()
    img = img.scaled(600, 48, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)  # 2x: reader bake-off winner
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return base64.b64encode(bytes(buf.data())).decode()


FAST = "--fast" in sys.argv
SYSTEM_FAST = """You fix flagged lines in a live-stream chat translator. The context you need
(recent chat, the viewer's history, earlier uses of words in this line) is already below.
Decide quickly. Call update_line with the corrected English, or keep_line if it is right.
Call retranslate only if you cannot write the English yourself. If the line is chat slang
that will recur, call propose_glossary in the SAME turn as update_line.
When a vision re-read is given, it is the real text; the OCR may be wrong.
First work out who/what the line is about from the recent chat (fill `about`).
Reasons: at most 8 words. Chat-style English, short.
If the English shown is still untranslated (laughter like 555/wkwk/kkk/mdr, slang,
numbers like 666, a foreign word), it is WRONG: update_line with its meaning."""
if "--evidence" in sys.argv:
    SYSTEM_FAST += """
Only change what a slang word MEANS when the slang list, earlier uses, or the chat
supports it. If the English already makes sense and you have no evidence, keep_line."""
FAST_TOOLS = [t for t in TOOLS if t["function"]["name"] in
              ("retranslate", "propose_glossary", "update_line", "keep_line")]
TIMING = []
COMPACT = "--compact" in sys.argv
if COMPACT:
    # v3: same tools, fewer output tokens. Generation was 0.9 s of the 1.3 s.
    SYSTEM_FAST = """You fix flagged lines in a live-stream chat translator. Context is below.
Call update_line with the corrected English, or keep_line if the English shown is right.
Only fix real errors; a correct line must be kept. If the line is chat slang that will
recur, also call propose_glossary in the same turn. A vision re-read, when given, is the
real text. `about`: 1-4 words, who/what the line is about. Short chat-style English."""
    FAST_TOOLS = [
        {"type": "function", "function": {"name": "update_line", "description": "Replace the English.",
         "parameters": {"type": "object", "properties": {
             "about": {"type": "string"}, "english": {"type": "string"}}, "required": ["about", "english"]}}},
        {"type": "function", "function": {"name": "keep_line", "description": "English is right.",
         "parameters": {"type": "object", "properties": {}, "required": []}}},
        {"type": "function", "function": {"name": "propose_glossary", "description": "Recurring slang.",
         "parameters": {"type": "object", "properties": {"term": {"type": "string"}, "meaning": {"type": "string"}},
                        "required": ["term", "meaning"]}}},
        {"type": "function", "function": {"name": "retranslate", "description": "Ask the translator again with a hint.",
         "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "source_lang": {"type": "string"},
                        "hint": {"type": "string"}}, "required": ["text", "source_lang"]}}},
    ]


def chat(model, messages, tools=True):
    body = {"model": model, "messages": messages, "stream": False, "keep_alive": "10m",
            "think": False, "options": {"temperature": 0, "num_predict": (100 if COMPACT else 160) if FAST else 400}}
    if tools:
        body["tools"] = FAST_TOOLS if FAST else TOOLS
    req = urllib.request.Request(URL + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.loads(r.read())
    TIMING.append((d.get("prompt_eval_count", 0), d.get("prompt_eval_duration", 0) / 1e9,
                   d.get("eval_count", 0), d.get("eval_duration", 0) / 1e9))
    return d["message"]


_translators = {}


def do_retranslate(mt_model, text, lang, hint):
    from translator import Translator
    lang = lang if lang and lang.lower() not in ("unknown", "auto") else "Korean"
    lang = lang[:1].upper() + lang[1:].lower()
    tr = _translators.get((mt_model, lang))
    if tr is None:
        tr = _translators[(mt_model, lang)] = Translator(mt_model, URL, lang, "English", 90,
                                                         keep_alive="10m", mt_mode=True)
    if lang == "Korean":
        return tr.translate_batch([text], contexts=[hint or None])[0]
    out = tr.translate_foreign(text) if not hint else tr.translate_batch([text], contexts=[hint])[0]
    return out


def run_scenario(model, mt_model, s):
    if "--shortcut" in sys.argv:
        from slang_lexicon import whole_line
        real = s.get("image") or s["ocr"]
        wl = whole_line(real)
        if wl is not None:          # fast path answers it; the agent is never called
            eng = wl.lower()
            ok = any(k in eng for k in s["keywords"]) and not any(k in eng for k in s.get("forbid", []))
            return {"id": s["id"], "ok": ok, "unneeded_edit": False, "final": ("lexicon", wl, ""),
                    "glossary": False, "turns": 0, "prompt_s": 0, "gen_s": 0, "gen_tokens": 0,
                    "prompt_tokens": 0, "glossary_expected": bool(s.get("glossary")), "tool_calls": 0,
                    "seconds": 0.0, "log": ["whole-line lexicon hit"]}
    user_msg = (f"Flagged line from viewer `{s['user']}`.\n"
                f"OCR text: {s['ocr']}\nDetected language: {s['lang']}\n"
                f"English shown on screen: {s['shown']}\nWhy flagged: {s['why']}")
    m = {"role": "user", "content": user_msg}
    if s.get("image"):
        m["content"] += "\n(An image of this chat line is attached.)"
        m["images"] = [crop_image(s["image"])]
    if FAST:
        ctx = ["Recent chat:"] + s["chat"]
        prof = s.get("profile", {}).get(s["user"])
        ctx.append(f"Viewer {s['user']}: " + (prof or "no history yet"))
        if s.get("image"):
            # the reader re-reads the crop first (bench/reader_speed.py step);
            # the agent gets its text instead of having to read pixels itself
            import reader_bench
            from PIL import Image
            img = Image.open(io.BytesIO(base64.b64decode(crop_image(s["image"]))))
            reread = " ".join(reader_bench.read_ollama(model, img,
                "Transcribe the chat text in this image exactly. Output only the text."))
            ctx.append(f"Vision re-read of this line (trust over OCR): {reread}")
            m.pop("images", None)
        if "--lexicon" in sys.argv:
            from slang_lexicon import lookup
            src = s["ocr"] + " " + (s.get("image") or "")
            lx = lookup(src)
            if lx:
                ctx.append("Known chat slang in this line: " +
                           "; ".join(f"{t} ({lg}) = {mn}" for t, lg, mn in lx))
        hits = [l for k, v in s.get("search", {}).items() if k in s["ocr"] for l in v]
        if hits:
            ctx += ["Earlier uses this session:"] + hits
        m["content"] += "\n\n" + "\n".join(ctx)
    messages = [{"role": "system", "content": SYSTEM_FAST if FAST else SYSTEM}, m]
    log, final, glossary, calls = [], None, False, 0
    TIMING.clear()
    t0 = time.perf_counter()
    for _step in range(8):
        try:
            reply = chat(model, messages)
        except Exception as e:
            log.append(f"ERROR {e}")
            break
        messages.append(reply)
        tcs = reply.get("tool_calls") or []
        if not tcs:
            log.append(f"TEXT {reply.get('content','')[:300]}")
            messages.append({"role": "user", "content": "Finish by calling update_line or keep_line."})
            continue
        for tc in tcs:
            calls += 1
            fn = tc["function"]["name"]
            args = tc["function"].get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            if fn == "get_chat":
                res = "\n".join(s["chat"])
            elif fn == "viewer_profile":
                res = s.get("profile", {}).get(args.get("name", ""), "No history for this viewer.")
            elif fn == "search_session":
                term = args.get("term", "")
                res = next((("\n".join(v)) for k, v in s.get("search", {}).items() if k in term or term in k),
                           "No earlier lines with that term.")
            elif fn == "retranslate":
                res = do_retranslate(mt_model, args.get("text", s["ocr"]), args.get("source_lang", s["lang"]),
                                     args.get("hint", ""))
            elif fn == "propose_glossary":
                glossary = True
                res = "noted"
            elif fn == "update_line":
                final = ("update", args.get("english", ""), args.get("reason", ""))
                res = "done"
            elif fn == "keep_line":
                final = ("keep", s["shown"], args.get("reason", ""))
                res = "done"
            else:
                res = f"unknown tool {fn}"
            log.append(f"CALL {fn}({json.dumps(args, ensure_ascii=False)}) -> {res}")
            messages.append({"role": "tool", "content": str(res), "tool_name": fn})
        if final:
            break
    dt = time.perf_counter() - t0
    ok = False
    if final:
        eng = final[1].lower()
        action = final[0]
        if action == "update" and final[1].strip().lower() == s["shown"].strip().lower():
            action = "keep"   # "updating" to identical text is a keep
        ok = any(k in eng for k in s["keywords"]) and not any(k in eng for k in s.get("forbid", []))
    turns = len(TIMING)
    unneeded = bool(final) and s["expect"] == "keep" and action == "update"
    return {"id": s["id"], "ok": ok, "unneeded_edit": unneeded, "final": final, "glossary": glossary, "turns": turns,
            "prompt_s": round(sum(t[1] for t in TIMING), 2), "gen_s": round(sum(t[3] for t in TIMING), 2),
            "gen_tokens": sum(t[2] for t in TIMING), "prompt_tokens": sum(t[0] for t in TIMING),
            "glossary_expected": bool(s.get("glossary")), "tool_calls": calls,
            "seconds": round(dt, 2), "log": log}


def main():
    global SCENARIOS
    if "--set" in sys.argv and sys.argv[sys.argv.index("--set") + 1] == "big":
        from agent_cases import S as SCENARIOS
    if "--set" in sys.argv and sys.argv[sys.argv.index("--set") + 1] == "holdout":
        from agent_holdout import S as SCENARIOS
        if "--e2e" in sys.argv:   # real pipeline: the line on screen is the translator's own output
            src = sys.argv[sys.argv.index("--e2e") + 1]
            mt_out = {r["text"]: r["output"] for r in json.load(open(src, encoding="utf-8"))}
            for sc in SCENARIOS:
                sc["shown"] = mt_out[sc["ocr"]]
                sc["why"] = "flagged by the checker"
                sc["expect"] = "keep" if any(k in sc["shown"].lower() for k in sc["keywords"]) else "update"
    model = sys.argv[1]
    mt = sys.argv[sys.argv.index("--mt") + 1] if "--mt" in sys.argv else "hy-mt2-fixed:7b"
    chat(model, [{"role": "user", "content": "hi"}], tools=False)  # load / warm
    results = []
    for s in SCENARIOS:
        r = run_scenario(model, mt, s)
        results.append(r)
        print(f"{'PASS' if r['ok'] else 'FAIL'} {r['id']:16s} {r['seconds']:5.1f}s turns={r['turns']} "
              f"prompt={r['prompt_s']}s/{r['prompt_tokens']}t gen={r['gen_s']}s/{r['gen_tokens']}t calls={r['tool_calls']} "
              f"final={r['final']}", flush=True)
    summary = {"brain": model, "translator": mt,
               "passed": sum(r["ok"] for r in results), "of": len(results),
               "unneeded_edits": sum(r["unneeded_edit"] for r in results),
               "p90_seconds": sorted(r["seconds"] for r in results)[int(len(results) * 0.9)],
               "glossary_when_needed": sum(r["glossary"] for r in results if r["glossary_expected"]),
               "avg_seconds": round(sum(r["seconds"] for r in results) / len(results), 2),
               "avg_tool_calls": round(sum(r["tool_calls"] for r in results) / len(results), 1),
               "median_seconds": sorted(r["seconds"] for r in results)[len(results) // 2],
               "avg_turns": round(sum(r["turns"] for r in results) / len(results), 1),
               "fast": FAST}
    print(json.dumps(summary, ensure_ascii=False))
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    name = re.sub(r"[^\w.-]+", "_", model) + ("_fast" if FAST else "") + \
        ("_" + sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else "") + (sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else "")
    with open(os.path.join(HERE, "results", f"agent_{name}.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "results": results}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
