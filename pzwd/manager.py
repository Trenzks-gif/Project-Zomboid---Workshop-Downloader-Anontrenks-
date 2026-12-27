"""Download queue engine. UI-agnostic: it reports through plain callback lists.

Callbacks are invoked from worker threads; the Qt layer re-emits them as signals.
"""
from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Callable, Optional

from . import errors, steamcmd, verify
from .config import Settings
from .library import count_downloaded, install_to_zomboid, is_downloaded, mod_folder_names
from .models import (ACTIVE_STATES, FINISHED_STATES, RETRYABLE_STATES, ErrorInfo, Item, Status)
from .storage import Store


class AddResult(Enum):
    ADDED = "added"
    DUPLICATE = "already in queue"
    ALREADY_DOWNLOADED = "already downloaded"
    INVALID = "invalid id"


class DownloadManager:
    def __init__(self, get_settings: Callable[[], Settings], store: Store | None = None):
        self._get_settings = get_settings
        self.store = store or Store()
        self._lock = threading.RLock()
        self._items: dict[str, Item] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._running = False
        self._workers = 0
        self._last_emit: dict[str, float] = {}

        self.on_item: list[Callable[[Item], None]] = []
        self.on_log: list[Callable[[str, str], None]] = []          # (item_id, line)
        self.on_stats: list[Callable[[dict], None]] = []
        self.on_history: list[Callable[[dict], None]] = []
        self.on_removed: list[Callable[[str], None]] = []

        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        for it in self.store.load_queue():
            if it.status in ACTIVE_STATES:
                # The app closed mid-download. SteamCMD keeps partial data, so a restart resumes.
                it.status = Status.WAITING
                it.progress = it.speed = None
                it.warnings.append("Interrupted when the app was closed; it will resume when started.")
            self._items[it.item_id] = it

    def _save(self) -> None:
        with self._lock:
            items = list(self._items.values())
        try:
            self.store.save_queue(items)
        except OSError:
            pass

    # ------------------------------------------------------------------ emit helpers
    def _emit_item(self, item: Item, throttle: float = 0.0, save: bool = True) -> None:
        now = time.time()
        if throttle and now - self._last_emit.get(item.item_id, 0) < throttle:
            return
        self._last_emit[item.item_id] = now
        for cb in list(self.on_item):
            cb(item)
        if save:
            self._save()
        self._emit_stats()

    def _log(self, item_id: str, line: str) -> None:
        for cb in list(self.on_log):
            cb(item_id, line)
        if self._get_settings().log_to_file:
            try:
                self.store.append_log_line(line, item_id)
            except OSError:
                pass

    def _emit_stats(self) -> None:
        if not self.on_stats:
            return
        stats = self.stats()
        for cb in list(self.on_stats):
            cb(stats)

    # ------------------------------------------------------------------ queries
    def items(self) -> list[Item]:
        with self._lock:
            return list(self._items.values())

    def get(self, item_id: str) -> Optional[Item]:
        with self._lock:
            return self._items.get(str(item_id))

    def stats(self) -> dict:
        with self._lock:
            items = list(self._items.values())
        live = [i for i in items if i.status != Status.CANCELLED]
        total_progress = 0.0
        for i in live:
            if i.status in (Status.COMPLETED, Status.FAILED, Status.VERIFICATION_FAILED):
                total_progress += 1.0
            elif i.status in ACTIVE_STATES:
                total_progress += i.progress or 0.0
        return {
            "downloaded": count_downloaded(self._get_settings().download_dir),
            "active": sum(1 for i in items if i.status in ACTIVE_STATES),
            "queued": sum(1 for i in items if i.status == Status.WAITING),
            "failed": sum(1 for i in items if i.status in (Status.FAILED, Status.VERIFICATION_FAILED)),
            "overall": (total_progress / len(live)) if live else 0.0,
            "running": self._running,
        }

    # ------------------------------------------------------------------ queue editing
    def add(self, item_id: str, name: str = "", expected_size: int | None = None,
            availability: str = "", force: bool = False, install_after: bool = False) -> AddResult:
        item_id = str(item_id).strip()
        if not item_id.isdigit():
            return AddResult.INVALID
        with self._lock:
            existing = self._items.get(item_id)
            if existing and (existing.status not in FINISHED_STATES):
                return AddResult.DUPLICATE
            if existing and existing.status == Status.COMPLETED and not force:
                return AddResult.ALREADY_DOWNLOADED
            if not existing and not force and is_downloaded(self._get_settings().download_dir, item_id):
                return AddResult.ALREADY_DOWNLOADED
            cached = self.store.get_name_info(item_id)
            it = existing or Item(item_id=item_id)
            it.name = name or it.name or cached.get("name", "")
            it.bytes_total = expected_size or it.bytes_total or cached.get("size")
            it.availability = availability or it.availability
            self._reset_for_run(it)
            it.install_after = install_after
            self._items[item_id] = it
        self._emit_item(it)
        return AddResult.ADDED

    def _reset_for_run(self, it: Item) -> None:
        it.status = Status.WAITING
        it.progress = it.speed = it.bytes_done = None
        it.error = None
        it.started_at = it.finished_at = None
        it.output_tail = []
        it.warnings = []
        it.attempts = 0
        it.dest = str(steamcmd.content_dir(self._get_settings().download_dir, it.item_id))

    def update_info(self, item_id: str, name: str = "", size: int | None = None, availability: str = "") -> None:
        it = self.get(item_id)
        if not it:
            return
        if name:
            it.name = name
        if size and not it.bytes_total:
            it.bytes_total = size
        if availability:
            it.availability = availability
        self.store.set_name_info(item_id, name or None, size)
        self._emit_item(it)

    def remove(self, item_id: str) -> None:
        item_id = str(item_id)
        self.cancel(item_id)
        with self._lock:
            self._items.pop(item_id, None)
            self._cancel.pop(item_id, None)
        for cb in list(self.on_removed):
            cb(item_id)
        self._save()
        self._emit_stats()

    def clear_finished(self) -> None:
        for it in self.items():
            if it.status in (Status.COMPLETED, Status.CANCELLED):
                self.remove(it.item_id)

    def retry(self, item_id: str) -> bool:
        it = self.get(item_id)
        if not it or it.status not in RETRYABLE_STATES:
            return False
        with self._lock:
            self._reset_for_run(it)
        self._emit_item(it)
        self.start()
        return True

    def redownload(self, item_id: str, name: str = "", install_after: bool = False) -> None:
        """Force a fresh `validate` run for an item that is already on disk (or whose download was deleted).

        With install_after the finished mod is also copied into the Zomboid mods folder, which is what an
        update of a mod you already play with needs.
        """
        self.add(item_id, name=name, force=True, install_after=install_after)
        self.start()

    def cancel(self, item_id: str) -> None:
        item_id = str(item_id)
        it = self.get(item_id)
        if not it:
            return
        if it.status == Status.WAITING:
            it.status = Status.CANCELLED
            it.finished_at = time.time()
            it.error = ErrorInfo("CANCELLED", "Cancelled", "Removed from the run before it started.",
                                 "Press Retry to queue it again.")
            self._emit_item(it)
        elif it.status in ACTIVE_STATES:
            ev = self._cancel.get(item_id)
            if ev:
                ev.set()

    def cancel_all(self) -> None:
        for it in self.items():
            self.cancel(it.item_id)

    # ------------------------------------------------------------------ running
    def start(self) -> int:
        """Start (or continue) processing waiting items. Returns number of workers started."""
        settings = self._get_settings()
        with self._lock:
            self._running = True
            waiting = sum(1 for i in self._items.values() if i.status == Status.WAITING)
            to_start = max(0, min(settings.concurrency - self._workers, waiting))
            self._workers += to_start
        for _ in range(to_start):
            threading.Thread(target=self._worker, daemon=True, name="pzwd-worker").start()
        self._emit_stats()
        return to_start

    def pause(self) -> None:
        """Stop picking up new items; downloads already running finish."""
        with self._lock:
            self._running = False
        self._emit_stats()

    def is_busy(self) -> bool:
        with self._lock:
            return self._workers > 0

    def _claim_next(self) -> Optional[Item]:
        with self._lock:
            if not self._running:
                return None
            for it in self._items.values():
                if it.status == Status.WAITING:
                    it.status = Status.DOWNLOADING
                    it.started_at = time.time()
                    self._cancel[it.item_id] = threading.Event()
                    return it
        return None

    def _worker(self) -> None:
        try:
            while True:
                it = self._claim_next()
                if it is None:
                    break
                try:
                    self._process(it)
                except Exception as exc:  # never let a bug kill the worker silently
                    it.status = Status.FAILED
                    it.finished_at = time.time()
                    it.error = ErrorInfo("INTERNAL", "Internal error",
                                         f"{type(exc).__name__}: {exc}", "Retry; if it repeats, report the log.", True)
                    self._log(it.item_id, f"INTERNAL ERROR: {exc!r}")
                    self._emit_item(it)
                    self._record_history(it, [])
        finally:
            with self._lock:
                self._workers -= 1
                if self._workers == 0 and not any(i.status == Status.WAITING for i in self._items.values()):
                    self._running = False
            self._emit_stats()

    def _process(self, it: Item) -> None:
        settings = self._get_settings()
        cancel = self._cancel[it.item_id]
        exe = steamcmd.find_steamcmd(settings)
        if exe is None:
            it.status = Status.FAILED
            it.finished_at = time.time()
            it.error = ErrorInfo("STEAMCMD_MISSING", "SteamCMD is not installed",
                                 "No SteamCMD executable was found.",
                                 "Open Settings and click 'Install / Repair SteamCMD' (or set its path).", False)
            self._emit_item(it)
            self._record_history(it, [])
            return

        max_attempts = 1 + settings.auto_retries
        while True:
            it.attempts += 1
            it.status = Status.DOWNLOADING
            it.progress = None
            it.bytes_done = None
            it.speed = None
            it.error = None
            self._emit_item(it)
            self._log(it.item_id, f"--- Starting download of {it.item_id} (attempt {it.attempts}) ---")

            def on_progress(p, done, total, spd, it=it):
                it.progress, it.bytes_done, it.speed = p, done, spd
                if total:
                    it.bytes_total = total
                self._emit_item(it, throttle=0.5, save=False)

            result = steamcmd.run_workshop_download(
                exe, settings, it.item_id, cancel,
                on_line=lambda line, it=it: self._log(it.item_id, line),
                on_progress=on_progress, expected_size=it.bytes_total)
            it.output_tail = result.lines[-60:]

            if result.cancelled:
                it.status = Status.CANCELLED
                it.error = errors.classify(result, it.item_id)
                break

            err = errors.classify(result, it.item_id)
            if err is None:
                it.status = Status.VERIFYING
                it.progress = 1.0
                it.speed = None
                self._emit_item(it)
                vr = verify.verify_item(settings.download_dir, it.item_id, it.bytes_total)
                it.dest = vr.path
                it.bytes_done = vr.size
                if not it.name and vr.mod_names:
                    it.name = vr.mod_names[0] if len(vr.mod_names) == 1 else f"{vr.mod_names[0]} (+{len(vr.mod_names) - 1})"
                    self.store.set_name_info(it.item_id, it.name)
                if vr.level == verify.FAIL:
                    it.status = Status.VERIFICATION_FAILED
                    it.error = ErrorInfo(
                        "VERIFICATION_FAILED", "Downloaded, but verification failed",
                        "SteamCMD reported success, but the files on disk do not look usable: " + vr.summary(),
                        "Press Retry to re-download with 'validate'. If it fails again the mod itself may be "
                        "broken or not a Project Zomboid mod.", True)
                else:
                    it.status = Status.COMPLETED
                    it.warnings = vr.problems()
                    it.error = None
                    # Remember what this download contains so the mod is still recognised (and can be
                    # updated) after the download folder is deleted.
                    manifest = verify.read_manifest_entry(settings.download_dir, it.item_id) or {}
                    ts = manifest.get("timeupdated", "")
                    self.store.installed.learn(it.item_id, mod_folder_names(vr.path),
                                               int(ts) if str(ts).isdigit() else None, it.name)
                    if settings.auto_install_zomboid or it.install_after:
                        self._auto_install(it, settings)
                break

            it.error = err
            if err.retryable and it.attempts < max_attempts and not cancel.is_set():
                it.status = Status.RETRYING
                self._emit_item(it)
                self._log(it.item_id, f"{err.title}. Retrying in {min(30, 5 * it.attempts)}s…")
                if cancel.wait(min(30, 5 * it.attempts)):
                    it.status = Status.CANCELLED
                    it.error = ErrorInfo("CANCELLED", "Cancelled", "Cancelled while waiting to retry.",
                                         "Press Retry to start it again.")
                    break
                continue
            it.status = Status.FAILED
            break

        it.finished_at = time.time()
        if it.status in (Status.FAILED, Status.VERIFICATION_FAILED):
            self.store.save_failed_log(
                it.item_id, result.lines,
                header=f"{it.error.code if it.error else ''}: {it.error.title if it.error else ''} "
                       f"(exit code {result.exit_code})")
        self._emit_item(it)
        self._record_history(it, result.lines)

    def _auto_install(self, it: Item, settings: Settings) -> None:
        """Copy a verified mod into the Zomboid mods folder. A failure here never fails the download."""
        try:
            copied = install_to_zomboid(it.dest, settings.zomboid_user_dir)
            self._log(it.item_id, f"Installed to {settings.zomboid_user_dir}/mods: {', '.join(copied)}")
        except (OSError, FileNotFoundError) as exc:
            msg = f"Downloaded OK, but could not copy to the Zomboid folder: {exc}"
            it.warnings.append(msg)
            self._log(it.item_id, msg)

    def _record_history(self, it: Item, lines: list[str]) -> None:
        rec = {
            "ts": time.time(),
            "item_id": it.item_id,
            "name": it.name,
            "status": it.status.value,
            "dest": it.dest,
            "attempts": it.attempts,
            "duration": (it.finished_at or time.time()) - (it.started_at or time.time()),
            "bytes": it.bytes_done,
            "warnings": list(it.warnings),
            "error": it.error.to_dict() if it.error else None,
            "output_tail": (lines or it.output_tail)[-40:],
        }
        self.store.append_history(rec)
        for cb in list(self.on_history):
            cb(rec)
