"""Update checker: is the copy on disk older than what is on the Workshop?

Steam reports when each Workshop item was last updated (`time_updated`). SteamCMD records a
`timeupdated` value for every installed item in appworkshop_108600.acf. An update is flagged only
when Steam's time is newer than the recorded one, so the rule stays safe whichever moment
SteamCMD actually records.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import steam_api
from .verify import read_manifest_entry

UP_TO_DATE = "up_to_date"
UPDATE = "update"
UNKNOWN = "unknown"
UNAVAILABLE = "unavailable"

STATE_TEXT = {
    UP_TO_DATE: "Up to date",
    UPDATE: "Update available",
    UNKNOWN: "Unknown",
    UNAVAILABLE: "Unavailable on Steam",
}


@dataclass
class UpdateStatus:
    item_id: str
    name: str = ""
    state: str = UNKNOWN
    local_ts: Optional[int] = None
    remote_ts: Optional[int] = None
    detail: str = ""


def _int(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n or None


def check_updates(download_dir: str | Path, item_ids: Iterable[str],
                  get_details: Callable = steam_api.get_details,
                  fallback_ts: dict | None = None) -> list[UpdateStatus]:
    """Compare every item. Raises steam_api.SteamApiError if Steam cannot be reached at all.

    The local version comes from SteamCMD's manifest while the download exists. `fallback_ts`
    ({workshop id: recorded time}) covers mods whose download was deleted but that are still installed.
    """
    ids = [str(i) for i in item_ids]
    details = get_details(ids) if ids else {}
    out: list[UpdateStatus] = []
    for wid in ids:
        info = details.get(wid)
        st = UpdateStatus(item_id=wid, name=info.title if info else "")
        if info is None or info.availability == steam_api.UNKNOWN:
            st.detail = "Steam did not return details for this item."
            out.append(st)
            continue
        if info.availability != steam_api.AVAILABLE:
            st.state = UNAVAILABLE
            st.detail = steam_api.AVAILABILITY_TEXT.get(info.availability, info.availability)
            out.append(st)
            continue
        st.remote_ts = _int(info.time_updated)
        entry = read_manifest_entry(download_dir, wid)
        st.local_ts = _int(entry.get("timeupdated")) if entry else None
        if st.local_ts is None and fallback_ts:
            st.local_ts = _int(fallback_ts.get(wid))
        if st.remote_ts is None:
            st.detail = "Steam did not report an update time."
        elif st.local_ts is None:
            st.detail = "No local version recorded. Re-download once so future checks work."
        elif st.remote_ts > st.local_ts:
            st.state = UPDATE
            st.detail = "A newer version exists on the Workshop."
        else:
            st.state = UP_TO_DATE
        out.append(st)
    return out
