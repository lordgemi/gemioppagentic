"""What can hold chat back? Spam that makes the vision model loop, and text
changing at the bottom of the capture box (the site's own input field)."""
import os, sys, time, types, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image, ImageDraw, ImageFont
import config
from agentic import reader, lines
F = ImageFont.truetype("malgun.ttf", 14)
B = ImageFont.truetype("malgunbd.ttf", 14)


def chat(msgs, w=340, footer=(), h=None):
    """Draw a dark chat: [(name, colour, text)], wrapped like a website."""
    rows = []
    for name, col, text in msgs:
        x, first, cur = B.getlength(name + ": "), True, ""
        for ch in text + "\n":
            if ch == "\n" or x + F.getlength(cur + ch) > w - 16:
                rows.append((name if first else None, col, cur)); first, x, cur = False, 0, ""
            if ch != "\n":
                cur += ch
        rows.append(None)
    hh = sum(20 if r else 8 for r in rows) + 24 * len(footer) + 12
    im = Image.new("RGB", (w, hh), "#18181b"); d = ImageDraw.Draw(im); y = 6
    for r in rows:
        if r is None:
            y += 8; continue
        x = 8
        if r[0]:
            d.text((x, y), r[0], font=B, fill=r[1]); x += B.getlength(r[0]); d.text((x, y), ": ", font=F, fill="#efeff1"); x += F.getlength(": ")
        d.text((x, y), r[2], font=F, fill="#efeff1"); y += 20
    for t in footer:
        d.text((8, y), t, font=F, fill="#adadb8"); y += 24
    if h and h < hh:
        im = im.crop((0, hh - h, w, hh))
    return im


N = [("maria_g", "#ff69b4", "hola a todos"), ("kr_fan", "#1e90ff", "오늘 방송 재밌다"),
     ("luquitas", "#daa520", "que buena jugada")]


def spam():
    r = reader.VisionReader(config.VISION_MODEL, config.OLLAMA_URL)
    cases = {"normal": "vamos con todo", "jaja": "ja" * 150, "kkk": "ㅋ" * 160, "5555": "5" * 200,
             "words": "GOL " * 60, "emoji": "🔥" * 60, "copypasta": "vamos equipo si se puede " * 14}
    for name, text in cases.items():
        im = chat(N + [("spammer", "#00ff7f", text), ("ana", "#ff4500", "buenas noches")])
        b = lines.find_bands(im); t = time.time(); first = []
        try:
            found, _ = r.read_region(im, len(b), lambda i, m: first.append(time.time() - t))
            out = [(m["name"], len(m["text"])) for m in found]
        except Exception as e:
            out = repr(e)
        print(f"{name:10} lines={len(b):2} total={time.time()-t:5.2f}s first msg={first[0] if first else -1:.2f}s", out[-3:], flush=True)


TALK = [("maria_g", "hola a todos"), ("kr_fan", "오늘 방송 재밌다"), ("luquitas", "que buena jugada"),
        ("ana", "buenas noches"), ("pedro", "que juego es este"), ("minsu", "이거 진짜 웃기네"),
        ("rosa", "saludos desde mexico"), ("diego", "me encanta este mapa"), ("jihoon", "화이팅 하세요"),
        ("carla", "cuando es el proximo directo"), ("tomas", "ese jefe es muy dificil"),
        ("sara", "acabo de llegar"), ("hyun", "배고프다 뭐 먹지"), ("leo", "no entiendo nada")]
COL = ["#ff69b4", "#1e90ff", "#daa520", "#ff4500", "#9acd32", "#ba55d3"]


def typing():
    import pipeline_demo
    from agentic.pipeline import AgenticPipeline
    app = types.SimpleNamespace(settings=pipeline_demo.StubSettings(), overlay=pipeline_demo.StubOverlay(), stop_evt=threading.Event())
    p = AgenticPipeline(app)
    msgs = [(n, COL[i % len(COL)], t) for i, (n, t) in enumerate(TALK)]
    idle = "Send a message"
    box = [idle] * 4 + ["muy", "muy bueno", "muy bueno gracias amigo", "muy bueno gracias amigo", idle, idle]
    bad = 0
    for k, typed in enumerate(box):
        n = len(p.session.lines)
        p.process_frame(chat(msgs[:5 + k], footer=("Followers-Only Chat", typed), h=210))
        while p._pending: time.sleep(0.05)
        got = [e["source"] for e in p.session.lines]
        ok = TALK[4 + k][1] in got and not any("muy bueno" in g for g in got)
        bad += not ok
        print(f"-- frame {k}: field {typed!r}, +{len(got)-n} shown, newest message shown: {ok}", flush=True)
    print("RESULT", "all shown on time" if not bad else f"{bad} frames late or wrong", "| floor y:", getattr(getattr(p, "floor", None), "y", None))


def floor():
    """The floor logic alone, with made-up lines (no AI)."""
    f = lines.ChatFloor(); H = 20
    def fr(first, n, foot): return ([(i * H, i * H + 12) for i in range(n + len(foot))], [f"m{first+i}" for i in range(n)] + list(foot))
    print("learned after scrolls:", [f.cut(*fr(i, 6, ("bar", "field"))) for i in range(4)], "expect [8, 8, 6, 6]")
    print("typing:", f.cut(*fr(4, 6, ("bar", "typed text"))), "expect 6")
    print("bar gone, chat uses the space:", [f.cut(*fr(i, 8, ())) for i in (5, 6, 7)], "ends at 8")
    g = lines.ChatFloor()
    print("no footer:", {g.cut(*fr(i, 7, ())) for i in range(30)}, "expect {7}")


if __name__ == "__main__":
    {"spam": spam, "typing": typing, "floor": floor}[sys.argv[1]]()
