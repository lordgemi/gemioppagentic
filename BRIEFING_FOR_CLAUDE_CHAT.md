# GemiOppagentic: briefing for answering questions about the project

Paste this whole file into a new Claude chat. It explains what GemiOppagentic is, how it works, what makes it agentic, the measured results, the design decisions and the known limits. It was written on 16 Dec 2026 at the end of the build session.

## 1. What it is, and why it exists

- **What:** GemiOppagentic is a Windows desktop app that live-translates the chat of a foreign live stream. It works on Twitch, SOOP, Kick, YouTube or any site. The user drags a box over the chat area on screen; the app reads that area with AI and shows an English overlay beside it.
- **Why:** it was built for a video showcasing **NVIDIA GPU capabilities for agentic local AI**. Everything runs locally on the GPU: no cloud, no API keys, no paid tokens.
- **Origin:** it is an agentic rebuild of an earlier app, GemiOppa, a screen-OCR chat translator for a Korean game. The original app is untouched; this is a separate copy.
- **Showcase machine:** a PC with an **RTX 5080 (16 GB)**. Development and all measurements so far were on an AMD RX 6900 XT (16 GB), so numbers on the 5080 should be equal or better. The 5080 hasn't been measured yet.
- **Code:** https://github.com/lordgemi/gemioppagentic (public). The installer is a one-click **GemiOppagentic-Setup.exe** on the repo's Releases page (v0.1.0). It downloads Python packages, Ollama and the models (about 18 GB) and adds shortcuts.

## 2. The models, all local, run through Ollama

| Role | Model | VRAM |
|---|---|---|
| Reads the chat from the screenshot, and is the agent's "brain" | **qwen3.5:4b** (a vision + tool-calling model) | ~3.6 GB |
| Translates | **Hy-MT3 7B** (Tencent's translation model, Q4_K_M) | ~7.0 GB |
| Gaming-mode translator (smaller) | Hy-MT3 1.8B (custom template "hy-mt3-fixed:1.8b") | ~2.8 GB |

- **Normal mode:** about **10.6 GB of VRAM**. **Gaming mode:** about 6.4 GB.
- **8 GB cards:** not supported yet (deliberately postponed).
- **Ollama settings** applied by the installer: flash attention on, 3 parallel requests.
- **How these models were chosen:** a bake-off of the newest models on Ollama and Hugging Face (Dec 2026), scored on 320 rendered chat lines in 19 languages and 54 agent scenarios:
  - **Translators:** Hy-MT3 7B scored best (~80% on hand-scored lines), ahead of hy-mt2 7B (~74%) and Hy-MT3 1.8B (~66%).
  - **Agent:** qwen3.5:4b beat the 9B in the fast setup (53/54 scenarios) and is quicker.
  - **Dropped:** qwen3-vl:8b (slow, needs a thinking mode), gemma4:12b (weak agent), and several OCR-only models (weak on Korean).
- **Hardware caution:** loading a 9B model together with the 7B translator was linked to two unexplained shutdowns on the dev PC, so that combination is avoided there.

## 3. How it works: two lanes

### Fast lane: every message, fixed steps, NOT agentic
1. **Capture** the chosen screen area every 1–2 s.
2. **Find new lines.** Each text line gets a pixel fingerprint, so lines already read are skipped (about 0.01 s). Emotes and badges are left out of the fingerprint, so animated emotes don't look like new chat. The search starts at the bottom of the box, passes over anything at the very bottom that never changes (e.g. Twitch's "Followers-Only Chat" bar), and stops at the first line already read. Chat only grows at the bottom, so everything above that line is old.
3. **Vision AI reads the new part in one go** (qwen3.5:4b, about 1 s). It sees everything below the last read line, plus context reaching up to the start of the previous message. It returns one row per chat message (`username | colour | message`) and decides by itself:
   - where messages start and end, including wrapped lines;
   - which marks are badges, including letter badges like "VI" and emoji badges;
   - which lines are reply quotes ("Replying to @x: …");
   - which messages are emote-only, and which lines are system notices.
   Its output is streamed: each message is handled as soon as the model has written it.
4. **Clean-up rules:**
   - **Cache:** repeated text is translated once.
   - **Duplicates:** messages already shown are skipped.
   - **Completion:** a message read while still scrolling in is completed in place later ("…para que" → "…para que veas").
   - **Fragments:** a piece of a long message that poses as its own message is dropped.
   - **Reply quotes:** a line is only dropped as a quote when **two signals agree** (the model labels it a quote AND the text reads like one).
5. **Translate** with Hy-MT3 7B (about 0.3 s). Lines already in English are skipped. A slang dictionary handles lines that are pure slang ("55555", "wkwk") instantly.
6. **Show on the overlay.** Each username appears in **its colour from the original chat**, so you can match a translation with its original. The colour is sampled from the pixels, matched to messages in order, checked against name width, and voted per user over the session.

From a message appearing in chat to its English on screen takes about 1–2 s. The very first screen takes 4–8 s, because it reads up to 18 lines at once.

### Agent lane: only doubtful lines, in the background, AGENTIC
1. **Warning signs flag a line.** These are fixed rules: words still untranslated, the translator unsure (from token confidence), a Korean sentence with no subject, a slang word not reflected in the translation, an answer-shaped output, a line too short to tell the language.
2. **The agent decides** (qwen3.5:4b with tool calling). It gets a goal, "make this line correct", not steps. Quick decision: keep the line, fix it, or investigate. About 1.3 s.
3. **It checks its own answer.** Before it may change a line, it must translate its English back into the original language and confirm the meaning matches. The app refuses a change that wasn't checked.
4. **Deep investigation.** If unsure, it loops and chooses its own tools:
   - look at earlier chat
   - check a viewer's language history
   - search this session for the same word
   - re-read the line's pixels zoomed in
   - ask the translator again with a hint (e.g. "replying to fost2003")
   - back-translate
   It goes up to 7 steps within an 8 s budget.
