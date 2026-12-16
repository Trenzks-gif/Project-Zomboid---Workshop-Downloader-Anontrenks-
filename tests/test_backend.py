import json
import os
import shutil
import stat
import sys
import threading
import time
import urllib.error
import zipfile
from pathlib import Path

import pytest

from pzwd import errors, steam_api, steamcmd, verify
from pzwd.config import Settings
from pzwd.library import install_to_zomboid, is_downloaded, scan_library
from pzwd.manager import AddResult, DownloadManager
from pzwd.models import Item, Status
from pzwd.parsing import extract_workshop_ids
from pzwd.storage import Store

FAKE = Path(__file__).parent / "fake_steamcmd.py"


@pytest.fixture()
def env(tmp_path):
    """Fake steamcmd dir + settings + manager."""
    sc_dir = tmp_path / "steam cmd"          # space in path on purpose
    sc_dir.mkdir()
    exe = sc_dir / "steamcmd.sh"
    shutil.copy(FAKE, exe)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    s = Settings(steamcmd_path=str(sc_dir), download_dir=str(tmp_path / "my downloads"))
    s.auto_retries = 0
    s.stall_timeout = 3
    store = Store(tmp_path / "data")
    mgr = DownloadManager(lambda: s, store)
    return s, mgr, tmp_path


