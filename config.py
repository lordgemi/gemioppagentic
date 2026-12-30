# App version. An update zip carries the new value; the updater reads it back
# out to report what it installed.
APP_NAME = "NAG-Translate"
VERSION = "0.2.2"  # NAG-Translate (repo: gemioppagentic; forked from GemiOppa 1.15.0)

# ============================================================
#  GunZ Korean Overlay — DEFAULTS
#
#  You normally DON'T edit this file. Change settings from the in-app
#  Settings panel (the gear button in the overlay header) — those are
#  saved to settings.json and override the defaults here.
# ============================================================

# --- Capture region --------------------------------------------
# Screen rect to OCR, in absolute desktop pixels: [left, top, right, bottom].
# None until you run the region picker (gear -> "Select chat region...",
# or automatically on first launch).
CAPTURE_REGION = None
POLL_SECONDS = 1.5     # how often to re-capture + OCR the region

# --- OCR ---------------------------------------------------------
# PaddleOCR with Baidu's dedicated Korean weights. One OCR pass takes ~2.4s
# on CPU, so the real cycle is roughly POLL_SECONDS + 2.4s.
# The OCR language is NOT set here — it is derived from SOURCE_LANG below, via
# languages.py, so the recognition model and the translation prompt can never
# disagree. Pick the language from the Settings panel's dropdown.
# 2 is the MEASURED optimum for PaddleOCR on GunZ's bitmap font (it read every
# test line correctly at 2x; 4x started splitting lines and dropping trailing
# characters). This is model-specific — the previous EasyOCR setup wanted 4x —
# so re-measure against a real screenshot before changing it.
UPSCALE = 2
# Below this a detection is dropped as noise. Raised 0.15 -> 0.5 from 574 real
# low-confidence detections in review_log: under 0.5 only 9 of 366 contained
# ANY Hangul (and those were fragments like "ㅅ", "표"), while the 0.6-0.75 band
# held 46 real Korean reads — so 0.5 sits in the gap. Good reads score
# 0.89-0.99.
#
# This is what caused DOUBLE TRANSLATION: PaddleOCR detected a stray "L" at
# 0.16-0.35 next to "아", they were grouped into one line as "아L", and that
# scored 0.50 similarity against the correct "아냐" — exactly the dedup
# threshold, so it counted as a new message and got translated a second time.
# Raising the similarity threshold cannot fix it: "아냐" vs "맞아" (genuinely
# different) also scores 0.50. Dropping the junk fragment does.
OCR_MIN_CONFIDENCE = 0.5

# GunZ chat is LIGHT text drawn over the 3D world, so the "background" is
# whatever the player is looking at. Pushing everything below OCR_TEXT_CUTOFF
# to black and rescaling the rest removes that scenery before OCR sees it.
# Measured against the reference screenshot, and against the same text
# composited over a noisy background to stand in for the game world:
#                        clean panel   over busy background
#   no preprocessing        100.0%           87.4%
#   autocontrast             99.1%           94.7%
#   contrast x2              99.1%           87.7%
#   hard binarise            98.0%           89.2%
#   soft-clip (this)         97.3%           97.5%
# So it costs ~3 points on a clean panel and buys ~10 where text overlaps
# scenery, which is the normal case in game. Turn it off if chat is always on
# an opaque background.
# Default OFF: the one REAL sample available (the reference screenshot) reads
# better without it, and the busy-background result above came from a
# synthetic composite, which is weak evidence for changing what everyone gets.
# Toggle it in the Settings panel and see which reads better in your game — an
# A/B on real chat settles it in a way this bench can't.
OCR_CONTRAST_BOOST = False
OCR_TEXT_CUTOFF = 110      # 0-255; pixels darker than this become black

# --- Translator ---------------------------------------------------
# Everything runs on the local models through Ollama: nothing leaves this PC
# and nothing costs per-token money. (GemiOppa's Gemini / Google Translate
# options were removed in GemiOppagentic.)
# Must be one of the languages in languages.py — it selects the OCR
# recognition model as well as the prompt. Korean is the only one whose
# weights ship inside the app; the rest download on first use.
SOURCE_LANG = "Korean"
TARGET_LANG = "English"
# Also translate lines that are neither the source language nor English:
# GunZ chat is international, so Spanish/Portuguese/Turkish/Tagalog show
# up next to the Korean. Those go down a separate, generic path (see
# foreign.py + Translator.translate_foreign) that skips the Korean-only
# spacing/glossary work. English is left alone.
TRANSLATE_FOREIGN = True
# Tencent HY-MT2 7B (~5.3 GB in VRAM). NOTE the "-fixed" tag: the published
# 'maternion/hy-mt2:7b' ships a chat-style template that only handles
# .Messages, so nothing reaches the model over /api/generate and it replies
# conversationally instead of translating. setup_model.ps1 re-tags it locally
# with a .Prompt-based template. Same class of bug as the 1.8B's broken tag.
OLLAMA_MODEL = "hy-mt2-fixed:7b"
# 127.0.0.1, NOT "localhost" — this is worth 2 seconds on EVERY request.
# "localhost" resolves to IPv6 ::1 first, Ollama only listens on IPv4, so each
# call ate a ~2s connection-refused timeout before falling back. Measured:
# localhost 2.078s vs 127.0.0.1 0.062s per translation. Don't "tidy" it back.
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_KEEP_ALIVE = "-1m"                  # stay loaded, also after the app closes (loading takes ~30 s);
                                           # tray icon > "Quit and free video memory" lets go of them
