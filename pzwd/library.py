"""The 'Downloaded Mods' view: SteamCMD downloads plus mods found in the Zomboid mods folder."""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .installed import Registry
from .parsing import item_id_from_page_url
from .steamcmd import content_root, dir_size
from .verify import find_mod_infos, parse_mod_info, read_manifest_entry


@dataclass
class LibraryEntry:
    item_id: str                 # Workshop ID, or "" for a local mod that is not linked to the Workshop
    path: str                    # SteamCMD download folder, or "" if it no longer exists
    size: int = 0
    mod_names: list = field(default_factory=list)
    has_mod_info: bool = False
    zomboid_folders: list = field(default_factory=list)   # mod folders found in <Zomboid>/mods
    zomboid_paths: list = field(default_factory=list)
    link_source: str = ""        # download | installed | mod.info | manual | "" (not linked)
    local_name: str = ""         # folder name, for mods that are not linked

    @property
    def key(self) -> str:
        return self.item_id or f"local:{self.local_name}"

    @property
    def in_downloads(self) -> bool:
        return bool(self.path)

    @property
    def in_zomboid(self) -> bool:
        return bool(self.zomboid_folders)

    @property
    def folder_to_open(self) -> str:
        return self.path or (self.zomboid_paths[0] if self.zomboid_paths else "")


@dataclass
class LocalMod:
    folder: str
    path: str
    size: int = 0
    names: list = field(default_factory=list)
    url_id: str = ""             # Workshop ID found in mod.info's url= line, if it points at a Workshop page


def mod_folder_names(item_path: str | Path) -> list[str]:
    """Names of the mod folders inside a download (<item>/mods/*)."""
    try:
        return sorted(p.name for p in (Path(item_path) / "mods").iterdir() if p.is_dir())
    except OSError:
        return []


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


def scan_zomboid_mods(zomboid_dir: str | Path) -> list[LocalMod]:
    """Every folder in <Zomboid>/mods that contains a mod.info (Build 41 and Build 42 layouts)."""
    root = Path(zomboid_dir) / "mods"
    try:
        dirs = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return []
    out: list[LocalMod] = []
    for p in dirs:
        infos = find_mod_infos(p)
        if not infos:
            continue                          # not a mod folder
        names: list[str] = []
        url_id = ""
        for mi in infos:
            meta = parse_mod_info(mi)
            names.append(meta.get("name") or meta.get("id") or p.name)
            if not url_id:
                url_id = item_id_from_page_url(meta.get("url", "")) or ""
        out.append(LocalMod(folder=p.name, path=str(p), size=dir_size(p),
                            names=list(dict.fromkeys(names)), url_id=url_id))
    return out


def build_library(download_dir: str | Path, zomboid_dir: str | Path,
                  registry: Registry | None = None) -> list[LibraryEntry]:
    """Downloads + Zomboid mods, merged by Workshop ID.

    While a download exists, what it contains is saved to the registry. After the download is deleted
    the matching Zomboid mod folders are still recognised through the registry, so they keep their
    Workshop ID and can still be checked for updates.
    """
    downloads = scan_library(download_dir)
    by_id = {e.item_id: e for e in downloads}
    for e in downloads:
        e.link_source = "download"
        if registry is not None:
            manifest = read_manifest_entry(download_dir, e.item_id) or {}
            ts = manifest.get("timeupdated", "")
            registry.learn(e.item_id, mod_folder_names(e.path), int(ts) if str(ts).isdigit() else None)

    folder_to_id = registry.folder_map() if registry is not None else {}
    for e in downloads:                       # also covers installs made before the registry existed
        for f in mod_folder_names(e.path):
            folder_to_id.setdefault(f.casefold(), e.item_id)

    linked_only: list[LibraryEntry] = []
    unlinked: list[LibraryEntry] = []
    for lm in scan_zomboid_mods(zomboid_dir):
        wid = folder_to_id.get(lm.folder.casefold(), "")
        source = ""
        if wid:
            rec = registry.get(wid) if registry is not None else None
            source = "manual" if rec and rec.get("source") == "manual" else \
                ("download" if wid in by_id else "installed")
        elif lm.url_id:
            wid, source = lm.url_id, "mod.info"
        if not wid:
            unlinked.append(LibraryEntry(item_id="", path="", size=lm.size, mod_names=list(lm.names),
                                         has_mod_info=True, zomboid_folders=[lm.folder],
                                         zomboid_paths=[lm.path], local_name=lm.folder))
            continue
        e = by_id.get(wid)
        if e is None:
            e = LibraryEntry(item_id=wid, path="", has_mod_info=True, link_source=source)
            by_id[wid] = e
            linked_only.append(e)
        if not e.in_downloads:
            e.size += lm.size
            e.mod_names.extend(n for n in lm.names if n not in e.mod_names)
        e.zomboid_folders.append(lm.folder)
        e.zomboid_paths.append(lm.path)
    return downloads + linked_only + unlinked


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

    Files are overwritten, never deleted, so a file removed in a newer version of a mod stays behind.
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
