# GemiOppagentic — plan

Copy of GemiOppa (gunz-korean-overlay) made 2026-12-13. The original is untouched.
Goal: an NVIDIA local-AI showcase. Watching a bilingual stream (Twitch, SOOP, ...)
by dragging a box over its chat, with an AGENT that checks and fixes translations.

## Architecture

```
FAST PATH  (every line, ~150 ms)  — unchanged pipeline, not agentic
  screen region -> PaddleOCR -> names/abbrev protect -> Kiwi spacing
  -> glossary hints -> hy-mt2 7B -> overlay

AGENT      (doubtful lines only, ~1-3 s, background)
  vision-language model (sees the chat crop) + tools
  -> re-reads, works out context, retranslates with a hint
  -> fixes the line IN PLACE (marked ✎) and learns per-channel slang
```

Agentic test: goal not steps / model picks tools / loops on results / self-corrects.

## Agent tools
- look(line_id)              crop of that line's pixels -> the VLM reads it itself
- get_chat(before, after)    nearby lines incl. @mentions / "Replying to" headers
- detect_language(text)      cheap guess + confidence
- viewer_profile(name)       fuzzy-matched history of a viewer's languages
- retranslate(line, hint)    hy-mt2 again with ONE targeted hint (the method that worked before)
- back_translate(english)    sanity check
- update_line(id, text, why) replace on overlay, ✎ + hover reason
- propose_glossary(term, meaning, evidence) + run_tests()  keep only if tests pass, else revert

## Steps
0. Setup: own venv, own app name/settings, DISABLE self-updater (it pulls
   lordgemi/gemioppa and would overwrite this copy).
1. Bake-off: install a VLM, run ~25 real chat screenshots through
   (a) current pipeline and (b) VLM-only read+translate. Score accuracy,
   invented/missed lines, latency. Decides how much the VLM does.
2. Multi-language chat: per-line language detect, skip lines already in
   English, language tag per line, Twitch + SOOP "name: message" parsing.
3. Overlay: update_line + ✎ hover note.
4. Agent loop: flagging rules (looks_unreliable, unknown words, "it"-subject,
   back-translation mismatch, user "?" click) -> VLM agent with tools above.
5. Learning: viewer profiles + per-channel glossary with test/revert.
6. Showcase: live trace panel, before/after score on recorded chat captures,
   GPU telemetry.

## Vision model candidates (checked on ollama.com 2026-12-13)
Must fit next to hy-mt2 7B (4.6 GB), so ≲ 9 GB, and support vision + tools.
- qwen3.5:9b   6.6 GB  newer general multimodal, tools + thinking
- gemma4:12b   8.0 GB  newest Gemma, tools + thinking
- qwen3-vl:8b  6.2 GB  dedicated vision-language, OCR-strong, older (~1 yr)
Too big for 16 GB: qwen4 (37 GB), qwen3.8 27b (18 GB), gemma4 26b/31b, inkling-2-mini (19 GB).
No public benchmark covers Korean/Japanese chat OCR → the bake-off picks the winner.

Hugging Face check (same day):
- Qwen4-35B-A3B (newest, 1 day old): MoE, only runs on 16 GB VRAM by offloading
  experts to RAM/SSD (unsloth: 3-bit needs ~18 GB RAM; this PC has 16 GB RAM).
  Has a documented multilingual "leakage" problem (stray Chinese/English in
  Korean/Japanese output; community LoRA LPFchan/...-Multilingual-Fix-LoRA).
  → not for v1; revisit on the 5080 PC if it has lots of RAM.
- Dedicated OCR VLMs (possible READER beside/instead of PaddleOCR):
  baidu/Unlimited-OCR-2 (3B, MIT, GGUF exists), datalab-to/chandra-ocr-2
  (5B, Qwen3.5-based, OpenRAIL licence — check terms if sold),
  openbmb/MiniCPM-OCR-1.0 (1B), xiaomi-research/Xiaomi-OCR-0 (0.9B), glm-ocr.
  Prefer GGUF builds; avoid trust_remote_code where possible.
