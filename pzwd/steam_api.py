"""Steam Web API access: item details and collection resolution.

SteamCMD cannot download a collection, so collections are resolved here into
individual item IDs. Both endpoints used are public (no API key).

Primary method : ISteamRemoteStorage/GetCollectionDetails + GetPublishedFileDetails
Fallback method: scrape the public collection web page for item IDs (used only
                 if the API itself cannot be reached or returns an HTTP error).
Last resort    : the UI lets the user paste a list of IDs/URLs manually.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .constants import (API_COLLECTION_DETAILS, API_PUBLISHED_DETAILS, PZ_APP_ID,
                        USER_AGENT, WORKSHOP_PAGE)

FILETYPE_COLLECTION = 2

# availability values
AVAILABLE = "available"
NOT_FOUND = "not_found"
PRIVATE = "private"
FRIENDS_ONLY = "friends_only"
BANNED = "banned"
WRONG_APP = "wrong_app"
UNKNOWN = "unknown"

AVAILABILITY_TEXT = {
    AVAILABLE: "Available",
    NOT_FOUND: "Not found (deleted, hidden or never existed)",
    PRIVATE: "Private / inaccessible",
    FRIENDS_ONLY: "Friends-only (needs a Steam account that is friends with the author)",
    BANNED: "Removed by Steam / moderation",
    WRONG_APP: "Belongs to a different game, not Project Zomboid",
    UNKNOWN: "Could not be checked",
}


class SteamApiError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind            # network | http | bad_response | not_collection | collection_unavailable
        self.message = message


@dataclass
class ItemInfo:
    item_id: str
    title: str = ""
    size: Optional[int] = None
    result: int = 0
    visibility: int = 0
    banned: bool = False
    consumer_app_id: int = 0
    file_type: int = 0
    time_updated: int = 0
    availability: str = UNKNOWN


@dataclass
class CollectionEntry:
    item_id: str
    info: Optional[ItemInfo] = None
    source_collection: str = ""

    @property
    def name(self) -> str:
        return self.info.title if self.info and self.info.title else ""

    @property
    def availability(self) -> str:
        return self.info.availability if self.info else UNKNOWN

    @property
    def available(self) -> bool:
        return self.availability == AVAILABLE


@dataclass
class CollectionResult:
    collection_id: str
    title: str = ""
    entries: list = field(default_factory=list)
    nested: list = field(default_factory=list)
    method: str = "api"
    warnings: list = field(default_factory=list)


def _to_int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _post(url: str, data: dict, timeout: float = 20.0, retries: int = 2) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8")
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError as e:
                raise SteamApiError("bad_response", f"Steam returned a response that is not valid JSON ({e}).")
        except urllib.error.HTTPError as e:
            last = SteamApiError("http", f"Steam API returned HTTP {e.code} {e.reason}.")
            if e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = SteamApiError("network", f"Could not reach the Steam API ({getattr(e, 'reason', e)}).")
        if attempt < retries:
            import time
            time.sleep(1.5 * (attempt + 1))
    assert last is not None
    raise last


def classify_info(info: ItemInfo) -> str:
    if info.result == 9:
        return NOT_FOUND
    if info.result == 15:
        return PRIVATE
    if info.result != 1:
        return UNKNOWN
    if info.banned:
        return BANNED
    if info.visibility == 2:
        return PRIVATE
    if info.visibility == 1:
        return FRIENDS_ONLY
    if info.consumer_app_id and info.consumer_app_id != PZ_APP_ID:
        return WRONG_APP
    return AVAILABLE


def get_details(item_ids: list[str], timeout: float = 20.0, chunk: int = 50) -> dict[str, ItemInfo]:
    """Look up details for many items. Items missing from the reply are marked not_found/unknown."""
    out: dict[str, ItemInfo] = {}
    for i in range(0, len(item_ids), chunk):
        batch = item_ids[i:i + chunk]
        data = {"itemcount": str(len(batch))}
        for n, wid in enumerate(batch):
            data[f"publishedfileids[{n}]"] = wid
        payload = _post(API_PUBLISHED_DETAILS, data, timeout)
        details = (payload.get("response") or {}).get("publishedfiledetails") or []
        for d in details:
            wid = str(d.get("publishedfileid", ""))
            if not wid:
                continue
            info = ItemInfo(
                item_id=wid,
                title=html.unescape(d.get("title") or ""),
                size=_to_int(d.get("file_size"), 0) or None,
                result=_to_int(d.get("result")),
                visibility=_to_int(d.get("visibility")),
                banned=bool(_to_int(d.get("banned"))),
                consumer_app_id=_to_int(d.get("consumer_app_id")),
                file_type=_to_int(d.get("file_type")),
                time_updated=_to_int(d.get("time_updated")),
            )
            info.availability = classify_info(info)
            out[wid] = info
        for wid in batch:
            if wid not in out:
                out[wid] = ItemInfo(item_id=wid, result=9, availability=NOT_FOUND)
    return out


def _collection_children(collection_id: str, timeout: float) -> list[tuple[str, int]]:
    payload = _post(API_COLLECTION_DETAILS,
                    {"collectioncount": "1", "publishedfileids[0]": collection_id}, timeout)
    details = (payload.get("response") or {}).get("collectiondetails") or []
    if not details:
        raise SteamApiError("bad_response", "Steam returned no collection details.")
    d = details[0]
    result = _to_int(d.get("result"))
    if result != 1:
        raise SteamApiError(
            "collection_unavailable",
            f"Steam could not return this collection (result code {result}). It may be private, "
            "friends-only, deleted, or the ID may belong to a single mod rather than a collection.")
    return [(str(c.get("publishedfileid")), _to_int(c.get("filetype"))) for c in d.get("children") or []]


_SCRAPE_ID = re.compile(r'id="sharedfile_(\d+)"')
_SCRAPE_TITLE = re.compile(r'<div class="workshopItemTitle">(.*?)</div>', re.S)


def _scrape_collection(collection_id: str, timeout: float) -> tuple[str, list[str]]:
    req = urllib.request.Request(WORKSHOP_PAGE.format(id=collection_id), headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SteamApiError("network", f"Could not load the collection web page ({getattr(e, 'reason', e)}).")
    ids: list[str] = []
    for m in _SCRAPE_ID.finditer(text):
        if m.group(1) not in ids:
            ids.append(m.group(1))
    t = _SCRAPE_TITLE.search(text)
    return (html.unescape(t.group(1).strip()) if t else ""), ids


def resolve_collection(collection_id: str, timeout: float = 20.0, max_depth: int = 3,
                       progress: Callable[[str], None] | None = None) -> CollectionResult:
    """Resolve a collection (and any nested collections) into individual items with names/availability."""
    say = progress or (lambda _m: None)
    result = CollectionResult(collection_id=collection_id)

    say("Looking up collection…")
    head: Optional[ItemInfo] = None
    try:
        head = get_details([collection_id], timeout).get(collection_id)
    except SteamApiError as e:
        result.warnings.append(f"Could not read the collection's title: {e.message}")
    if head and head.result == 1:
        result.title = head.title

    seen_collections: set[str] = set()
    item_order: list[tuple[str, str]] = []   # (item_id, via collection)
    seen_items: set[str] = set()

    def walk(cid: str, depth: int) -> None:
        if cid in seen_collections:
            return
        seen_collections.add(cid)
        say(f"Reading collection {cid}…")
        children = _collection_children(cid, timeout)
        for child_id, ftype in children:
            if ftype == FILETYPE_COLLECTION:
                if depth + 1 > max_depth:
                    result.warnings.append(f"Nested collection {child_id} skipped (nesting deeper than {max_depth}).")
                    continue
                result.nested.append(child_id)
                try:
                    walk(child_id, depth + 1)
                except SteamApiError as e:
                    result.warnings.append(f"Nested collection {child_id} could not be read: {e.message}")
            elif child_id not in seen_items:
                seen_items.add(child_id)
                item_order.append((child_id, cid))

    try:
        walk(collection_id, 0)
    except SteamApiError as e:
        if e.kind == "collection_unavailable" and head and head.result == 1 and head.file_type == 0:
            raise SteamApiError(
                "not_collection",
                "This ID is a single Workshop item, not a collection. Use the single-mod box instead.")
        if e.kind not in ("network", "http", "bad_response"):
            raise
        say("Steam API unavailable, trying the collection web page instead…")
        title, ids = _scrape_collection(collection_id, timeout)
        if not ids:
            raise SteamApiError(
                e.kind, f"{e.message} The web-page fallback found no items either. "
                        "Paste the mod IDs/URLs manually into the single-mod box.")
        result.method = "web page (fallback)"
        result.title = result.title or title
        result.warnings.append("Collection read from the public web page because the API failed; "
                               "the list may be incomplete for very large collections.")
        item_order = [(i, collection_id) for i in ids]

    ids_only = [i for i, _ in item_order]
    infos: dict[str, ItemInfo] = {}
    if ids_only:
        say(f"Checking {len(ids_only)} mods…")
        try:
            infos = get_details(ids_only, timeout)
        except SteamApiError as e:
            result.warnings.append(f"Mod names/availability could not be checked: {e.message}")
    for wid, via in item_order:
        result.entries.append(CollectionEntry(item_id=wid, info=infos.get(wid), source_collection=via))
    return result
