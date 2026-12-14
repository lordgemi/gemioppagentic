"""One-command check for a new PC (e.g. the RTX 5080): speed, reading accuracy
and agent accuracy, saved with the detected GPU so profiles can be tuned
from real numbers. Takes ~10 minutes; opens no windows.

usage (from the app folder):
    .venv\\Scripts\\python.exe bench\\gpu_check.py
Compare with the 6900 XT reference: new line 0.63 s (agent busy) / 0.54 s
(idle), reader 95.0 %, agent 53/54.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
PY = sys.executable
ENV = dict(os.environ, PYTHONUTF8="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True")


def run(args, timeout=1800):
    t0 = time.time()
    p = subprocess.run([PY] + args, cwd=ROOT, env=ENV, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.stdout + p.stderr, time.time() - t0


def main():
    import gpu_profile
    prof = gpu_profile.current()
    print(f'GPU: {prof["gpu"]["name"]} ({prof["gpu"]["vram_gb"]} GB), profile {prof["name"]}', flush=True)
    out = {"gpu": prof["gpu"], "profile": prof["name"], "when": time.strftime("%Y-%m-%d %H:%M")}

    print("1/3 speed (new line on screen, agent off/on)...", flush=True)
    text, _ = run(["bench/speed_probe.py"])
    out["speed"] = [l for l in text.splitlines() if l.startswith("agent O")]
    print("\n".join(out["speed"]), flush=True)

    print("2/3 reading accuracy (320 lines, 19 languages)...", flush=True)
    text, secs = run(["bench/reader_route.py", "collect", "vlm", "qwen3.5:4b", "--scale", "2", "--trim"])
    sys.path.insert(0, HERE)
    from reader_route import RES, sub_sim, truth
    T = truth()
    V = json.load(open(os.path.join(RES, "route_vlm_qwen3.5_4b_x2.0_trim.json"), encoding="utf-8"))
    acc = [sub_sim(m, V["lines"][s][i]["text"]) for s, rows in T.items() for i, (u, m, *_r) in enumerate(rows)]
    out["reader"] = {"accuracy": round(sum(acc) / len(acc), 4), "s_per_line": round(V["meta"]["wall_s"], 3)}
    print(out["reader"], flush=True)

    print("3/3 agent (54 scenarios)...", flush=True)
    text, _ = run(["bench/agent_bench.py", "qwen3.5:4b", "--fast", "--lexicon", "--shortcut", "--set", "big",
                   "--mt", "hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M", "--tag", "_gpucheck"])
    summ = [l for l in text.splitlines() if l.startswith("{")]
    out["agent"] = json.loads(summ[-1]) if summ else {"error": text[-500:]}
    print({k: out["agent"].get(k) for k in ("passed", "of", "avg_seconds", "median_seconds")}, flush=True)

    name = re.sub(r"[^\w.-]+", "_", prof["gpu"]["name"])
    path = os.path.join(HERE, "results", f"gpu_check_{name}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"saved {path}", flush=True)


if __name__ == "__main__":
    main()