- Any HF GGUF runs in Ollama: `ollama pull hf.co/<user>/<repo>:<quant>`.

Bake-off = two contests:
  READER: PaddleOCR (current) vs Unlimited-OCR-2 vs one ~1B OCR model
  AGENT BRAIN: qwen3.5:9b vs gemma4:12b vs qwen3-vl:8b

## FIRST BUILD (14 Dec 2026): what exists now
Run: `.venv\Scripts\python.exe main.py` (own venv, Python 3.11). `PIPELINE = "agentic"` in
config.py; `"classic"` brings back GemiOppa's Paddle path. Self-updater is OFF (updater.py).

agentic/  lines.py (find chat lines, pixel-hash so scrolled lines aren't re-read, skip
          lines cut off at the edge) | reader.py (qwen3.5:4b, 2x zoom, 2 in parallel,
          optional Paddle second opinion) | viewers.py (name copied, fuzzy viewer match,
          language history) | langid.py (script + lingua) | session.py | flagger.py
          (warning signs) | agent.py (quick fix -> back-translate self-check -> deep tool
          loop; update_line refused until verified) | learner.py (test-and-revert,
          per-channel glossary in channels/<CHANNEL>.json, re-fixes earlier lines) |
          ollama.py (GPU priority: new lines first, agent waits) | pipeline.py
gui.py    rows fixed in place with a pencil + hover note; "agent trace" window with
          live counters (flagged / fixed / kept / deep / learned / rejected)
slang_lexicon.py  whole-line answers ('ههههه والله' -> "lol, I swear"), learned entries merged
translator.py     logprobs -> translator confidence; Hy-MT3 prompt-leak stop

Verified headless (bench/pipeline_demo.py, bench/learner_demo.py):
- scrolling 3 stacked Twitch screenshots: 21 lines in 15 languages shown; warm frames
  1.4-2.3 s for 1-3 new lines while the agent works (target 0.55 s/line: next to optimize)
- agent: misread Thai "เช็กมากครับ" -> deep fix -> "Very good, man!"; misread Korean kept
  correctly after a 10 s deep fix; no wrong edit on a correct Thai line (after the fix)
- learner: "petmalu = amazing" KEPT and re-fixed an earlier line; "grabe = stupid" REVERTED
Speed pass (same day, bench/speed_probe.py; median time until a NEW line is on screen):
  agent idle  1.10 s -> 0.54 s | agent busy 1.34 s -> 0.81 s | burst of 7 lines 5.6 s -> 1.9 s
  How: each line is translated while the next is read and shown as soon as it's ready
  (was: read all, translate all, show all); agent calls stream and are cut off the
  moment new chat arrives, then resume (requeued, max 2 retries); language detector
  preloaded (lingua took 1.65 s on first use). Stage costs: find/crop/hash 11 ms for 8
  lines (Python is not the bottleneck; Rust would save ms, not seconds), read 0.18 s,
  translate 0.10-0.12 s. Two reads in parallel = no faster than serial on one model.
  Left on the table: Ollama server settings (flash attention, parallel slots) and, on
  the 5080, speculative decoding / NVFP4 via llama.cpp or TensorRT-LLM.
Known gaps: judge often says "same";
deep fix can exceed its 8 s budget by one step; username lost when the reader drops it;
the settings window has no controls yet for the new options (edit config.py / settings.json).

## DECISION TABLE v2 (2026-12-14 evening; bigger tests, 6900 XT; re-measure on the 5080)

Tests: 320 chat lines in 19 languages (40 Twitch/SOOP screenshots, Qt-rendered so Thai/
Arabic/Hindi shape correctly); 54 agent scenarios + 20 held-out ones with unseen slang;
104 translation lines in 19 languages. Translation scores are Claude's 0-2 judgement.

