"""The 'Downloaded Mods' view: what is on disk, plus helpers to use it with Project Zomboid."""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .steamcmd import content_root, dir_size
from .verify import find_mod_infos, parse_mod_info


@dataclass
class LibraryEntry:
    item_id: str
    path: str
    size: int = 0
    mod_names: list = field(default_factory=list)
    has_mod_info: bool = False


def scan_library(download_dir: str | Path) -> list[LibraryEntry]:
    root = content_root(download_dir)
    out: list[LibraryEntry] = []
    try:
        entries = sorted((p for p in root.iterdir() if p.is_dir() and p.name.isdigit()),
                         key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return out
    for p in entries:
        infos = find_mod_infos(p)
        names = []
        for mi in infos:
            meta = parse_mod_info(mi)
            names.append(meta.get("name") or meta.get("id") or mi.parent.name)
        out.append(LibraryEntry(item_id=p.name, path=str(p), size=dir_size(p),
                                mod_names=names, has_mod_info=bool(infos)))
    return out


def is_downloaded(download_dir: str | Path, item_id: str) -> bool:
    p = content_root(download_dir) / str(item_id)
    try:
        return p.is_dir() and any(p.iterdir())
    except OSError:
        return False


def count_downloaded(download_dir: str | Path) -> int:
    try:
        return sum(1 for p in content_root(download_dir).iterdir() if p.is_dir() and p.name.isdigit())
    except OSError:
        return 0


def install_to_zomboid(item_path: str | Path, zomboid_dir: str | Path) -> list[str]:
    """Copy each mod folder from <item>/mods/* into <Zomboid>/mods/ (the original download is left untouched).

    Returns the names of the mod folders copied. Raises FileNotFoundError if the item has no 'mods' folder.
    """
    src_mods = Path(item_path) / "mods"
    if not src_mods.is_dir():
        raise FileNotFoundError(f"No 'mods' folder inside {item_path}; nothing to install.")
    dest_mods = Path(zomboid_dir) / "mods"
    dest_mods.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for mod in sorted(p for p in src_mods.iterdir() if p.is_dir()):
        shutil.copytree(mod, dest_mods / mod.name, dirs_exist_ok=True)
        copied.append(mod.name)
    return copied
