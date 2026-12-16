"""Extract Workshop item IDs from whatever the user pastes."""
from __future__ import annotations

import re
from urllib.parse import urlparse, parse_qs

_SPLIT = re.compile(r"[\s,;]+")
_PATH_ID = re.compile(r"/(?:filedetails|CommunityFilePage)/(\d{5,20})")


def _id_from_token(token: str) -> str | None:
    token = token.strip().strip("<>\"'()[]")
    if not token:
        return None
    if token.isdigit():
        return token if 5 <= len(token) <= 20 else None
    candidate = token if "://" in token else ("https://" + token if "." in token.split("/")[0] else token)
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None
    ids = parse_qs(parsed.query).get("id")
    if ids and ids[0].isdigit() and 5 <= len(ids[0]) <= 20:
        return ids[0]
    m = _PATH_ID.search(parsed.path) or _PATH_ID.search(token)
    if m:
        return m.group(1)
    return None


def extract_workshop_ids(text: str) -> tuple[list[str], list[str]]:
    """Return (unique ids in input order, tokens that could not be understood)."""
    ids: list[str] = []
    bad: list[str] = []
    for token in _SPLIT.split(text or ""):
        if not token:
            continue
        wid = _id_from_token(token)
        if wid is None:
            bad.append(token)
        elif wid not in ids:
            ids.append(wid)
    return ids, bad


def item_id_from_page_url(url: str) -> str | None:
    """ID of the mod/collection shown by a Steam Workshop page URL, or None for browse/search pages."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if "steamcommunity.com" not in parsed.netloc or "filedetails" not in parsed.path.lower():
        return None
    ids = parse_qs(parsed.query).get("id")
    return ids[0] if ids and ids[0].isdigit() else None


def extract_single_id(text: str) -> str | None:
    ids, _ = extract_workshop_ids(text)
    return ids[0] if ids else None