def wait_idle(mgr, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if not mgr.is_busy() and all(i.status in (Status.COMPLETED, Status.FAILED, Status.CANCELLED,
                                                  Status.VERIFICATION_FAILED, Status.WAITING)
                                     for i in mgr.items()):
            return
        time.sleep(0.1)
    raise AssertionError("manager did not become idle: " + str([(i.item_id, i.status) for i in mgr.items()]))


# ----------------------------------------------------------------- parsing
@pytest.mark.parametrize("text,expected", [
    ("2850042301", ["2850042301"]),
    ("https://steamcommunity.com/sharedfiles/filedetails/?id=2850042301", ["2850042301"]),
    ("https://steamcommunity.com/workshop/filedetails/?id=2850042301&searchtext=foo", ["2850042301"]),
    ("steamcommunity.com/sharedfiles/filedetails/?id=2850042301", ["2850042301"]),
    ("steam://url/CommunityFilePage/2850042301", ["2850042301"]),
    ("2850042301, 2850042302\n2850042301 https://x.com/?id=2850042303", ["2850042301", "2850042302", "2850042303"]),
])
def test_extract_ids(text, expected):
    assert extract_workshop_ids(text)[0] == expected


@pytest.mark.parametrize("url,expected", [
    ("https://steamcommunity.com/sharedfiles/filedetails/?id=2169435993", "2169435993"),
    ("https://steamcommunity.com/workshop/filedetails/?id=2169435993&searchtext=x", "2169435993"),
    ("https://steamcommunity.com/app/108600/workshop/", None),
    ("https://steamcommunity.com/workshop/browse/?appid=108600&id=5", None),
    ("https://example.com/sharedfiles/filedetails/?id=2169435993", None),
])
def test_item_id_from_page_url(url, expected):
    from pzwd.parsing import item_id_from_page_url
    assert item_id_from_page_url(url) == expected


def test_extract_ids_rejects_garbage():
    ids, bad = extract_workshop_ids("hello 12 https://example.com/page")
    assert ids == [] and set(bad) == {"hello", "12", "https://example.com/page"}


# ----------------------------------------------------------------- output parsing / errors
def test_parse_lines():
    assert steamcmd.parse_line('Success. Downloaded item 123456 to "C:\\a b\\c" (4096 bytes)') == {
        "type": "success", "item": "123456", "path": "C:\\a b\\c", "bytes": 4096}
    assert steamcmd.parse_line("ERROR! Download item 123456 failed (Access Denied).")["reason"] == "Access Denied"
    p = steamcmd.parse_line("Update state (0x61) downloading, progress: 45.20 (452 / 1000)")
    assert p["type"] == "progress" and p["pct"] == 45.2 and p["total"] == 1000


@pytest.mark.parametrize("lines,code", [
    (["ERROR! Download item 1 failed (Access Denied)."], "ACCESS_DENIED"),
    (["ERROR! Download item 1 failed (File Not Found)."], "NOT_FOUND"),
    (["ERROR! Download item 1 failed (No Connection)."], "NO_CONNECTION"),
    (["ERROR! Download item 1 failed (Timeout)."], "NO_CONNECTION"),
    (["ERROR! Download item 1 failed (Service Unavailable)."], "SERVERS_UNAVAILABLE"),
    (["ERROR! Download item 1 failed (No subscription)."], "NO_SUBSCRIPTION"),
    (["ERROR! Download item 1 failed (Disk Full)."], "DISK_FULL"),
    (["Login Failure: Rate Limit Exceeded"], "RATE_LIMIT"),
    (["FAILED login with result code Invalid Password"], "LOGIN_FAILED"),
    (["ERROR! Failed to init SDK"], "INIT_FAILED"),
    (["ERROR! Download item 1 failed (Failure)."], "DOWNLOAD_UNAVAILABLE"),
    (["Failed to write to C:\\x: Permission denied"], "PERMISSION"),
])
def test_classify(lines, code):
    from pzwd.steamcmd import RunResult
    reason = steamcmd.parse_line(lines[0]).get("reason")
    r = RunResult(exit_code=1, lines=lines, failure_reason=reason)
    err = errors.classify(r, "1")
    assert err is not None and err.code == code, err


def test_classify_exit_codes_and_success():
    from pzwd.steamcmd import RunResult
    assert errors.classify(RunResult(exit_code=0, lines=['Success. Downloaded item 1 to "x" (1 bytes)'],
                                     success=True), "1") is None
    assert errors.classify(RunResult(exit_code=3, lines=["something odd"]), "1").code == "STEAMCMD_EXIT"
    assert errors.classify(RunResult(exit_code=0, lines=[]), "1").code == "NO_SUCCESS_REPORTED"
    assert errors.classify(RunResult(stalled=True), "1").code == "STALLED"
    assert errors.classify(RunResult(launch_error="x"), "1").code == "STEAMCMD_LAUNCH"


def test_build_command_is_arg_list_and_validates(tmp_path):
    s = Settings(download_dir=str(tmp_path / "a b"))
    cmd = steamcmd.build_command(Path("/x/steamcmd.sh"), s, "123")
    assert cmd[1] == "+force_install_dir" and cmd[2].endswith("a b")
    assert cmd[-5:] == ["+workshop_download_item", "108600", "123", "validate", "+quit"]
    assert "anonymous" in cmd
    with pytest.raises(ValueError):
        steamcmd.build_command(Path("/x"), s, "123; rm -rf /")


# ----------------------------------------------------------------- end-to-end via fake steamcmd
def test_successful_download_verified(env):
    s, mgr, _ = env
    assert mgr.add("1000001") == AddResult.ADDED
    mgr.start()
    wait_idle(mgr)
    it = mgr.get("1000001")
    assert it.status == Status.COMPLETED, (it.status, it.error)
    assert Path(it.dest).is_dir() and "my downloads" in it.dest
    assert it.name == "Fake Mod"                     # name read from mod.info
    assert is_downloaded(s.download_dir, "1000001")
    assert mgr.add("1000001") == AddResult.ALREADY_DOWNLOADED
    lib = scan_library(s.download_dir)
    assert lib[0].item_id == "1000001" and lib[0].mod_names == ["Fake Mod"]


@pytest.mark.parametrize("wid,code,status", [
    ("1000002", "ACCESS_DENIED", Status.FAILED),
    ("1000003", "NOT_FOUND", Status.FAILED),
    ("1000004", "NO_CONNECTION", Status.FAILED),
    ("1000009", "DOWNLOAD_UNAVAILABLE", Status.FAILED),
    ("1000010", "DISK_FULL", Status.FAILED),
    ("1000011", "STEAMCMD_EXIT", Status.FAILED),
    ("1000012", "NO_SUCCESS_REPORTED", Status.FAILED),
    ("1000014", "RATE_LIMIT", Status.FAILED),
    ("1000015", "NO_SUBSCRIPTION", Status.FAILED),
    ("1000005", "VERIFICATION_FAILED", Status.VERIFICATION_FAILED),
    ("1000006", "VERIFICATION_FAILED", Status.VERIFICATION_FAILED),
])
def test_failures_are_specific(env, wid, code, status):
    s, mgr, tmp = env
    mgr.add(wid)
    mgr.start()
    wait_idle(mgr)
    it = mgr.get(wid)
    assert it.status == status and it.error.code == code, (it.status, it.error)
    assert it.error.explanation and it.error.solution
    assert it.output_tail or code == "VERIFICATION_FAILED"
    # failure log preserved + history recorded
    assert list((tmp / "data" / "logs" / "failed").glob(f"{wid}_*.log"))
    hist = mgr.store.load_history()
    assert hist[-1]["item_id"] == wid and hist[-1]["status"] == status.value


def test_auto_retry_then_fail(env):
    s, mgr, _ = env
    s.auto_retries = 1
    seen = []
    mgr.on_item.append(lambda i: seen.append(i.status))
    mgr.add("1000004")
    mgr.start()
    wait_idle(mgr, 60)
    assert Status.RETRYING in seen
    assert mgr.get("1000004").attempts == 2 and mgr.get("1000004").status == Status.FAILED


def test_stall_detected(env):
    s, mgr, _ = env
    mgr.add("1000007")
    mgr.start()
    wait_idle(mgr)
    it = mgr.get("1000007")
    assert it.status == Status.FAILED and it.error.code == "STALLED"


def test_progress_from_steamcmd_output_with_carriage_returns(env):
    s, mgr, _ = env
    progress = []
    mgr.on_item.append(lambda i: progress.append(i.progress) if i.item_id == "1000013" else None)
    mgr.add("1000013")
    mgr.start()
    wait_idle(mgr)
    assert mgr.get("1000013").status == Status.COMPLETED
    vals = [p for p in progress if p is not None]
    assert any(abs(p - 0.555) < 0.01 for p in vals), vals


def test_cancel_and_measured_progress_and_resume_flow(env):
    s, mgr, _ = env
    s.stall_timeout = 30
    mgr.add("1000008", expected_size=3_000_000)
    seen = []
    mgr.on_item.append(lambda i: seen.append((i.progress, i.speed, i.bytes_done)))
    mgr.start()
    t0 = time.time()
    while time.time() - t0 < 15:                 # wait for measured progress to appear
        if any(p is not None and b for p, _, b in seen):
            break
        time.sleep(0.2)
    assert any(p is not None and b for p, _, b in seen), "no measured progress from staging folder"
    mgr.cancel("1000008")
    wait_idle(mgr)
    it = mgr.get("1000008")
    assert it.status == Status.CANCELLED
    assert mgr.retry("1000008") is True           # cancelled items can be retried
    mgr.cancel("1000008")
    wait_idle(mgr)


def test_duplicates_and_removal(env):
    s, mgr, _ = env
    assert mgr.add("1000001") == AddResult.ADDED
    assert mgr.add("1000001") == AddResult.DUPLICATE
    assert mgr.add("abc") == AddResult.INVALID
    mgr.remove("1000001")
    assert mgr.get("1000001") is None


def test_queue_persists_and_interrupted_items_reset(env):
    s, mgr, tmp = env
    mgr.add("1000001")
    mgr.get("1000001").status = Status.DOWNLOADING     # simulate crash mid-download
    mgr._save()
    mgr2 = DownloadManager(lambda: s, Store(tmp / "data"))
    it = mgr2.get("1000001")
    assert it.status == Status.WAITING and any("Interrupted" in w for w in it.warnings)


def test_concurrency_runs_in_parallel(env):
    s, mgr, _ = env
    s.concurrency = 3
    for wid in ("1000101", "1000201", "1000301"):   # all end in "01" -> success scenario
        mgr.add(wid)
    mgr.start()
    wait_idle(mgr)
    assert all(mgr.get(w).status == Status.COMPLETED for w in ("1000101", "1000201", "1000301"))


def test_missing_steamcmd_reported(env, monkeypatch):
    s, mgr, _ = env
    s.steamcmd_path = "/nonexistent"
    monkeypatch.setattr(steamcmd, "find_steamcmd", lambda _s: None)
    mgr.add("1000001")
    mgr.start()
    wait_idle(mgr)
    assert mgr.get("1000001").error.code == "STEAMCMD_MISSING"


# ----------------------------------------------------------------- verification
def test_verify_size_checks_and_manifest(env):
    s, mgr, _ = env
    mgr.add("1000016")
    mgr.get("1000016").bytes_total = 5_000_000       # Steam says 5 MB, fake wrote ~100 B
    mgr.start()
    wait_idle(mgr)
    it = mgr.get("1000016")
    assert it.status == Status.VERIFICATION_FAILED and "incomplete" in it.error.explanation


def test_auto_install_to_zomboid(env):
    s, mgr, tmp = env
    s.auto_install_zomboid = True
    s.zomboid_user_dir = str(tmp / "Zomboid")
    mgr.add("1000001")
    mgr.add("1000002")                      # fails download -> must not be installed
    mgr.start()
    wait_idle(mgr)
    assert mgr.get("1000001").status == Status.COMPLETED
    assert (tmp / "Zomboid" / "mods" / "FakeMod" / "mod.info").exists()
    assert not mgr.get("1000001").warnings


def test_auto_install_failure_keeps_download(env):
    s, mgr, tmp = env
    s.auto_install_zomboid = True
    blocker = tmp / "blocked"
    blocker.write_text("a file, not a folder")
    s.zomboid_user_dir = str(blocker)       # cannot create <file>/mods
    mgr.add("1000001")
    mgr.start()
    wait_idle(mgr)
    it = mgr.get("1000001")
    assert it.status == Status.COMPLETED and any("Zomboid folder" in w for w in it.warnings)


def test_auto_install_off_by_default(env):
    s, mgr, tmp = env
    s.zomboid_user_dir = str(tmp / "Zomboid")
    mgr.add("1000001")
    mgr.start()
    wait_idle(mgr)
    assert not (tmp / "Zomboid").exists()


def test_small_mod_is_not_assumed_broken(env):
    s, mgr, _ = env
    mgr.add("1000001")                    # tiny mod, no expected size known
    mgr.start()
    wait_idle(mgr)
    assert mgr.get("1000001").status == Status.COMPLETED


def test_verify_detects_empty_and_leftover_partial(tmp_path):
    root = steamcmd.content_dir(tmp_path, "555555")
    root.mkdir(parents=True)
    assert verify.verify_item(tmp_path, "555555").level == verify.FAIL
    mod = root / "mods" / "X"
    mod.mkdir(parents=True)
    (mod / "mod.info").write_text("name=X\nid=X\n")
    (mod / "a.txt").write_text("hi")
    stage = steamcmd.staging_root(tmp_path) / "555555"
    stage.mkdir(parents=True)
    (stage / "part").write_bytes(b"1" * 10)
    r = verify.verify_item(tmp_path, "555555")
    assert r.level == verify.WARN and any("partial" in p.lower() for p in r.problems())


def test_verify_build42_layout(tmp_path):
    root = steamcmd.content_dir(tmp_path, "777777")
    (root / "mods" / "Y" / "42").mkdir(parents=True)
    (root / "mods" / "Y" / "42" / "mod.info").write_text("name=Y B42\nid=Y\n")
    (root / "mods" / "Y" / "common").mkdir()
    (root / "mods" / "Y" / "common" / "f.lua").write_text("x=1")
    r = verify.verify_item(tmp_path, "777777")
    assert r.ok and r.mod_names == ["Y B42"]


def test_install_to_zomboid_leaves_original(tmp_path):
    root = steamcmd.content_dir(tmp_path / "dl", "888888")
    (root / "mods" / "Z").mkdir(parents=True)
    (root / "mods" / "Z" / "mod.info").write_text("name=Z\n")
    copied = install_to_zomboid(root, tmp_path / "Zomboid")
    assert copied == ["Z"] and (tmp_path / "Zomboid" / "mods" / "Z" / "mod.info").exists()
    assert (root / "mods" / "Z" / "mod.info").exists()
    with pytest.raises(FileNotFoundError):
        install_to_zomboid(tmp_path, tmp_path / "Zomboid")


# ----------------------------------------------------------------- steam api (mocked transport)
def _fake_post(responses):
    def fake(url, data, timeout=20.0, retries=2):
        key = "coll" if "GetCollectionDetails" in url else "details"
        r = responses[key]
        return r(data) if callable(r) else r
    return fake


def _details_for(ids_info):
    def make(data):
        n = int(data["itemcount"])
        out = []
        for k in range(n):
            wid = data[f"publishedfileids[{k}]"]
            if wid in ids_info:
                out.append(dict(ids_info[wid], publishedfileid=wid))
        return {"response": {"publishedfiledetails": out}}
    return make


def test_collection_resolution_with_unavailable_items(monkeypatch):
    info = {
        "100001": {"result": 1, "title": "Good Mod", "file_size": "1234", "consumer_app_id": 108600, "visibility": 0},
        "100002": {"result": 1, "title": "Hidden", "visibility": 2, "consumer_app_id": 108600},
        "100003": {"result": 1, "title": "Other game", "visibility": 0, "consumer_app_id": 440},
        "100004": {"result": 1, "title": "Banned", "banned": 1, "consumer_app_id": 108600},
        "100000": {"result": 1, "title": "My Collection", "file_type": 2, "consumer_app_id": 108600},
        # 100005 absent -> deleted
    }
    coll = {"response": {"collectiondetails": [{"result": 1, "children": [
        {"publishedfileid": "100001", "filetype": 0}, {"publishedfileid": "100002", "filetype": 0},
        {"publishedfileid": "100003", "filetype": 0}, {"publishedfileid": "100004", "filetype": 0},
        {"publishedfileid": "100005", "filetype": 0}, {"publishedfileid": "100001", "filetype": 0}]}]}}
    monkeypatch.setattr(steam_api, "_post", _fake_post({"coll": coll, "details": _details_for(info)}))
    res = steam_api.resolve_collection("100000")
    assert res.title == "My Collection" and res.method == "api"
    got = {e.item_id: e.availability for e in res.entries}
    assert got == {"100001": "available", "100002": "private", "100003": "wrong_app",
                   "100004": "banned", "100005": "not_found"}      # duplicate id collapsed
    assert [e.name for e in res.entries][0] == "Good Mod"


def test_nested_collections_and_cycles(monkeypatch):
    trees = {"1": [("10", 0), ("2", 2)], "2": [("11", 0), ("1", 2)]}

    def coll(data):
        cid = data["publishedfileids[0]"]
        return {"response": {"collectiondetails": [{"result": 1, "children": [
            {"publishedfileid": c, "filetype": t} for c, t in trees[cid]]}]}}
    info = {k: {"result": 1, "title": k, "consumer_app_id": 108600} for k in ("10", "11")}
    monkeypatch.setattr(steam_api, "_post", _fake_post({"coll": coll, "details": _details_for(info)}))
    res = steam_api.resolve_collection("1")
    assert [e.item_id for e in res.entries] == ["10", "11"]


def test_single_item_given_as_collection(monkeypatch):
    info = {"100": {"result": 1, "title": "A mod", "file_type": 0, "consumer_app_id": 108600}}
    coll = {"response": {"collectiondetails": [{"result": 9}]}}
    monkeypatch.setattr(steam_api, "_post", _fake_post({"coll": coll, "details": _details_for(info)}))
    with pytest.raises(steam_api.SteamApiError) as ei:
        steam_api.resolve_collection("100")
    assert ei.value.kind == "not_collection"


def test_private_collection_message(monkeypatch):
    coll = {"response": {"collectiondetails": [{"result": 15}]}}
    monkeypatch.setattr(steam_api, "_post", _fake_post({"coll": coll, "details": _details_for({})}))
    with pytest.raises(steam_api.SteamApiError) as ei:
        steam_api.resolve_collection("100")
    assert ei.value.kind == "collection_unavailable"


def test_api_down_falls_back_to_web_page(monkeypatch):
    def boom(url, data, timeout=20.0, retries=2):
        raise steam_api.SteamApiError("network", "offline")
    monkeypatch.setattr(steam_api, "_post", boom)
    monkeypatch.setattr(steam_api, "_scrape_collection", lambda cid, t: ("Scraped", ["501", "502"]))
    res = steam_api.resolve_collection("500")
    assert res.method.startswith("web page") and [e.item_id for e in res.entries] == ["501", "502"]
    assert any("Could not" in w or "fallback" in w for w in res.warnings)


def test_api_down_and_scrape_down_raises(monkeypatch):
    def boom(url, data, timeout=20.0, retries=2):
        raise steam_api.SteamApiError("network", "offline")
    monkeypatch.setattr(steam_api, "_post", boom)
    monkeypatch.setattr(steam_api, "_scrape_collection", lambda cid, t: ("", []))
    with pytest.raises(steam_api.SteamApiError):
        steam_api.resolve_collection("500")


# ----------------------------------------------------------------- installer safety
def test_zip_extraction_blocks_path_traversal(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "x")
    with zipfile.ZipFile(bad) as z, pytest.raises(RuntimeError):
        steamcmd._safe_extract_zip(z, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_install_from_local_archive(tmp_path, monkeypatch):
    """install_steamcmd end to end, using a file:// URL for a zip/tar that contains a steamcmd launcher."""
    import tarfile
    src = tmp_path / "src"
    src.mkdir()
    (src / "steamcmd.sh").write_text("#!/bin/sh\necho ok\n")
    tgz = tmp_path / "steamcmd_linux.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(src / "steamcmd.sh", arcname="steamcmd.sh")
    exe = steamcmd.install_steamcmd(tmp_path / "inst", url=tgz.as_uri(), initialize=True)
    assert exe.name == "steamcmd.sh" and os.access(exe, os.X_OK)
