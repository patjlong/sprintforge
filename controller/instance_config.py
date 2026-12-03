"""Per-folder settings for this SprintForge folder: config/instance.json (added 2026-10-01).

The same code runs from more than one folder: the development folder and the frozen Sprint 1 copy.
Everything that has to differ between them lives in config/instance.json, never in the code. When the
file or a key is missing, the defaults apply, and the defaults are the development folder's behavior.

Keys (all optional):
  instance_label     Name used in launcher messages.
                     Default "SprintForge".
  stop_shortcut      Name of the shortcut that stops this folder's prototype.
                     Default "Stop SprintForge".
  sessions_dir       Where each live start writes its session folder (service logs, transcript,
                     finalize result). A relative path is under this folder.
                     Default: the local launcher's session folder.
  vault_copies       true or false: write the sanitized summary copy when a session is finalized.
                     Default false in this shared source tree.
  vault_root         Folder that receives that copy, under System\\Brainstorm Sessions\\<session>.
                     A relative path is under this folder.
                     Default: no external destination.
  desktop_shortcuts  true or false: may Create-DesktopShortcuts.ps1 write Desktop shortcuts here.
                     Default false in this shared source tree.

Readers: controller/gateway.py (this module), controller/Get-InstanceConfig.ps1 (the PowerShell
launchers) and upstream/web/vite-plugin-sf-launcher.js. Keep their defaults the same.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FILE = Path("config") / "instance.json"
TEXT_KEYS = ("instance_label", "stop_shortcut")
PATH_KEYS = ("sessions_dir", "vault_root")
BOOL_KEYS = ("vault_copies", "desktop_shortcuts")


def defaults() -> dict[str, Any]:
    return {
        "instance_label": "SprintForge",
        "stop_shortcut": "Stop SprintForge",
        "sessions_dir": None,      # None: the launcher's default (the Desktop sessions folder)
        "vault_copies": False,
        "vault_root": None,        # None: vault_root from config/sources.json
        "desktop_shortcuts": False,
        "source": None,            # the file the values came from, or None for defaults
    }


def load(root: Path) -> dict[str, Any]:
    """The settings for the folder at `root`. Raises ValueError when the file exists but is not valid."""
    config = defaults()
    path = Path(root) / FILE
    if not path.is_file():
        return config
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{FILE.as_posix()} could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{FILE.as_posix()} must hold a JSON object")
    for key in TEXT_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            config[key] = value.strip()
    for key in PATH_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            folder = Path(value.strip())
            config[key] = (folder if folder.is_absolute() else Path(root) / folder).resolve()
    for key in BOOL_KEYS:
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, bool):
            raise ValueError(f"{FILE.as_posix()}: {key} must be true or false")
        config[key] = value
    config["source"] = str(path)
    return config
