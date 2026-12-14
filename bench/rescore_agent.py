"""Re-apply agent_bench's current scoring to saved results (after scorer fixes)."""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agent_bench import SCENARIOS
S = {s["id"]: s for s in SCENARIOS}
for f in glob.glob(os.path.join(os.path.dirname(__file__), "results", "agent_*.json")):
    d = json.load(open(f, encoding="utf-8"))
    n = 0
    for r in d["results"]:
        s, fin = S[r["id"]], r["final"]
        ok = False
        if fin:
            action, eng = fin[0], fin[1].lower()
            if action == "update" and eng.strip() == s["shown"].strip().lower():
                action = "keep"
            ok = action == s["expect"] and any(k in eng for k in s["keywords"]) and not any(k in eng for k in s.get("forbid", []))
        r["ok"] = ok; n += ok
    d["summary"]["passed"] = n
    json.dump(d, open(f, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(d["summary"]["brain"], n, "/", len(d["results"]))