5. **Fix in place.** The overlay line changes and gets a ✎ pencil mark; hovering shows why. Edits that don't change the meaning (a full stop, "hi" → "hello") are counted as "kept", not "fixed".
6. **Learns the channel's slang.** When it sees recurring slang, it proposes a meaning, tests it on earlier lines, and **keeps it only if it helped and broke nothing**, otherwise it **undoes it**. Kept entries are saved per channel and re-fix earlier lines. It's done as a slower background pass.
7. **Agent trace window:** a live table (Time | Message | Step | Detail) shows every flag, tool choice, check, fix, keep, learned and reverted slang, with counters at the top. This is the on-stage proof that it's an agent.

The agent steps aside for new chat (new lines always have priority on the GPU), and retries a paused line up to 5 times.

### Why the agent lane counts as "agentic" (the 5 traits)
| Trait | In GemiOppagentic |
|---|---|
| Given a goal, not a script | "Make this line correct" |
| Chooses its own tools | chat history, viewer profile, session search, re-read pixels, retranslate, back-translate |
| Loops on results | each tool result decides the next step (max 7) |
| Checks its own work | must back-translate and confirm meaning before changing a line |
| Learns safely | test-and-revert slang glossary, per channel |

The fast lane uses AI too (the vision model makes judgments), but it's one call per screenful in a fixed order, so it is "AI", not "agentic".

## 4. User-facing features
- **Typing box** under the overlay, for writing back to chat:
  - **From** is Auto-detect.
  - **To** is "Chat's language": whatever most of the chat is writing in.
  - If you type in the chat's language, it translates to English instead.
  - Enter translates and copies the result, so you paste it into the stream chat with Ctrl+V.
  - Both dropdowns can be set by hand.
- **Settings** are deliberately minimal: always on top, show original line, lock (click-through), opacity, poll interval, lock hotkey. The chat language is automatic and the models are fixed.
- **Gaming mode:** smaller translator, picked automatically on GPUs under 14 GB.
- **Automatic GPU profiles:** at install and startup it detects NVIDIA or AMD and the VRAM, and picks settings to match.
- **Self-updater is off** in this copy, on purpose.
- **Hang watchdog:** if reading ever stalls for 45 s, it writes all thread stacks to `agentic_hang.log` and says so on the overlay.

## 5. Design decisions the owner made, and why
- **The input is screen reading (OCR/vision), never platform APIs.** It must work on SOOP and any site, not just Twitch.
- **No PaddleOCR in the final design.** The owner didn't want it. The vision model reads everything.
- **No hard-coded, per-site pixel rules.** An earlier version decided message boundaries from line spacing, badge height and text brightness. It broke on new layouts (timestamps, reply previews) and was replaced: now **the vision model decides the layout**. Pixels only do generic work: finding lines, fingerprints, sampling name colours.
- **Rules that remove or merge content need two independent signals that agree** (an AND), never one fuzzy signal.
- **Always optimize latency for live chat**, and check the latest models on Ollama and Hugging Face before choosing.
- **Rust was considered and rejected:** the Python parts take about 11 ms per frame; the time is all in the AI models, which already run in C++.
- **ONNX and FP8 builds of Hy-MT3 were considered and rejected:** not faster in Ollama, or slower and VRAM-heavy. NVIDIA-specific speed-ups (speculative decoding, NVFP4, TensorRT-LLM) are future 5080 experiments.

## 6. Measured results (on the 6900 XT)
- **Tests:** real Twitch screenshots in German and Spanish (10 of them) plus synthetic chat in 19 languages.
- **Reading:** whole messages, correct names, quotes and emote-only lines excluded. One known misread: "glaciar" read as "glaciary" (small vision models autocorrect rare words).
- **Agent:** 53/54 on the scenario test.
- **Speed:** about 1–2 s from chat to translation. The agent's quick fix takes about 1.3 s; a deep check takes 3–8 s.
- **Benchmarks** are in the repo under `bench/`. `bench\gpu_check.py` is the one to run on the 5080 to compare.

## 7. Known limitations (be honest about these)
- **Name colours** are right most of the time but sometimes wrong or missing when there are white names, links or system notices on screen.
- **Spelling:** the vision model occasionally misspells usernames or "autocorrects" rare words.
- **Fake usernames:** long bot messages that contain "word:" (e.g. "…a donmiwell: https://…") can still produce a fake "donmiwell" message.
- **Translations:** slang can still be wrong (e.g. "entra ya pesada" came out as "heavy entrance"). The agent catches some of these, not all.
- **Testing so far:** only Twitch has been tested with real screenshots. SOOP, Kick and YouTube are expected to work because nothing is Twitch-specific, but they're unverified.
- **Not measured on the 5080 yet.** No support yet for 8 GB GPUs.
- **The Setup.exe is unsigned,** so Windows SmartScreen shows "More info → Run anyway".

## 8. Short script for the video (about 30 seconds)
"GemiOppagentic reads any live chat on screen, on Twitch, SOOP or anywhere else, and translates it live, entirely on the GPU with no cloud. Every message goes through a fast, fixed pipeline: a vision model reads the chat, a translation model translates it, and it's on screen in a second or two. But fast translation isn't always right. So doubtful lines go to an AI agent. It isn't following a script; it's given a goal: make this line correct. It decides for itself what to check: earlier chat, who the viewer is, the pixels again. Before it changes anything, it translates its own answer back to make sure the meaning holds. It even learns each channel's slang, testing every new word and undoing it if it makes things worse. And you can watch every decision live in the trace window."