| Role | Pick | Gaming / low VRAM | Score | Speed | VRAM |
|---|---|---|---|---|---|
| Reader (every line) | **qwen3.5:4b, line crop at 2x zoom** | same | **95.3%** of message text, 16/19 languages 93-100% | 0.33-0.36 s/line; 8-line burst 1.55 s with parallel requests | 3.1 GB* |
| Username | copied as read, never translated | same | right viewer 99.7% (fuzzy match to viewers seen) | 0 | 0 |
| Slang dictionary | `slang_lexicon.py` (~90 terms, 15 langs) | same | lines made only of slang answered directly | 0 ms | 0 |
| Translator | **Hy-MT3 7B** | Hy-MT3 1.8B | 80% (Ko 88%, other 75%) / 66% | 0.18 / 0.10 s | 5.8 / 2.2 GB |
| Agent (flagged lines) | **qwen3.5:4b** + dictionary + shortcut | same | 53/54 main set; held-out slang ~coin-flip (see below) | 0.9 s avg, 1.24 s median | 3.1 GB* |
| **Whole stack** | 4b + Hy-MT3 7B (+Paddle optional) | 4b + Hy-MT3 1.8B | | | **~8.9 / 5.4 GB** |

*one qwen3.5:4b serves the reader and the agent.

### What changed vs v1 and why
- Vision reads EVERY line now (no language hard-coding). 2x zoom took the 4b from 91% to 95%.
  PaddleOCR + any routing rule never beat vision-alone: Paddle is confidently wrong when it
  silently skips a script it can't read, and drops accents / reads lmao as Imao.
  Paddle stays only as an optional 16 ms second opinion (disagreement = flag for the agent).
  An image-seeing judge on disagreements: 95.3% -> 95.8% for +0.4 s on 37% of lines: not worth it live.
  A text-only judge made it WORSE (89.9%): it guessed and even translated.
- Vision weak spot: Korean consonant chat (ㅋㅋ->33333, ㅠㅠ->TT) and look-alike Hangul (Korean 85.5% vs Paddle 92%).
- Agent on 54 scenarios: 4b 38/54 -> +dictionary 46/54 -> +whole-line shortcut and
  "untranslated slang is wrong" rule 53/54. 2b: 35/54 (knows the meaning, writes the wrong English). 9b: not run (see shutdowns).
- Held-out unseen slang, real pipeline (Hy-MT3 output -> agent): ~2 better, ~3 worse of 20.
  "Only edit with evidence" in the prompt didn't change it. => fix belongs in the FLAGGER:
  only send lines with concrete signals (reader disagreement, translator low logprob,
  untranslated output, dictionary hit, answer-shaped output, Korean dropped subject).
- Translator (104 lines): Hy-MT3 7B 80% | hy-mt2 7B 74% | Hy-MT3 1.8B 66% | PLaMo 3 Translate
  8B + glossary ~74% non-Korean but weak Korean | PLaMo 2B 47% -> 69% with glossary (non-Ko).
  Hunyuan models ignore dictionary hints; PLaMo's native glossary uses them.
  Fixed: Hy-MT3 7B leaked "English (casual, natural):" -> stop on blank line (translator.py).
- Latin-script languages (es/pt/fr/de/it/pl/tr/vi/id/tl): reader 99-100% (Vietnamese 99.5%);
  translator Hy-MT3 7B 75%, weakest on Tagalog ("shoutout naman po", "ang kulit").

### PC shutdowns (14 Dec 11:42 and 19:19)
Both within minutes of starting qwen3.5:9b + Hy-MT3 7B together (heaviest load). No crash
dump / Kernel-Power 41 / GPU error; same as 21 Nov. Load is the trigger, hardware/power the
cause. 9b runs skipped. Not a concern for the 4b stack so far.

### Next levers (researched 2026-12-14)
- llama.cpp MTP speculative decoding for Qwen3.5 (`--spec-type draft-mtp`, since May 2026):
  reported 33-72% faster generation; generation is ~70% of the agent's 1.3 s. Ollama: not yet.
- NVFP4 on the 5080 (Blackwell FP4): PLaMo ships NVFP4 builds; Qwen3.5 NVFP4 via vLLM/TRT-LLM.
- Prompt-prefix caching: agent re-reads ~830 prompt tokens each call (0.33 s); a dedicated
  slot (llama-server `--parallel`, `cache_prompt`) should cut most of it.
