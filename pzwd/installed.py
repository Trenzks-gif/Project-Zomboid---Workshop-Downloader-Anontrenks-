"""Remembers which Workshop item each mod folder came from.

A mod folder in <Zomboid>/mods does not contain its Workshop ID, so once the SteamCMD download is
deleted there would be nothing to match it to. This registry is filled in while the download still
exists (when it finishes, and whenever the Downloaded Mods page scans) and lets the app keep
recognising, and updating, the mod afterwards. Mods can also be linked by hand.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from .config import atomic_write_text


class Registry:
    def __init__(self, base: Path):
        self.file = Path(base) / "installed.json"
        self._lock = threading.Lock()
        self.data: dict[str, dict] = {}
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.data = {}

    def _save(self) -> None:
        try:
            atomic_write_text(self.file, json.dumps(self.data, indent=1))
        except OSError:
            pass

    def get(self, item_id: str) -> Optional[dict]:
        with self._lock:
            rec = self.data.get(str(item_id))
            return dict(rec) if rec else None

    def all(self) -> dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self.data.items()}

    def learn(self, item_id: str, folders: Iterable[str], timeupdated: Optional[int] = None,
              name: str = "") -> bool:
        """Record what a download contains. Returns True if anything changed (and was saved)."""
        item_id = str(item_id)
        folders = sorted({f for f in folders if f})
        with self._lock:
            cur = self.data.get(item_id)
            new = dict(cur) if cur else {"folders": [], "timeupdated": None, "name": "", "source": "download"}
            if folders:
                if cur and cur.get("source") == "manual":
                    # Keep folders the user linked by hand: the download may not contain them.
                    new["folders"] = sorted(set(cur.get("folders") or []) | set(folders))
                else:
                    new["folders"] = folders
            if timeupdated:
                new["timeupdated"] = int(timeupdated)
            if name:
                new["name"] = name
            if cur is not None and {k: v for k, v in new.items() if k != "recorded_at"} == \
                    {k: v for k, v in cur.items() if k != "recorded_at"}:
                return False
            new["recorded_at"] = time.time()
            self.data[item_id] = new
            self._save()
            return True

    def link(self, item_id: str, folders: Iterable[str], name: str = "") -> None:
        """Manually say 'these mod folders belong to this Workshop item'."""
        item_id = str(item_id)
        with self._lock:
            cur = self.data.get(item_id) or {"folders": [], "timeupdated": None, "name": ""}
            cur["folders"] = sorted(set(cur.get("folders") or []) | {f for f in folders if f})
            if name:
                cur["name"] = name
            cur["source"] = "manual"
            cur["recorded_at"] = time.time()
            self.data[item_id] = cur
            self._save()

    def folder_map(self) -> dict[str, str]:
        """casefolded mod folder name -> Workshop ID. If two items claim a folder, the newest record wins."""
        with self._lock:
            ordered = sorted(self.data.items(), key=lambda kv: kv[1].get("recorded_at") or 0)
        out: dict[str, str] = {}
        for wid, rec in ordered:
            for f in rec.get("folders") or []:
                out[str(f).casefold()] = wid
        return out