TRANSLATE_TIMEOUT = 30
TRANSLATE_RETRIES = 1
# Casual register instead of textbook-polite: Korean comes out as 반말
# ("너 어디서 왔어?" rather than "당신은 어디 출신이에요?"), English comes out
# the way a player would actually say it. Toggle in the Settings panel.
CASUAL_TONE = True

# --- De-duplication ------------------------------------------------
# A GunZ chat line SITS in the chat box, so every poll re-reads it. A line is
# translated once and then suppressed for as long as it stays on screen; this
# is how long it must be GONE (not merely how old it is) before the same text
# counts as a new message again. Raise it if you still see repeats; lower it
# if someone repeating themselves takes too long to show up.
DEDUP_ABSENCE_SECONDS = 30.0

# --- Overlay window -------------------------------------------------
HOTKEY = "ctrl+alt+f11"    # lock / unlock (locked: the mouse passes through). Nothing else.
HOTKEY_TYPE = "ctrl+alt+f10"   # put the cursor in the typing box; again: back to where you were
START_LOCKED = False
ALWAYS_ON_TOP = True
WINDOW_ALPHA = 0.90        # background of the overlay
TEXT_ALPHA = 1.0           # its text
FONT_FAMILY = "Segoe UI"
FONT_SIZE = 12
TEXT_COLOR = "#f2f2f5"
ORIGINAL_COLOR = "#7a7a85"   # dim colour for the original Korean line shown above its translation
MAX_ROWS = 200
# Glide down to new messages instead of snapping. An instant jump makes chat
# hard to follow — the line you were reading is gone before your eye lands on
# it. Set False for the old instant behaviour.
SMOOTH_SCROLL = True
SMOOTH_SCROLL_MS = 320     # glide duration; lower = snappier, higher = calmer
WINDOW_GEOMETRY = "360x480+1360+40"   # WIDTHxHEIGHT+X+Y — default: right side of screen

# --- Advanced ---------------------------------------------------
SHOW_ORIGINAL = True   # show the OCR'd Korean line above its translation


# ===== GemiOppagentic (agentic pipeline) ===================================
# Picks come from the 14 Dec 2026 bake-offs (AGENTIC_PLAN.md, DECISION TABLE v2).
PIPELINE = "agentic"            # "agentic" (vision + agent) or "classic" (GemiOppa's Paddle path)
VISION_MODEL = "qwen3.5:4b"     # reads every chat line (2x zoom crop); 95% on 19 languages
AGENT_MODEL = "qwen3.5:4b"      # the agent's brain (same model, loaded once)
AGENT_TRANSLATOR = "hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M"   # 80% on 104 test lines
GAMING_TRANSLATOR = "hy-mt3-fixed:1.8b"                    # 66%, 2.2 GB, for playing while watching
GAMING_MODE = False             # True = the 1.8B translator, ~5.4 GB total instead of ~8.9 GB
CHANNEL = "default"             # whose stream this is: the learned glossary is kept per channel
SHOW_TRACE = True               # agent trace window (thought -> tool -> result), for the showcase
AGENT_DEEP_BUDGET_S = 8.0       # most time the deep-fix loop may spend on one line
PADDLE_SECOND_OPINION = False   # also read with PaddleOCR (16 ms); disagreement = a warning sign
VISION_PARALLEL = 2             # lines read at once (Ollama serves 2 in parallel by default)
SKIP_ENGLISH = True             # English chat is shown as it is, not translated
AGENT_MAX_RETRIES = 5           # a fix cut off by new chat is retried this many times
AGENT_YIELDS = True             # agent pauses while new lines are read (False = run side by side)

# "Say something" box: what you type is translated FROM -> TO by the local
# translator, and the result is copied to the clipboard when you press Enter.
SAY_FROM = "Auto-detect"
SAY_TO = "Chat's language"
SAY_AUTO_V1 = True
