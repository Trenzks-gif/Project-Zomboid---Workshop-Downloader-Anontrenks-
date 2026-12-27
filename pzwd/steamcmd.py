"""SteamCMD detection, installation and process execution.

Nothing in here touches the UI. Commands are always built as argument lists
(never shell strings), so paths with spaces work and user input cannot inject
extra commands. Item IDs are additionally required to be digits only.
"""
from __future__ import annotations

import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .config import Settings, app_data_dir
from .constants import PZ_APP_ID, STEAMCMD_URLS, USER_AGENT

LogFn = Callable[[str], None]


# --------------------------------------------------------------------------- paths
def exe_names() -> list[str]:
    return ["steamcmd.exe"] if sys.platform == "win32" else ["steamcmd.sh", "steamcmd"]


def managed_dir() -> Path:
    return app_data_dir() / "steamcmd"


def _exe_in(directory: Path) -> Optional[Path]:
    for name in exe_names():
        p = directory / name
        if p.is_file():
            return p
    return None


def find_steamcmd(settings: Settings) -> Optional[Path]:
    """Locate SteamCMD: configured path -> app-managed copy -> PATH."""
    if settings.steamcmd_path:
        p = Path(settings.steamcmd_path).expanduser()
        if p.is_file():
            return p
        if p.is_dir():
            found = _exe_in(p)
            if found:
                return found
    found = _exe_in(managed_dir())
    if found:
        return found
    for name in exe_names():
        w = shutil.which(name)
        if w:
            return Path(w)
    return None


def content_root(download_dir: str | Path) -> Path:
    return Path(download_dir) / "steamapps" / "workshop" / "content" / str(PZ_APP_ID)


def staging_root(download_dir: str | Path) -> Path:
    return Path(download_dir) / "steamapps" / "workshop" / "downloads" / str(PZ_APP_ID)


def content_dir(download_dir: str | Path, item_id: str) -> Path:
    return content_root(download_dir) / str(item_id)


def acf_path(download_dir: str | Path) -> Path:
    return Path(download_dir) / "steamapps" / "workshop" / f"appworkshop_{PZ_APP_ID}.acf"


def dir_size(path: Path) -> int:
    total = 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


# --------------------------------------------------------------------------- install
def _safe_extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    dest_res = dest.resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if dest_res != target and dest_res not in target.parents:
            raise RuntimeError(f"Refusing to extract unsafe path: {member.filename}")
    zf.extractall(dest)


def _safe_extract_tar(tf: tarfile.TarFile, dest: Path) -> None:
    dest_res = dest.resolve()
    for member in tf.getmembers():
        target = (dest / member.name).resolve()
        if dest_res != target and dest_res not in target.parents:
            raise RuntimeError(f"Refusing to extract unsafe path: {member.name}")
        if member.issym() or member.islnk():
            link_target = (dest / member.name).parent / member.linkname
            lt = link_target.resolve()
            if dest_res != lt and dest_res not in lt.parents:
                raise RuntimeError(f"Refusing to extract unsafe link: {member.name}")
    tf.extractall(dest)


