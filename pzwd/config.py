"""Settings and application data locations."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict, fields
from pathlib import Path

from .constants import APP_DIR_NAME


def app_data_dir() -> Path:
    """Where settings, queue, history and logs live. Override with PZWD_DATA_DIR."""
    override = os.environ.get("PZWD_DATA_DIR")
    if override:
        p = Path(override)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_DIR_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_DIR_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class Settings:
    steamcmd_path: str = ""          # empty = auto-detect (managed copy, then PATH)
    download_dir: str = ""
    auto_install_steamcmd: bool = True
    login_mode: str = "anonymous"    # "anonymous" or "account"
    steam_username: str = ""         # only used when login_mode == "account"
    concurrency: int = 1
    auto_retries: int = 2            # automatic retries for transient errors
    stall_timeout: int = 300         # seconds without output or disk growth
    validate: bool = True            # pass `validate` to workshop_download_item
    log_to_file: bool = True
    zomboid_user_dir: str = ""       # e.g. ~/Zomboid ; used by "Install to Zomboid"
    auto_install_zomboid: bool = False   # copy each verified mod into <zomboid_user_dir>/mods automatically

    def __post_init__(self) -> None:
        if not self.download_dir:
            self.download_dir = str(Path.home() / "PZWorkshopMods")
        if not self.zomboid_user_dir:
            self.zomboid_user_dir = str(Path.home() / "Zomboid")

    def clamp(self) -> "Settings":
        self.concurrency = max(1, min(4, int(self.concurrency)))
        self.auto_retries = max(0, min(10, int(self.auto_retries)))
        self.stall_timeout = max(30, int(self.stall_timeout))
        if self.login_mode not in ("anonymous", "account"):
            self.login_mode = "anonymous"
        return self

    @staticmethod
    def load(path: Path | None = None) -> "Settings":
        path = path or app_data_dir() / "settings.json"
        s = Settings()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            known = {f.name for f in fields(Settings)}
            for k, v in data.items():
                if k in known:
                    setattr(s, k, v)
        except (OSError, ValueError):
            pass
        return s.clamp()

    def save(self, path: Path | None = None) -> None:
        path = path or app_data_dir() / "settings.json"
        atomic_write_text(path, json.dumps(asdict(self.clamp()), indent=2))
