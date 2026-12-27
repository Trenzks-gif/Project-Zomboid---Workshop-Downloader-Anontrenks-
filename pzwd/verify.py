"""Check that downloaded Workshop content is actually usable.

A SteamCMD "Success" line only means Steam delivered something. These checks look at
what is really on disk. Small mods are not assumed broken: size is only compared
against Steam's own reported size for the item, when that is known.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .steamcmd import acf_path, content_dir, dir_size, staging_root

OK, WARN, FAIL = "ok", "warn", "fail"
MAX_DEPTH = 5


@dataclass
class Check:
    name: str
    level: str          # ok / warn / fail
    detail: str


@dataclass
class ModInfo:
    folder: str                 # path of the folder that holds mod.info
    name: str = ""
    mod_id: str = ""
    size: int = 0


@dataclass
class VerifyResult:
    item_id: str
    path: str
    level: str = OK
    checks: list = field(default_factory=list)
    size: int = 0
    file_count: int = 0
    mods: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.level != FAIL

    @property
    def mod_names(self) -> list[str]:
        return [m.name or m.mod_id or Path(m.folder).name for m in self.mods]

    def add(self, name: str, level: str, detail: str) -> None:
        self.checks.append(Check(name, level, detail))
        if level == FAIL:
            self.level = FAIL
        elif level == WARN and self.level == OK:
            self.level = WARN

    def problems(self) -> list[str]:
        return [f"{c.name}: {c.detail}" for c in self.checks if c.level in (WARN, FAIL)]

    def summary(self) -> str:
        if self.level == OK:
            return "All checks passed"
        return "; ".join(self.problems())


def parse_mod_info(path: Path) -> dict:
    """mod.info is simple key=value text. Returns lower-cased keys."""
    data: dict = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return data
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith(("//", "#")):
            k, _, v = line.partition("=")
            data.setdefault(k.strip().lower(), v.strip())
    return data


def find_mod_infos(root: Path, max_depth: int = MAX_DEPTH) -> list[Path]:
    """Find mod.info files (Build 41 has mods/<Mod>/mod.info, Build 42 also uses mods/<Mod>/<ver>/mod.info)."""
    found: list[Path] = []
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        if len(Path(dirpath).parts) - base_depth >= max_depth:
            dirnames[:] = []
        for fn in filenames:
            if fn.lower() == "mod.info":
                found.append(Path(dirpath) / fn)
    return sorted(found)


def verify_local_mods(folders: list[str], key: str) -> VerifyResult:
    """Check mod folders that sit in <Zomboid>/mods (there is no SteamCMD download to compare with).

    Only things that can be judged from the folder itself: it exists, has files, has a readable
    mod.info with an id, and is not mostly empty files. Size against Steam cannot be checked here.
    """
    r = VerifyResult(item_id=key, path=folders[0] if folders else "")
    if not folders:
        r.add("Folder exists", FAIL, "No mod folder was found in the Zomboid mods folder.")
        return r
    for f in folders:
        root = Path(f)
        label = root.name
        if not root.is_dir():
            r.add(f"{label}: folder exists", FAIL, f"Missing: {root}")
            continue
        files = zero = 0
        for dp, _dn, fns in os.walk(root):
            for fn in fns:
                files += 1
                try:
                    if os.path.getsize(os.path.join(dp, fn)) == 0:
                        zero += 1
                except OSError:
                    pass
        r.file_count += files
        r.size += dir_size(root)
        if files == 0:
            r.add(f"{label}: not empty", FAIL, "The folder contains no files.")
            continue
        infos = find_mod_infos(root)
        if not infos:
            r.add(f"{label}: mod.info present", FAIL,
                  "No mod.info found. Project Zomboid needs it to recognise a mod.")
            continue
        broken = [p for p in infos if p.stat().st_size == 0]
        if broken:
            r.add(f"{label}: mod.info present", FAIL, f"{len(broken)} mod.info file(s) are empty.")
            continue
        metas = [(p, parse_mod_info(p)) for p in infos]
        for p, meta in metas:
            r.mods.append(ModInfo(folder=str(p.parent), name=meta.get("name", ""), mod_id=meta.get("id", ""),
                                  size=dir_size(p.parent)))
        if any(not m.get("id") for _p, m in metas):
            r.add(f"{label}: mod.info has an id", WARN, "A mod.info has no 'id=' line, so the game can't enable it by ID.")
        else:
            r.add(f"{label}: mod.info present", OK, f"{len(infos)} mod.info found, {files} files")
        if zero and zero / files > 0.5:
            r.add(f"{label}: zero-byte files", WARN, f"{zero} of {files} files are empty.")
    return r


def combine(key: str, parts: list[tuple[str, VerifyResult]]) -> VerifyResult:
    """Merge results from several places (e.g. the download and the Zomboid copy) into one row."""
    out = VerifyResult(item_id=key, path=parts[0][1].path if parts else "")
    for label, res in parts:
        for c in res.checks:
            out.add(f"{label}: {c.name}", c.level, c.detail)
        out.size = out.size or res.size
        out.file_count += res.file_count
        out.mods.extend(res.mods)
    return out


_ACF_ITEM = re.compile(r'"(\d+)"\s*\{(?P<body>[^{}]*)\}', re.S)


def read_manifest_entry(download_dir: str | Path, item_id: str) -> Optional[dict]:
    """Read SteamCMD's appworkshop_108600.acf entry for an item (size, timeupdated, manifest)."""
    p = acf_path(download_dir)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # The file has WorkshopItemsInstalled and WorkshopItemDetails sections; merge entries for this id.
    merged: dict = {}
    for m in _ACF_ITEM.finditer(text):
        if m.group(1) == str(item_id):
            for k, v in re.findall(r'"(\w+)"\s+"([^"]*)"', m.group("body")):
                merged.setdefault(k.lower(), v)
    return merged or None


