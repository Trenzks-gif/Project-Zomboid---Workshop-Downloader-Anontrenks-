"""Mod load order: collect downloaded mods, sort by their declared requirements, export for servers.

What is verified (from server-hosting guides for Build 42):
  * Servers read `WorkshopItems=` (Workshop IDs) and `Mods=` (Mod IDs) from the server .ini,
    both semicolon-separated.
  * Order in `Mods=` is the load order and a mod's requirements must come before it.
  * A mod declares requirements in `mod.info` as `require=` (Mod IDs, comma-separated, usually with a
    leading backslash). In Build 42 this lives in the version folder (e.g. `42/mod.info`).
Writing the single-player Mods menu is deliberately NOT here: its file format has not been verified.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .steamcmd import content_root
from .verify import find_mod_infos, parse_mod_info


@dataclass
class ModEntry:
    mod_id: str
    workshop_id: str
    name: str = ""
    requires: list = field(default_factory=list)
    incompatible: list = field(default_factory=list)
    path: str = ""

    @property
    def label(self) -> str:
        return self.name or self.mod_id


@dataclass
class Issue:
    level: str          # "warn" | "info"
    mod_id: str
    text: str


def split_ids(value: str) -> list[str]:
    """`\\ModA,\\ModB` or `ModA;ModB` -> ["ModA", "ModB"]."""
    out = []
    for part in re.split(r"[;,]", value or ""):
        part = part.strip().lstrip("\\").strip()
        if part:
            out.append(part)
    return out


_VERSION = re.compile(r"^\d+(\.\d+)*$")


def _version_key(folder_name: str) -> tuple:
    """`42.13` -> (42, 13). Non-version folders (the mod's own root folder) rank lowest."""
    if _VERSION.match(folder_name):
        return tuple(int(x) for x in folder_name.split("."))
    return (-1,)


def collect_mods(download_dir: str | Path) -> list[ModEntry]:
    """One entry per Mod ID found in the downloaded Workshop items.

    Build 42 mods can have a root mod.info and one per version folder. For each Mod ID the newest
    version folder wins, because that is where current requirements are declared.
    """
    root = content_root(download_dir)
    entries: list[ModEntry] = []
    seen: set[str] = set()
    try:
        items = sorted(p for p in root.iterdir() if p.is_dir() and p.name.isdigit())
    except OSError:
        return entries
    for item in items:
        best: dict[str, tuple] = {}
        for mi in find_mod_infos(item):
            meta = parse_mod_info(mi)
            mod_id = meta.get("id", "").strip()
            if not mod_id:
                continue
            key = _version_key(mi.parent.name)
            if mod_id not in best or key > best[mod_id][0]:
                best[mod_id] = (key, mi, meta)
        for mod_id, (_key, mi, meta) in sorted(best.items()):
            if mod_id in seen:
                continue                      # same Mod ID in two Workshop items: keep the first
            seen.add(mod_id)
            entries.append(ModEntry(
                mod_id=mod_id, workshop_id=item.name, name=meta.get("name", ""),
                requires=split_ids(meta.get("require", "")),
                incompatible=split_ids(meta.get("incompatible", "")),
                path=str(mi.parent)))
    return entries


def sort_by_dependencies(entries: list[ModEntry], preferred: list[str] | None = None
                         ) -> tuple[list[ModEntry], list[str]]:
    """Keep the preferred order, but pull each mod's requirements in front of it.

    Returns (sorted entries, notes about circular requirements).
    """
    by_id = {e.mod_id: e for e in entries}
    pref = [i for i in (preferred or []) if i in by_id]
    base = list(dict.fromkeys(pref + [e.mod_id for e in entries]))
    order: list[str] = []
    state: dict[str, int] = {}
    notes: list[str] = []

    def visit(mid: str, chain: list[str]) -> None:
        if state.get(mid) == 2:
            return
        if state.get(mid) == 1:
            notes.append("Circular requirement: " + " -> ".join(chain + [mid]))
            return
        state[mid] = 1
        for dep in by_id[mid].requires:
            if dep in by_id:
                visit(dep, chain + [mid])
        state[mid] = 2
        order.append(mid)

    for mid in base:
        visit(mid, [])
    return [by_id[i] for i in order], notes


def check_order(ordered: list[ModEntry]) -> list[Issue]:
    pos = {e.mod_id: i for i, e in enumerate(ordered)}
    issues: list[Issue] = []
    for i, e in enumerate(ordered):
        for dep in e.requires:
            if dep not in pos:
                issues.append(Issue("info", e.mod_id,
                                    f"{e.label} requires '{dep}', which is not among your downloaded mods "
                                    "(it may be a game or built-in mod)."))
            elif pos[dep] > i:
                issues.append(Issue("warn", e.mod_id,
                                    f"{e.label} is listed before its requirement '{dep}'."))
        for bad in e.incompatible:
            if bad in pos:
                issues.append(Issue("warn", e.mod_id, f"{e.label} is marked incompatible with '{bad}'."))
    return issues


def server_lines(ordered: list[ModEntry]) -> tuple[str, str]:
    """(`WorkshopItems=...`, `Mods=...`) for a server .ini."""
    mods = ";".join(e.mod_id for e in ordered)
    workshop = ";".join(dict.fromkeys(e.workshop_id for e in ordered))
    return f"WorkshopItems={workshop}", f"Mods={mods}"


def apply_to_server_ini(path: str | Path, ordered: list[ModEntry]) -> Path | None:
    """Replace the Mods= and WorkshopItems= lines, keep every other line, back the file up first.

    Returns the backup path (None if the file did not exist yet).
    """
    p = Path(path)
    backup: Path | None = None
    text = ""
    if p.exists():
        # Read raw bytes: text mode would silently turn Windows line endings into "\n" before we look.
        text = p.read_bytes().decode("utf-8", errors="replace")
        backup = p.with_name(f"{p.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(p, backup)
    newline = "\r\n" if "\r\n" in text else "\n"
    workshop, mods = server_lines(ordered)
    replacement = {"Mods": mods, "WorkshopItems": workshop}
    done: set[str] = set()
    out: list[str] = []
    for line in text.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in replacement:
            if key not in done:
                out.append(replacement[key])
                done.add(key)
            continue                          # drop duplicate lines of the same key
        out.append(line)
    for key in ("WorkshopItems", "Mods"):
        if key not in done:
            out.append(replacement[key])
    # Write bytes too, so Windows does not turn "\r\n" into "\r\r\n".
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes((newline.join(out) + newline).encode("utf-8"))
    os.replace(tmp, p)
    return backup