def install_steamcmd(dest: Path | None = None, log: LogFn | None = None, url: str | None = None,
                     initialize: bool = True, timeout: float = 60.0) -> Path:
    """Download SteamCMD from Valve's CDN, extract it, and run it once so it self-updates."""
    say = log or (lambda _m: None)
    dest = Path(dest) if dest else managed_dir()
    dest.mkdir(parents=True, exist_ok=True)
    url = url or STEAMCMD_URLS.get(sys.platform if sys.platform in STEAMCMD_URLS else "linux")
    archive = dest / Path(url.split("?")[0]).name
    say(f"Downloading SteamCMD from {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(archive, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    say(f"Extracting to {dest}")
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            _safe_extract_zip(zf, dest)
    else:
        with tarfile.open(archive) as tf:
            _safe_extract_tar(tf, dest)
    try:
        archive.unlink()
    except OSError:
        pass
    exe = _exe_in(dest)
    if exe is None:
        raise RuntimeError("SteamCMD archive extracted, but no steamcmd executable was found in it.")
    if sys.platform != "win32":
        for name in ("steamcmd.sh", "steamcmd", "linux32/steamcmd", "linux32/steamerrorreporter"):
            p = dest / name
            if p.is_file():
                p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if initialize:
        say("Running SteamCMD once so it can update itself (this can take a minute)…")
        initialize_steamcmd(exe, say)
    return exe


def initialize_steamcmd(exe: Path, log: LogFn | None = None, timeout: float = 900.0) -> int | None:
    say = log or (lambda _m: None)
    proc = subprocess.Popen([str(exe), "+quit"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, cwd=str(exe.parent), **_popen_extra())
    deadline = time.time() + timeout
    assert proc.stdout is not None
    for raw in iter(proc.stdout.readline, b""):
        say(raw.decode("utf-8", "replace").rstrip())
        if time.time() > deadline:
            proc.kill()
            say("SteamCMD initialisation timed out.")
            break
    proc.wait()
    return proc.returncode


def _popen_extra() -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


# --------------------------------------------------------------------------- command
def build_command(exe: Path, settings: Settings, item_id: str, validate: Optional[bool] = None) -> list[str]:
    if not str(item_id).isdigit():
        raise ValueError(f"Invalid Workshop item id: {item_id!r}")
    cmd = [str(exe), "+force_install_dir", str(Path(settings.download_dir).resolve()), "+login"]
    if settings.login_mode == "account" and settings.steam_username.strip():
        cmd.append(settings.steam_username.strip())
    else:
        cmd.append("anonymous")
    cmd += ["+workshop_download_item", str(PZ_APP_ID), str(item_id)]
    if settings.validate if validate is None else validate:
        cmd.append("validate")
    cmd.append("+quit")
    return cmd


# --------------------------------------------------------------------------- output parsing
SUCCESS_RE = re.compile(r'Success\.\s+Downloaded item\s+(\d+)\s+to\s+"(.+?)"\s*(?:\((\d+)\s+bytes\))?', re.I)
FAIL_RE = re.compile(r'ERROR!\s+Download item\s+(\d+)\s+failed\s*\((.+?)\)', re.I)
PROGRESS_RE = re.compile(
    r'Update state\s+\(0x[0-9a-f]+\)\s+(?P<what>[^,]+),\s+progress:\s+(?P<pct>[\d.]+)\s+\((?P<done>\d+)\s*/\s*(?P<total>\d+)\)', re.I)


def parse_line(line: str) -> dict:
    """Return structured info for lines SteamCMD prints that we care about."""
    m = SUCCESS_RE.search(line)
    if m:
        return {"type": "success", "item": m.group(1), "path": m.group(2),
                "bytes": int(m.group(3)) if m.group(3) else None}
    m = FAIL_RE.search(line)
    if m:
        return {"type": "failure", "item": m.group(1), "reason": m.group(2).strip()}
    m = PROGRESS_RE.search(line)
    if m:
        return {"type": "progress", "what": m.group("what").strip(), "pct": float(m.group("pct")),
                "done": int(m.group("done")), "total": int(m.group("total"))}
    return {}


# --------------------------------------------------------------------------- runner
@dataclass
class RunResult:
    exit_code: Optional[int] = None
    lines: list = field(default_factory=list)
    success: bool = False
    success_path: Optional[str] = None
    reported_bytes: Optional[int] = None
    failure_reason: Optional[str] = None     # text inside "ERROR! Download item N failed (…)"
    cancelled: bool = False
    stalled: bool = False
    launch_error: Optional[str] = None
    duration: float = 0.0


class _Reader(threading.Thread):
    """Reads raw bytes and splits on both \\r and \\n (SteamCMD rewrites progress lines with \\r)."""

    def __init__(self, stream, out: "queue.Queue[Optional[str]]"):
        super().__init__(daemon=True)
        self.stream, self.out = stream, out

    def run(self) -> None:
        buf = b""
        try:
            while True:
                chunk = self.stream.read(4096)
                if not chunk:
                    break
                buf += chunk
                parts = re.split(rb"[\r\n]+", buf)
                buf = parts.pop()
                for p in parts:
                    text = p.decode("utf-8", "replace").strip()
                    if text:
                        self.out.put(text)
        except (OSError, ValueError):
            pass
        finally:
            if buf.strip():
                self.out.put(buf.decode("utf-8", "replace").strip())
            self.out.put(None)


def _terminate(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    except OSError:
        pass


def run_workshop_download(
    exe: Path,
    settings: Settings,
    item_id: str,
    cancel: threading.Event,
    on_line: Callable[[str], None] | None = None,
    on_progress: Callable[[Optional[float], Optional[int], Optional[int], Optional[float]], None] | None = None,
    expected_size: Optional[int] = None,
    max_lines: int = 2000,
) -> RunResult:
    """Run SteamCMD for one item and monitor it. Blocks until finished, cancelled or stalled.

    Progress is taken from SteamCMD output when it prints it, otherwise measured from the bytes
    that appear in SteamCMD's staging folder. If neither is available, progress stays None.
    """
    res = RunResult()
    t0 = time.time()
    Path(settings.download_dir).mkdir(parents=True, exist_ok=True)
    # If the download folder was deleted, SteamCMD's own records may still say the item is installed.
    # `validate` makes it check the files on disk and fetch what is missing, so force it in that case.
    missing = not content_dir(settings.download_dir, item_id).exists()
    cmd = build_command(exe, settings, item_id, validate=True if missing else None)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=str(exe.parent), bufsize=0, **_popen_extra())
    except OSError as e:
        res.launch_error = f"{type(e).__name__}: {e}"
        res.duration = time.time() - t0
        return res

    q: "queue.Queue[Optional[str]]" = queue.Queue()
    reader = _Reader(proc.stdout, q)
    reader.start()

    tail: deque = deque(maxlen=max_lines)
    staging = staging_root(settings.download_dir) / str(item_id)
    last_activity = time.time()
    last_size, last_size_t, last_poll = 0, time.time(), 0.0
    speed: Optional[float] = None
    steam_progress_seen = False
    eof = False

    def emit(progress, done, total, spd):
        if on_progress:
            on_progress(progress, done, total, spd)

    while not eof:
        try:
            line = q.get(timeout=0.4)
        except queue.Empty:
            line = ""
        if line is None:
            eof = True
        elif line:
            last_activity = time.time()
            tail.append(line)
            if on_line:
                on_line(line)
            info = parse_line(line)
            kind = info.get("type")
            if kind == "success":
                res.success, res.success_path, res.reported_bytes = True, info["path"], info["bytes"]
            elif kind == "failure":
                res.failure_reason = info["reason"]
            elif kind == "progress" and info["total"] > 0:
                steam_progress_seen = True
                emit(min(1.0, info["pct"] / 100.0), info["done"], info["total"], speed)

        now = time.time()
        if now - last_poll >= 1.0:
            last_poll = now
            size = dir_size(staging) if staging.exists() else 0
            if size != last_size:
                dt = max(now - last_size_t, 1e-6)
                inst = max(0.0, (size - last_size) / dt)
                speed = inst if speed is None else 0.6 * speed + 0.4 * inst
                last_size, last_size_t = size, now
                last_activity = now
            elif now - last_size_t > 3:
                speed = 0.0 if speed is not None else None
            if not steam_progress_seen and size > 0:
                total = expected_size if expected_size and expected_size > 0 else None
                prog = min(0.99, size / total) if total else None
                emit(prog, size, total, speed)

        if cancel.is_set():
            res.cancelled = True
            _terminate(proc)
            break
        if now - last_activity > settings.stall_timeout:
            res.stalled = True
            _terminate(proc)
            break
        if eof:
            break

    try:
        res.exit_code = proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        _terminate(proc)
        res.exit_code = proc.returncode
    # drain anything left in the queue
    while True:
        try:
            line = q.get_nowait()
        except queue.Empty:
            break
        if line:
            tail.append(line)
            if on_line:
                on_line(line)
            info = parse_line(line)
            if info.get("type") == "success":
                res.success, res.success_path, res.reported_bytes = True, info["path"], info["bytes"]
            elif info.get("type") == "failure":
                res.failure_reason = info["reason"]
    res.lines = list(tail)
    res.duration = time.time() - t0
    return res
