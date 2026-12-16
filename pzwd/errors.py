"""Turn SteamCMD output into specific, explained errors.

Order matters: the first matching rule wins, so more specific rules come first.
Every rule gives a plain-language explanation and a suggested fix.
"""
from __future__ import annotations

import re
from typing import Optional

from .models import ErrorInfo
from .steamcmd import RunResult


def _e(code, title, explanation, solution, retryable=True) -> ErrorInfo:
    return ErrorInfo(code, title, explanation, solution, retryable)


# (code, regex over the whole output, builder)
_OUTPUT_RULES = [
    ("DISK_FULL", re.compile(r"disk full|not enough (?:disk )?space|no space left|insufficient disk|ENOSPC|"
                             r"There is not enough space|Disk write failure.*space", re.I),
     lambda: _e("DISK_FULL", "Not enough disk space",
                "SteamCMD could not write the download because the drive is full.",
                "Free up space on the download drive or choose a different download folder in Settings, then retry.")),
    ("PERMISSION", re.compile(r"permission denied|access is denied|EACCES|Failed to write|"
                              r"Disk write failure|Failed to create folder|read-only file system", re.I),
     lambda: _e("PERMISSION", "Permission denied writing files",
                "SteamCMD is not allowed to write to the download folder (or a file in it is locked).",
                "Pick a download folder you own (not Program Files or a system folder), close programs that may "
                "lock the files, or run the app with the needed permissions, then retry.")),
    ("RATE_LIMIT", re.compile(r"Rate Limit Exceeded", re.I),
     lambda: _e("RATE_LIMIT", "Steam is rate limiting this connection",
                "Steam has temporarily blocked further logins from this network because of too many attempts.",
                "Wait 15-30 minutes, lower the concurrency to 1, then retry.")),
    ("LOGIN_FAILED", re.compile(r"Login Failure|FAILED login|Failed to log in|Invalid Password|"
                                r"Account Logon Denied|Two[- ]?factor|Steam Guard", re.I),
     lambda: _e("LOGIN_FAILED", "Steam login failed",
                "SteamCMD could not log in. For anonymous mode this means Steam refused the anonymous session; "
                "for account mode the cached login is missing/expired or Steam Guard is required.",
                "Retry in a few minutes. For account mode, open SteamCMD manually once and run "
                "'login <username>' to cache your credentials (the app never asks for your password).")),
    ("INIT_FAILED", re.compile(r"Failed to init(?:ialize)? SDK|Steam console client.*(?:fail|unable)|"
                               r"Fatal Error|error while loading shared libraries|libstdc\+\+|"
                               r"Failed to load (?:steamclient|library)|Unable to (?:locate|find) (?:the )?steamclient|"
                               r"steamclient\.so", re.I),
     lambda: _e("INIT_FAILED", "SteamCMD failed to initialise",
                "SteamCMD started but could not set itself up (missing/broken files or missing system libraries).",
                "Use Settings → 'Install / Repair SteamCMD'. On Linux 64-bit systems also install the 32-bit "
                "libraries (e.g. 'sudo apt install lib32gcc-s1 lib32stdc++6').", retryable=False)),
    ("SERVERS_UNAVAILABLE", re.compile(r"Service Unavailable|Steam (?:servers?|network).{0,40}(?:unavailable|down|busy)|"
                                       r"Unable to connect to (?:any )?(?:Steam|CM)|No available (?:CM|server)|"
                                       r"Steam is (?:down|offline)", re.I),
     lambda: _e("SERVERS_UNAVAILABLE", "Steam servers are unavailable",
                "Steam's servers did not accept the connection. This is usually a temporary Steam outage or "
                "maintenance window (Tuesdays are common).",
                "Check steamstat.us, wait a few minutes and retry.")),
    ("NO_CONNECTION", re.compile(r"No Connection|Connection (?:to Steam servers )?(?:lost|timed out|reset)|"
                                 r"Timeout|Timed out|Could not connect|Network is unreachable|"
                                 r"Temporary failure in name resolution|connection (?:was )?(?:closed|interrupted)", re.I),
     lambda: _e("NO_CONNECTION", "Network connection interrupted",
                "The connection to Steam was lost or timed out during the download.",
                "Check your internet connection / VPN / firewall. Partial data is kept, so retrying normally resumes.")),
    ("NOT_FOUND", re.compile(r"File Not Found|Item not found|does not exist", re.I),
     lambda: _e("NOT_FOUND", "Workshop item does not exist",
                "Steam reports that this Workshop item cannot be found. It was probably deleted by its author, or the ID "
                "is wrong / belongs to another game.",
                "Double-check the ID or URL. Remove it from the queue if the mod is gone.", retryable=False)),
    ("NO_SUBSCRIPTION", re.compile(r"No subscription", re.I),
     lambda: _e("NO_SUBSCRIPTION", "Steam requires an account that owns the game",
                "Steam refused the download because this item can't be fetched anonymously "
                "('No subscription' - the account needs access to Project Zomboid).",
                "Switch Settings → Login to 'Steam account', using an account that owns Project Zomboid "
                "(log in once in SteamCMD first so the credentials are cached).", retryable=False)),
    ("ACCESS_DENIED", re.compile(r"Access Denied|not authorized|Not Logged On", re.I),
     lambda: _e("ACCESS_DENIED", "Workshop item is private or inaccessible",
                "Steam denied access. The item is private, friends-only, restricted by its author, or requires a "
                "logged-in account to download.",
                "If it should be public, try account login in Settings. Private content cannot be downloaded without "
                "authorization, and this app will not try to bypass that.", retryable=False)),
    ("LIMIT_EXCEEDED", re.compile(r"Limit Exceeded", re.I),
     lambda: _e("RATE_LIMIT", "Steam request limit exceeded",
                "Steam temporarily refused the request because too many were made recently.",
                "Wait a few minutes, use concurrency 1 and retry.")),
]