def verify_item(download_dir: str | Path, item_id: str, expected_size: Optional[int] = None) -> VerifyResult:
    root = content_dir(download_dir, item_id)
    r = VerifyResult(item_id=str(item_id), path=str(root))

    # 1. folder exists
    if not root.is_dir():
        r.add("Folder exists", FAIL, f"Expected folder is missing: {root}")
        return r
    r.add("Folder exists", OK, str(root))

    # 2. not empty
    files = 0
    zero_byte = 0
    for _dp, _dn, fns in os.walk(root):
        for fn in fns:
            files += 1
            try:
                if os.path.getsize(os.path.join(_dp, fn)) == 0:
                    zero_byte += 1
            except OSError:
                pass
    r.file_count = files
    r.size = dir_size(root)
    if files == 0:
        r.add("Not empty", FAIL, "The folder contains no files.")
        return r
    r.add("Not empty", OK, f"{files} files, {r.size:,} bytes")

    # 3. leftover partial download
    stage = staging_root(download_dir) / str(item_id)
    if stage.is_dir() and dir_size(stage) > 0:
        r.add("No partial download left", WARN,
              "A partial download for this item is still in SteamCMD's staging folder (an update may be "
              "incomplete). Re-download to repair.")
    else:
        r.add("No partial download left", OK, "No leftover staging data")

    # 4. metadata (mod.info)
    infos = find_mod_infos(root)
    if not infos:
        r.add("mod.info present", FAIL,
              "No mod.info found. Project Zomboid needs it to recognise a mod, so this download is incomplete, "
              "or this Workshop item is not a mod.")
    else:
        empty = [p for p in infos if p.stat().st_size == 0]
        for p in infos:
            meta = parse_mod_info(p)
            folder = p.parent
            r.mods.append(ModInfo(folder=str(folder), name=meta.get("name", ""), mod_id=meta.get("id", ""),
                                  size=dir_size(folder)))
        if empty:
            r.add("mod.info present", FAIL, f"{len(empty)} mod.info file(s) are empty (corrupt download).")
        else:
            names = ", ".join(r.mod_names[:4]) + ("…" if len(r.mods) > 4 else "")
            r.add("mod.info present", OK, f"{len(infos)} mod.info found ({names})")
            if all(not m.name for m in r.mods):
                r.add("mod.info has a name", WARN, "mod.info has no 'name=' line; the game may show it oddly.")

    # 5. other zero-byte files (informational; some mods ship empty placeholder files)
    if zero_byte and files and zero_byte / files > 0.5:
        r.add("Zero-byte files", WARN, f"{zero_byte} of {files} files are empty.")

    # 6. size vs Steam's reported size (only when known)
    if expected_size and expected_size > 0:
        ratio = r.size / expected_size
        if ratio < 0.5:
            r.add("Size matches Steam", FAIL,
                  f"On disk {r.size:,} B vs {expected_size:,} B reported by Steam ({ratio:.0%}); likely incomplete.")
        elif ratio < 0.9:
            r.add("Size matches Steam", WARN,
                  f"On disk {r.size:,} B vs {expected_size:,} B reported by Steam ({ratio:.0%}).")
        else:
            r.add("Size matches Steam", OK, f"{ratio:.0%} of Steam's reported size")

    # 7. manifest consistency
    entry = read_manifest_entry(download_dir, item_id)
    if entry is None:
        r.add("SteamCMD manifest", WARN, "No manifest entry found for this item (appworkshop_108600.acf).")
    else:
        try:
            msize = int(entry.get("size", "0"))
        except ValueError:
            msize = 0
        if msize and abs(msize - r.size) > max(1024, 0.02 * msize):
            r.add("SteamCMD manifest", WARN,
                  f"Manifest says {msize:,} B but {r.size:,} B are on disk; files may have been changed or removed.")
        else:
            r.add("SteamCMD manifest", OK, "Manifest entry matches")
    return r
