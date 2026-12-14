"""Learning-loop check: a correct slang entry must be KEPT (and fix earlier
lines), a wrong one must be REVERTED. Uses a throwaway glossary file in the
scratch folder given as argv[1], never the app's channels/ folder."""
import os
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from pipeline_demo import StubOverlay, StubSettings  # noqa: E402


def main():
    from agentic.pipeline import AgenticPipeline
    app = types.SimpleNamespace(settings=StubSettings(), overlay=StubOverlay(), stop_evt=threading.Event())
    p = AgenticPipeline(app)
    p.learner.path = os.path.join(sys.argv[1], "learner_demo_glossary.json")
    p.learner.data = {"learned": {}, "rejected": {}}
    chat = [("jomar_ph", "lods nanalo ka", "Tagalog", "Lods, you won"),
            ("kuya_ben", "petmalu idol", "Tagalog", "Shy idol"),
            ("jomar_ph", "grabe ang galing mo", "Tagalog", "You're so good!"),
            ("ate_mae", "petmalu talaga yung clutch", "Tagalog", "The clutch was really shy"),
            ("kuya_ben", "petmalu lodi", "Tagalog", "Shy idol")]
    entries = [p.session.add(user=u, source=s, lang=l, lang_sure=True, english=e, reader_conf=1.0,
                             mt_conf=None, how="translator") for u, s, l, e in chat]
    for e in entries:
        p.viewers.note(e["user"], e["lang"], e["source"])
    p.learner.propose("petmalu", "amazing, awesome (Filipino slang, 'malupit' reversed)", entries[1])
    p.learner.propose("grabe", "stupid", entries[2])            # wrong on purpose
    t0 = time.time()
    while (not p.learner.q.empty() or p.learner.pending) and time.time() - t0 < 180:
        time.sleep(1)
    print("LEARNED", p.learner.data["learned"])
    print("REJECTED", p.learner.data["rejected"])


if __name__ == "__main__":
    main()
