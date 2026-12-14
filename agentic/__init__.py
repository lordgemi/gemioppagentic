"""GemiOppagentic: the agentic chat pipeline.

Fast path (every line, ~0.55 s to screen):
    lines.find_bands -> reader (vision model) -> viewers.split -> slang shortcut
    -> translator -> overlay
Agent lane (only lines with a warning sign, after they are already on screen):
    flagger -> agent quick fix (~1.3 s) -> deep fix with self-check (<= 8 s)
    -> overlay update marked with a pencil; slang it learns goes to the
    learner, which tests every entry and reverts the ones that make things worse.
"""
