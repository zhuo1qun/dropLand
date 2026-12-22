"""Preferences shared by the GTK 3 shelf and its separate GTK 4 window."""

import json
import os
import tempfile
from pathlib import Path

CONFIG = (
    Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "dropland" / "settings.json"
)
OPTIONS = {
    "hover": (240, 0, 120, 500, 800),
    "collapse": (700, 300, 1200, 2000),
    "slots": (7, 3, 4, 5, 6, 8, 9, 10),
    "seconds": (14, 7, 20, 30),
    "open_folder": (True, False),
}
DEFAULTS = {k: v[0] for k, v in OPTIONS.items()}


def read():
    try:
        data = json.loads(CONFIG.read_text())
    except (ValueError, OSError):
        return DEFAULTS.copy()
    result = DEFAULTS.copy()
    if isinstance(data, dict):
        for key, default in DEFAULTS.items():
            val = data.get(key)
            if type(val) is type(default) and val in OPTIONS[key]:
                result[key] = val
    return result


def save(values):
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, mode="w", delete=False) as f:
        json.dump(values, f, indent=2)
    os.replace(f.name, CONFIG)
