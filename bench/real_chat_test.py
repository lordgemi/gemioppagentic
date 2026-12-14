"""Real chat screenshots -> whole messages, as the app reads them.
Usage: python bench/real_chat_test.py [image ...]   (default: bench/real/*.png)"""
import glob, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
import config
from agentic import lines
from agentic.reader import VisionReader

paths = sys.argv[1:] or sorted(glob.glob(os.path.join(os.path.dirname(__file__), "real", "*.png")))
reader = VisionReader(config.VISION_MODEL)
reader.read_messages(Image.new("RGB", (60, 20)))            # load the model
for p in paths:
    img = Image.open(p).convert("RGB")
    groups = lines.group_messages(img, lines.find_bands(img))
    print(f"== {os.path.basename(p)}: {len(groups)} message groups")
    for g in groups:
        tag = "SKIP cut" if g["cut_top"] or g["cut_bottom"] else f"{len(g['bands'])} line(s)"
        if tag.startswith("SKIP"):
            print(f"  [{tag}] y={g['top']}-{g['bottom']}")
            continue
        t = time.perf_counter()
        found, conf, _ = reader.read_messages(lines.crop_group(img, g))
        dt = time.perf_counter() - t
        for name, msg in found:
            print(f"  [{tag}, {dt:.2f}s] {name} :: {msg}")
