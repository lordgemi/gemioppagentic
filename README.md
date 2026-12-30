# NAG-Translate

An agentic, fully local live-chat translator for watching foreign streams
(Twitch, SOOP, or any site): drag a box over the chat and every message, in
any language, appears in English next to it. Everything runs on your own GPU
through [Ollama](https://ollama.com); nothing is sent to the cloud.

What makes it agentic: after a line is shown, an editor agent looks at the
lines with a warning sign (misread text, untranslated slang, a guessed
subject, a reply-shaped answer), investigates with tools (more chat, the
viewer's history, a closer look at the pixels, the translator with a hint),
checks its own answer by translating it back, and fixes the line in place
(marked ✎). New slang it learns is tested on earlier chat and kept only if it
makes translations better. An "agent trace" window shows every step live.

## Install (Windows 10/11, NVIDIA or AMD GPU with 8 GB+ VRAM, 16 GB recommended)

Download **[NAG-Translate-Setup.exe](https://github.com/lordgemi/gemioppagentic/releases/latest/download/NAG-Translate-Setup.exe)**
and run it: a normal setup wizard with a Start Menu entry and an uninstaller
in Apps & features. (All versions: [Releases](https://github.com/lordgemi/gemioppagentic/releases).)

Or, without the .exe, open PowerShell and run:

```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/lordgemi/gemioppagentic/main/install.ps1 | iex"
```

Or download this repository as a zip, unpack it, and double-click `install.bat`.

The installer needs nothing pre-installed except an up-to-date GPU driver. It:

1. downloads NAG-Translate to `%LOCALAPPDATA%\NAG-Translate`
2. uses Python 3.11 if you have it, otherwise puts a private copy in the app folder
3. installs the Python packages (exact tested versions, about 1.5 GB)
4. installs Ollama, turns on its speed settings (flash attention, 3 parallel
   slots) and downloads the models (about 16 GB)
5. adds Desktop and Start Menu shortcuts

Build the Setup.exe yourself with [Inno Setup 6](https://jrsoftware.org/isinfo.php):
`ISCC.exe setup\GemiOppagentic.iss` (output in `setup\Output`).

Re-running it repairs or updates an install; your settings and learned
glossaries are kept.

## Use

Start **NAG-Translate**, click the gear, choose "Select chat region…" and drag
a box around the stream's chat. Lines appear about half a second after they
show up in chat. Fixed lines are marked ✎ (hover to see why).

To write in chat yourself: pick the two languages next to the typing box
(From ⇄ To), type, press **Enter**. The translation is made on your PC and
copied to the clipboard: paste it into the stream's chat with Ctrl+V. **Ctrl+Alt+F10** puts the cursor in the typing box from
anywhere, and again (or Esc) takes you back to where you were. **Ctrl+Alt+F11**
only locks and unlocks the overlay: locked, it can't be moved and clicks pass
through it, but you can still chat with the typing key. Both can
be changed in Settings. No cloud translation, no API keys, no paid tokens.

Options are in `config.py` (copy any of them into `settings.json` to override):

| Setting | Default | What it does |
|---|---|---|
| `GAMING_MODE` | `False` | smaller translator (Hy-MT3 1.8B, ~5.4 GB VRAM total instead of ~8.9 GB) |
| `CHANNEL` | `"default"` | whose stream: learned slang is kept per channel |
| `SHOW_TRACE` | `True` | the agent trace window |
| `PADDLE_SECOND_OPINION` | `False` | also read lines with PaddleOCR; disagreement flags the line |
| `PIPELINE` | `"agentic"` | `"classic"` = the original GemiOppa OCR path |

## Graphics card profiles

At install and at every start, NAG-Translate detects the graphics card
(vendor and real VRAM) and picks a profile: the Ollama speed settings for that
vendor, and gaming mode by default on cards under 14 GB (it needs ~6.6 GB
instead of ~10.6 GB). The status bar shows the card and mode. Settings you
choose yourself always win. On a new PC, `bench\gpu_check.py` measures speed
and accuracy there (~10 minutes) so the profile can be tuned from real numbers.

## Models (picked by bake-off, December 2026)

| Role | Model | Result on our tests |
|---|---|---|
| Reader (every line, any script) | `qwen3.5:4b`, 2x-zoomed line crop | 95% of message text, 19 languages |
| Translator | Hy-MT3 7B (`hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M`) | 80% on 104 chat lines |
| Agent | `qwen3.5:4b` + slang dictionary | 53/54 editing scenarios |

Details, measurements and the design are in [AGENTIC_PLAN.md](AGENTIC_PLAN.md);
the test scripts are in `bench/`.
