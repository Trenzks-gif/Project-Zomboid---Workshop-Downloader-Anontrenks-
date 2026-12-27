"""Plain data models shared by the engine and the UI."""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional


class Status(str, Enum):
    WAITING = "Waiting"
    DOWNLOADING = "Downloading"
    VERIFYING = "Verifying"
    COMPLETED = "Completed"
    FAILED = "Failed"
    RETRYING = "Retrying"
    CANCELLED = "Cancelled"
    VERIFICATION_FAILED = "Verification Failed"


ACTIVE_STATES = {Status.DOWNLOADING, Status.VERIFYING, Status.RETRYING}
FINISHED_STATES = {Status.COMPLETED, Status.FAILED, Status.CANCELLED, Status.VERIFICATION_FAILED}
RETRYABLE_STATES = {Status.FAILED, Status.CANCELLED, Status.VERIFICATION_FAILED}


@dataclass
class ErrorInfo:
    code: str
    title: str
    explanation: str
    solution: str
    retryable: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: Optional[dict]) -> Optional["ErrorInfo"]:
        if not d:
            return None
        return ErrorInfo(
            code=d.get("code", "UNKNOWN"),
            title=d.get("title", ""),
            explanation=d.get("explanation", ""),
            solution=d.get("solution", ""),
            retryable=bool(d.get("retryable", True)),
        )


@dataclass
class Item:
    item_id: str
    name: str = ""
    status: Status = Status.WAITING
    progress: Optional[float] = None        # 0..1, None = not measurable
    bytes_done: Optional[int] = None
    bytes_total: Optional[int] = None
    speed: Optional[float] = None           # bytes / second
    dest: str = ""
    added_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    attempts: int = 0
    error: Optional[ErrorInfo] = None
    output_tail: list = field(default_factory=list)
    install_after: bool = False             # copy into <Zomboid>/mods when finished (used by updates)
    warnings: list = field(default_factory=list)
    availability: str = ""                  # from Steam API: available / private / ...

    @property
    def display_name(self) -> str:
        return self.name or f"Workshop item {self.item_id}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["error"] = self.error.to_dict() if self.error else None
        return d

    @staticmethod
    def from_dict(d: dict) -> "Item":
        it = Item(item_id=str(d["item_id"]))
        for key in ("name", "progress", "bytes_done", "bytes_total", "speed", "dest",
                    "added_at", "started_at", "finished_at", "attempts", "availability", "install_after"):
            if key in d:
                setattr(it, key, d[key])
        try:
            it.status = Status(d.get("status", Status.WAITING.value))
        except ValueError:
            it.status = Status.WAITING
        it.error = ErrorInfo.from_dict(d.get("error"))
        it.output_tail = list(d.get("output_tail") or [])
        it.warnings = list(d.get("warnings") or [])
        return it