_REASON_NOTES = {
    "failure": ("Steam refused the download (generic 'Failure')",
                "SteamCMD reported a plain 'Failure'. With anonymous login this commonly means Steam does not "
                "allow this item to be downloaded anonymously, or the item is unavailable right now.",
                "Retry once. If it keeps failing, switch Settings → Login to a Steam account that owns Project "
                "Zomboid, or confirm the mod still exists on its Workshop page."),
}


def classify(result: RunResult, item_id: str) -> Optional[ErrorInfo]:
    """Return None only if the download really did succeed (success line seen, nothing contradicting it)."""
    text = "\n".join(result.lines)

    if result.cancelled:
        return _e("CANCELLED", "Cancelled", "The download was cancelled.", "Press Retry to start it again.")

    if result.launch_error:
        return _e("STEAMCMD_LAUNCH", "SteamCMD could not be started",
                  f"The SteamCMD program failed to launch: {result.launch_error}",
                  "Check the SteamCMD path in Settings, or use 'Install / Repair SteamCMD'. On Linux make sure the "
                  "32-bit libraries are installed.", retryable=False)

    if result.stalled:
        return _e("STALLED", "Download stopped unexpectedly",
                  "SteamCMD produced no output and no data arrived for too long, so it was stopped.",
                  "Check your connection and retry. You can raise the stall timeout in Settings.")

    # A reported failure for this exact item beats everything.
    reason = (result.failure_reason or "").lower()
    if result.success and not result.failure_reason:
        return None

    for _code, rx, build in _OUTPUT_RULES:
        if rx.search(text):
            return build()

    if reason:
        note = _REASON_NOTES.get(reason)
        if note:
            return _e("DOWNLOAD_UNAVAILABLE", *note)
        return _e("DOWNLOAD_UNAVAILABLE", f"Steam could not download this item ({result.failure_reason})",
                  f"SteamCMD reported: 'ERROR! Download item {item_id} failed ({result.failure_reason})'.",
                  "Retry once; if it persists, check that the item is public and still exists, or try account login.")

    if result.exit_code not in (0, None):
        return _e("STEAMCMD_EXIT", f"SteamCMD exited unexpectedly (code {result.exit_code})",
                  "SteamCMD ended with an error exit code without a recognised message.",
                  "Open the log for this item, then retry. If it repeats, use Settings → 'Install / Repair SteamCMD'.")

    return _e("NO_SUCCESS_REPORTED", "Download stopped unexpectedly",
              "SteamCMD exited but never reported that the item was downloaded, so it is not treated as complete.",
              "Retry the download. If it keeps happening, check the log for this item.")
