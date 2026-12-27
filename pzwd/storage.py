"""Persistent queue, history, name cache and log files."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import app_data_dir, atomic_write_text
from .installed import Registry
from .models import Item


class Store:
    def __init__(self, base: Path | None = None):
        self.base = Path(base) if base else app_data_dir()
        self.base.mkdir(parents=True, exist_ok=True)
        self.queue_file = self.base / "queue.json"
        self.history_file = self.base / "history.jsonl"
        self.names_file = self.base / "names.json"
        self.logs_dir = self.base / "logs"
        self.failed_dir = self.logs_dir / "failed"
        self._lock = threading.Lock()
        self._names: dict = {}
        self._load_names()
        self.installed = Registry(self.base)      # which Workshop item each Zomboid mod folder came from

    # ---- queue
    def save_queue(self, items: list[Item]) -> None:
        with self._lock:
            atomic_write_text(self.queue_file, json.dumps([i.to_dict() for i in items], indent=1))

    def load_queue(self) -> list[Item]:
        try:
            data = json.loads(self.queue_file.read_text(encoding="utf-8"))
            return [Item.from_dict(d) for d in data]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    # ---- names cache (id -> {"name":..., "size":...})
    def _load_names(self) -> None:
        try:
            self._names = json.loads(self.names_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._names = {}

    def get_name_info(self, item_id: str) -> dict:
        return dict(self._names.get(str(item_id), {}))

    def set_name_info(self, item_id: str, name: str | None = None, size: int | None = None) -> None:
        with self._lock:
            cur = self._names.setdefault(str(item_id), {})
            if name:
                cur["name"] = name
            if size:
                cur["size"] = size
            atomic_write_text(self.names_file, json.dumps(self._names))

    # ---- mod order (list of Mod IDs in the user's chosen order)
    def load_mod_order(self) -> list[str]:
        try:
            data = json.loads((self.base / "modorder.json").read_text(encoding="utf-8"))
            return [str(x) for x in data] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def save_mod_order(self, ids: list[str]) -> None:
        with self._lock:
            atomic_write_text(self.base / "modorder.json", json.dumps(list(ids)))

    # ---- history
    def append_history(self, record: dict) -> None:
        record = dict(record)
        record.setdefault("ts", time.time())
        with self._lock:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")

    def load_history(self, limit: int = 500) -> list[dict]:
        out: list[dict] = []
        try:
            with open(self.history_file, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            return []
        return out[-limit:]

    # ---- logs
    def append_log_line(self, line: str, item_id: str = "") -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        path = self.logs_dir / f"steamcmd-{datetime.now():%Y%m%d}.log"
        with self._lock, open(path, "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now():%H:%M:%S}] {('#' + item_id + ' ') if item_id else ''}{line}\n")

    def save_failed_log(self, item_id: str, lines: list[str], header: str = "") -> Optional[Path]:
        try:
            self.failed_dir.mkdir(parents=True, exist_ok=True)
            p = self.failed_dir / f"{item_id}_{datetime.now():%Y%m%d-%H%M%S}.log"
            p.write_text((header + "\n" if header else "") + "\n".join(lines) + "\n", encoding="utf-8")
            return p
        except OSError:
            return None