- Translator confidence (logprobs) as the flag signal; COMET-Kiwi QE as an option (non-commercial licence).
- Grow the dictionary + the agent's per-channel learned glossary (the real fix for unseen slang).

### v1 results (10 scenarios / 24 screenshots) kept for reference

| Role | Pick (full) | Pick (gaming / low VRAM) | Score | Speed | VRAM |
|---|---|---|---|---|---|
| Reader, Korean + Latin lines | PaddleOCR (current) | same | 97% Ko, 96-100% Latin | 0.13 s / frame | ~0 (ONNX) |
| Reader, Japanese/Chinese lines | qwen3.5:4b, line crop | same | 99.5% Ja / 96% Zh | 0.32 s / line | 3.1 GB* |
| => combined reader | | | **97.3%** (Paddle alone 91.6%) | | |
| Translator | **Hy-MT3 7B** | Hy-MT3 1.8B (hy-mt3-fixed:1.8b) | 82% / 70% | ~0.2 s / 0.1 s | 5.8 / 2.2 GB |
| Agent brain (fast mode) | **qwen3.5:4b** | same | 9/10 scenarios | **1.3 s** / flagged line | 3.1 GB* |
| **Whole stack** | Paddle + Hy-MT3 7B + qwen3.5:4b | Paddle + Hy-MT3 1.8B + qwen3.5:4b | | | **8.9 GB / 5.4 GB** |

*qwen3.5:4b does both the CJK re-read and the agent: one model, loaded once.

### Everything tested
Translator (49 lines, scored 0-2 by Claude, not a native speaker):
  hy-mt2 7B 79% | hy-mt2 1.8B 61% | Hy-MT3 7B 82% | Hy-MT3 1.8B 70%
  Hy-MT3 7B fixes slang (킹받네, 草, 这把稳了) but ignores prev-line context (he/it) —
  the agent covers that. Hy-MT3 1.8B needed a template fix (bench/Modelfile.hy-mt3-1.8b).
Reader, whole chat box: Paddle 91.6% 0.13s | qwen3.5:9b 93.6% 1.76s | gemma4:12b 93.3% 1.79s |
  glm-ocr 79% 0.58s | qwen3-vl:8b 51% 15s (default tag is thinking-only; dropped)
Reader, 1-line crops: qwen3.5:9b 95.4% 0.45s | 4b 92.7% 0.32s | 2b 90.4% 0.20s |
  glm-ocr 80% 0.13s | Xiaomi-OCR-0 75% 0.13s | Unlimited-OCR-2: Ollama can't run it (HTTP 500)
Agent, original multi-turn loop: qwen3.5:9b 8/10 11.7s | gemma4:12b 4/10 7.4s | qwen3-vl:8b 0/10
Agent, fast v1 (prefetched context): 9b 6/10 1.6s | 4b 5/10 0.9s | 2b 3/10 0.7s
Agent, fast v2 (+vision re-read first, +`about` field): 9b 7/10 1.9s | **4b 9/10 1.3s**

### Speed-ups applied (keep doing this for every new model/step)
- Reader: crop only the NEW lines instead of the whole chat box (1.76 s -> 0.4 s AND more
  accurate); only Japanese/Chinese lines go to the vision model, everything else stays on Paddle.
- Agent: put the cheap context (recent chat, viewer history, earlier uses of the words)
  in the first message -> 1 model turn instead of ~5 (11.7 s -> 1.3 s); only 4 tools;
  8-word reasons; output capped at 160 tokens.
- Agent accuracy back up: reader re-reads the crop BEFORE the agent; agent must state
  who/what the line is about (`about`), which fixed he/it.
- Slang learning (propose_glossary) moves to a slower background pass; it doesn't need
  to be instant.
Next levers: keep models warm (keep_alive), parallel Ollama slots for chat bursts,
and re-measure everything on the 5080.

## VRAM budget (16 GB, 6900 XT now / RTX 5080 later)
hy-mt2 7B ~4.6 GB + VLM 8B ~6-7 GB + context ~1-2 GB ≈ 12-13 GB.
