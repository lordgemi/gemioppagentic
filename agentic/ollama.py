"""Minimal Ollama /api/chat client used by the reader and the agent."""
import base64
import io
import json
import math
import re
import threading
import time
import urllib.request

URL = "http://127.0.0.1:11434"

# The live path (reading + translating new lines) has priority on the GPU.
# While it works, FAST_PATH_IDLE is cleared and background calls (agent,
# learner) wait for it to be set again (at most `max_wait`), so a fix never slows new lines.
FAST_PATH_IDLE = threading.Event()
FAST_PATH_IDLE.set()

LAST_LOAD_S = 0.0      # time the last chat read spent loading the model (0 = it was ready)


def png_b64(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


class Preempted(Exception):
    """A background call was cut off because new chat lines needed the GPU."""


KEEP = "-1m"            # models stay in video memory until told otherwise


def chat(model, messages, tools=None, num_predict=160, logprobs=False,
         keep_alive=KEEP, timeout=60, url=URL, background=False, max_wait=3.0,
         max_restarts=4):
    """One /api/chat call, thinking off, temperature 0. Returns (message, info)
    where info has seconds, prompt/gen token counts and min token prob.

    background=True (agent, learner): waits while the live path is busy, and
    if new lines arrive DURING the call it is cut off (Ollama stops generating
    when the connection closes) and restarted once the lines are shown. New
    chat therefore never waits for the agent."""
    body = {"model": model, "messages": messages, "stream": bool(background), "think": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0, "num_predict": num_predict}}
    if tools:
        body["tools"] = tools
    if logprobs:
        body["logprobs"] = True
    data = json.dumps(body).encode()
    t0 = time.perf_counter()
    for _attempt in range(max_restarts + 1):
        if background:
            FAST_PATH_IDLE.wait(max_wait)
        req = urllib.request.Request(url + "/api/chat", data, {"Content-Type": "application/json"})
        try:
            d = _stream(req, timeout) if background else json.loads(
                urllib.request.urlopen(req, timeout=timeout).read())
            break
        except Preempted:
            continue
    else:
        raise Preempted("kept being pre-empted by new chat")
    lps = [t["logprob"] for t in (d.get("logprobs") or []) if t.get("token", "").strip()]
    info = {"seconds": time.perf_counter() - t0,
            "prompt_tokens": d.get("prompt_eval_count", 0),
            "gen_tokens": d.get("eval_count", 0),
            "min_prob": math.exp(min(lps)) if lps else None}
    msg = d.get("message") or {}
    if msg.get("content"):
        msg["content"] = re.sub(r"<think>.*?</think>", "", msg["content"], flags=re.S).strip()
    return msg, info


def _stream(req, timeout):
    """Read a streamed reply, merging chunks; give up (Preempted) the moment
    the live path needs the GPU."""
    content, calls, lps, last = [], [], [], {}
    r = urllib.request.urlopen(req, timeout=timeout)
    try:
        for raw in r:
            if not FAST_PATH_IDLE.is_set():
                raise Preempted()
            if not raw.strip():
                continue
            ch = json.loads(raw)
            m = ch.get("message") or {}
            if m.get("content"):
                content.append(m["content"])
            calls += m.get("tool_calls") or []
            lps += ch.get("logprobs") or []
            last = ch
    finally:
        r.close()
    out = dict(last)
    out["message"] = {"role": "assistant", "content": "".join(content)}
    if calls:
        out["message"]["tool_calls"] = calls
    out["logprobs"] = lps
    return out


def chat_lines(model, messages, on_line, num_predict=400, keep_alive=KEEP, timeout=30, url=URL):
    """Foreground streamed /api/chat: on_line(text) is called for every line
    of the reply the moment it is complete, so the caller can act on the
    first chat message while the model is still writing the rest.
    Returns (full text, seconds)."""
    body = {"model": model, "messages": messages, "stream": True, "think": False,
            "keep_alive": keep_alive, "options": {"temperature": 0, "num_predict": num_predict}}
    req = urllib.request.Request(url + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    global LAST_LOAD_S
    LAST_LOAD_S = 0.0
    t0, buf, full = time.perf_counter(), "", []
    r = urllib.request.urlopen(req, timeout=timeout)
    try:
        for raw in r:
            if not raw.strip():
                continue
            chunk = json.loads(raw)
            if chunk.get("load_duration"):
                LAST_LOAD_S = chunk["load_duration"] / 1e9
            piece = (chunk.get("message") or {}).get("content") or ""
            full.append(piece)
            buf += piece
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                if line.strip():
                    on_line(line)
    finally:
        r.close()
    if buf.strip():
        on_line(buf)
    return "".join(full), time.perf_counter() - t0


def tool_args(call):
    args = call.get("function", {}).get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    return args


def unload(model, url=URL):
    """Free a model's VRAM now (keep_alive 0)."""
    import json as _json, urllib.request as _rq
    req = _rq.Request(url.rstrip("/") + "/api/generate",
                      data=_json.dumps({"model": model, "keep_alive": 0}).encode(),
                      headers={"Content-Type": "application/json"})
    _rq.urlopen(req, timeout=15).read()


def gpu_share(models, url=URL):
    """How much of these loaded models sits in video memory (0-1), or None."""
    with urllib.request.urlopen(url.rstrip("/") + "/api/ps", timeout=5) as r:
        rows = [m for m in json.loads(r.read()).get("models", [])
                if m.get("name") in models or m.get("model") in models]
    size = sum(m.get("size", 0) for m in rows)
    return sum(m.get("size_vram", 0) for m in rows) / size if size else None


def free(models, url=URL):
    """Unload those of `models` that are loaded (asking for one that isn't
    would load it first)."""
    with urllib.request.urlopen(url + "/api/ps", timeout=3) as r:
        loaded = {m["name"] for m in json.loads(r.read()).get("models", [])}
    for m in models:
        if m in loaded:
            unload(m, url)
