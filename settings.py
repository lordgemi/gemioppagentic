"""User settings: defaults come from config.py, overrides persist to settings.json.

Everything is edited from the in-app Settings panel (the gear button in the
overlay header). config.py is just the defaults — you never need to open it.
"""

import os
import json
import config

# Scalar settings in the "General" area of the panel.
GENERAL_KEYS = ["POLL_SECONDS", "ALWAYS_ON_TOP", "WINDOW_ALPHA", "TEXT_ALPHA", "HOTKEY", "HOTKEY_TYPE",
                "SHOW_ORIGINAL", "FONT_SIZE", "OCR_CONTRAST_BOOST"]
# Translation settings (their own panel section).
TRANSLATION_KEYS = ["SOURCE_LANG", "TARGET_LANG", "OLLAMA_MODEL", "CASUAL_TONE",
                    "TRANSLATE_FOREIGN"]
# Everything persisted to settings.json.
PERSIST_KEYS = GENERAL_KEYS + TRANSLATION_KEYS + ["SAY_AUTO_V1", 
    "SAY_FROM", "SAY_TO", "PIPELINE", "GAMING_MODE", "CHANNEL", "SHOW_TRACE", "PADDLE_SECOND_OPINION",
    "CAPTURE_REGION", "WINDOW_GEOMETRY"]

# Changing any of these rebuilds the translator (handled in main.py).
TRANSLATOR_KEYS = set(TRANSLATION_KEYS) | {"GAMING_MODE"}

def app_dir():
    """Folder the app 'lives' in — next to the .exe when frozen, next to the
    source otherwise. In a PyInstaller build __file__ points inside
    _internal/, so settings would be buried in there instead of sitting
    beside the exe where a user can find (or delete) it."""
    import sys
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


_DEFAULT_PATH = os.path.join(app_dir(), "settings.json")


class Settings:
    """Reads like the old config module (settings.WINDOW_ALPHA etc.) but values
    can be overridden at runtime and saved to disk."""

    def __init__(self, path=_DEFAULT_PATH):
        self._path = path
        self._values = {}
        self.load()

    def load(self):
        self._values = {}
        if os.path.exists(self._path):
            try:
                # utf-8-sig, not utf-8: Notepad (and PowerShell's Out-File)
                # write a UTF-8 BOM, and json.load rejects it outright. That
                # raised here, got swallowed below, and EVERY setting silently
                # reverted to defaults — including the capture region, so the
                # app looked freshly installed for no visible reason. -sig
                # strips a BOM if present and is identical without one.
                with open(self._path, encoding="utf-8-sig") as f:
                    data = json.load(f)
                for k in PERSIST_KEYS:
                    if k in data:
                        self._values[k] = data[k]
                # 0.1.1: the typing box became automatic. A file saved before
                # that holds the old fixed pair; switch it once, then respect
                # whatever the user picks.
                if not data.get("SAY_AUTO_V1"):
                    self._values["SAY_FROM"] = "Auto-detect"
                    self._values["SAY_TO"] = "Chat's language"
                    self._values["SAY_AUTO_V1"] = True
            except Exception as e:
                # Fall back to defaults, but leave a trace — a silently
                # ignored settings file is indistinguishable from a first run.
                try:
                    import review_log
                    review_log.record("settings_unreadable",
                                      path=self._path, error=str(e))
                except Exception:
                    pass

    def save(self):
        data = {k: self.get(k) for k in PERSIST_KEYS}
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def get(self, key):
        """settings.json first, then this PC's GPU profile, then config.py."""
        if key in self._values:
            return self._values[key]
        try:
            import gpu_profile
            prof = gpu_profile.current()["settings"]
            if key in prof:
                return prof[key]
        except Exception:
            pass
        return getattr(config, key)

    def set(self, key, value):
        self._values[key] = value

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self.get(name)
