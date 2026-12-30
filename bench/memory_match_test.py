"""Video memory tab: is each model's memory found, whatever the path of its
file looks like? Simulated processes, no AI. python bench/memory_match_test.py"""
import io, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentic import vram
R, T, S = "qwen3.5:4b", "hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M", "hy-mt3-fixed:1.8b"
SHA = {R: "a" * 64, T: "b" * 64, S: "c" * 64}
GB = vram.GB
def run(line, folder, late=0, ps_only=False):
    """line: how the command line is written; late: reads that fail first."""
    tries = {}
    def cmd(pid):
        tries[pid] = tries.get(pid, 0) + 1
        if ps_only or tries[pid] <= late or pid == 30: return ""
        return line.format(f=folder + "\\blobs\\sha256-" + SHA[{10: R, 20: T}[pid]], mm=folder + "\\blobs\\sha256-" + "d" * 64)
    class C:
        def sample(self): return int(12.1 * GB), {10: int(4.1 * GB), 20: int(6.6 * GB), 30: int(.4 * GB)}
    def urlopen(req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/api/ps"):
            return io.BytesIO(json.dumps({"models": [{"name": R, "size_vram": int(3.6 * GB)}, {"name": T, "size_vram": int(7 * GB)}]}).encode())
        m = json.loads(req.data)["model"]
        return io.BytesIO(json.dumps({"modelfile": f"# x\nFROM {folder}\\blobs\\sha256-{SHA[m]}\n"}).encode())
    vram.command_line, vram.Counters, vram.urllib.request.urlopen = cmd, C, urlopen
    got = {}
    mon = vram.Monitor("http://x", [R, T, S], lambda card, out: got.update(out), every=0.02)
    time.sleep(1.2); mon.stop()
    return [round(got.get(m, 0) / GB, 1) for m in (R, T, S)]
bad = 0
for name, a in {
    "plain path": ("llama-server.exe --model {f} --port 1 --mmproj {mm}", r"C:\Users\Ana\.ollama\models"),
    "space in the user name": ('llama-server.exe --model "{f}" --port 1 --mmproj "{mm}"', r"C:\Users\Ana Ruiz\.ollama\models"),
    "space, no quotes": ("llama-server.exe --model {f} --port 1", r"D:\AI models\ollama"),
    "-m and =": ('llama-server.exe -m "{f}" -c 12288', r"C:\Users\Ana Ruiz\.ollama\models"),
    "command line readable a bit later": ("llama-server.exe --model {f}", r"C:\o\models", 3),
    "command line never readable": ("", r"C:\o\models", 0, True)}.items():
    got = run(*a); ok = got[2] == 0 and 3.5 <= got[0] <= 4.2 and 6.5 <= got[1] <= 7.1; bad += not ok
    print("OK   " if ok else "WRONG", name, got)
print("all OK" if not bad else f"{bad} wrong")
