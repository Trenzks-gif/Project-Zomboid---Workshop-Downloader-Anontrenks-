import shutil
from pathlib import Path

from pzwd import library, steamcmd, steam_api, updates
from pzwd.installed import Registry
from pzwd.models import Status
from pzwd.steamcmd import RunResult  # noqa: F401  (keeps import style consistent)

from .test_backend import env, wait_idle  # noqa: F401  (fixtures reused)


def make_download(dl: Path, wid: str, mods: dict, timeupdated: int | None = 1000):
    root = steamcmd.content_dir(dl, wid)
    for folder, text in mods.items():
        d = root / "mods" / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "mod.info").write_text(text)
        (d / "a.lua").write_text("x=1")
    if timeupdated is not None:
        p = steamcmd.acf_path(dl)
        p.parent.mkdir(parents=True, exist_ok=True)
        # Same layout SteamCMD writes: one block per installed item. Keep blocks from earlier calls.
        previous = p.read_text().split('"WorkshopItemsInstalled"\n\t{\n')[-1].rsplit('\t}\n}\n', 1)[0] \
            if p.exists() else ""
        block = f'\t\t"{wid}"\n\t\t{{\n\t\t\t"size"\t\t"1"\n\t\t\t"timeupdated"\t\t"{timeupdated}"\n\t\t}}\n'
        p.write_text('"AppWorkshop"\n{\n\t"WorkshopItemsInstalled"\n\t{\n' + previous + block + '\t}\n}\n')


def make_local(zdir: Path, mods: dict):
    for folder, text in mods.items():
        d = zdir / "mods" / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "mod.info").write_text(text)
        (d / "a.lua").write_text("x=1")


# ----------------------------------------------------------------- scanning
def test_scan_zomboid_mods_layouts_and_filters(tmp_path):
    z = tmp_path / "Zomboid"
    make_local(z, {"Plain": "name=Plain\nid=Plain\n"})
    (z / "mods" / "B42Mod" / "42").mkdir(parents=True)
    (z / "mods" / "B42Mod" / "42" / "mod.info").write_text("name=B42 Mod\nid=B42Mod\n")
    (z / "mods" / "NotAMod").mkdir()
    (z / "mods" / "NotAMod" / "readme.txt").write_text("hi")
    (z / "mods" / "default.txt").write_text("a file, not a folder")
    got = {m.folder: m for m in library.scan_zomboid_mods(z)}
    assert set(got) == {"Plain", "B42Mod"} and got["B42Mod"].names == ["B42 Mod"]


def test_scan_reads_workshop_url_from_mod_info(tmp_path):
    z = tmp_path / "Z"
    make_local(z, {"A": "name=A\nid=A\nurl=https://steamcommunity.com/sharedfiles/filedetails/?id=555555\n",
                   "B": "name=B\nid=B\nurl=https://example.com/my-site\n"})
    got = {m.folder: m.url_id for m in library.scan_zomboid_mods(z)}
    assert got == {"A": "555555", "B": ""}


def test_scan_missing_folder(tmp_path):
    assert library.scan_zomboid_mods(tmp_path / "nope") == []


# ----------------------------------------------------------------- the "download deleted" case
def test_mod_stays_listed_and_linked_after_download_is_deleted(tmp_path):
    dl, z = tmp_path / "dl", tmp_path / "Zomboid"
    reg = Registry(tmp_path / "data")
    make_download(dl, "111", {"CoolMod": "name=Cool Mod\nid=CoolMod\n"}, timeupdated=1000)
    library.install_to_zomboid(steamcmd.content_dir(dl, "111"), z)

    first = library.build_library(dl, z, reg)                  # download still exists: registry learns
    assert [(e.item_id, e.in_downloads, e.in_zomboid) for e in first] == [("111", True, True)]
    assert reg.get("111")["folders"] == ["CoolMod"] and reg.get("111")["timeupdated"] == 1000

    shutil.rmtree(steamcmd.content_root(dl))                   # the user deletes the SteamCMD download
    again = library.build_library(dl, z, Registry(tmp_path / "data"))   # fresh Registry = after an app restart
    assert len(again) == 1
    e = again[0]
    assert e.item_id == "111" and not e.in_downloads and e.in_zomboid
    assert e.link_source == "installed" and e.mod_names == ["Cool Mod"] and e.size > 0


def test_unlinked_local_mod_and_manual_link(tmp_path):
    dl, z = tmp_path / "dl", tmp_path / "Zomboid"
    reg = Registry(tmp_path / "data")
    make_local(z, {"Old": "name=Old\nid=Old\n"})
    e = library.build_library(dl, z, reg)[0]
    assert e.item_id == "" and e.key == "local:Old" and e.link_source == ""

    reg.link("999", e.zomboid_folders, "Old (Workshop)")
    e2 = library.build_library(dl, z, Registry(tmp_path / "data"))[0]
    assert e2.item_id == "999" and e2.link_source == "manual" and e2.key == "999"


def test_mod_info_url_links_without_registry(tmp_path):
    z = tmp_path / "Z"
    make_local(z, {"A": "name=A\nid=A\nurl=https://steamcommunity.com/sharedfiles/filedetails/?id=555555\n"})
    e = library.build_library(tmp_path / "dl", z, None)[0]
    assert e.item_id == "555555" and e.link_source == "mod.info"


def test_download_and_install_merge_even_without_registry(tmp_path):
    dl, z = tmp_path / "dl", tmp_path / "Z"
    make_download(dl, "111", {"M1": "name=M1\nid=M1\n", "M2": "name=M2\nid=M2\n"})
    library.install_to_zomboid(steamcmd.content_dir(dl, "111"), z)
    entries = library.build_library(dl, z, None)
    assert len(entries) == 1 and sorted(entries[0].zomboid_folders) == ["M1", "M2"]


# ----------------------------------------------------------------- registry
def test_registry_persists_and_newest_claim_wins(tmp_path):
    r = Registry(tmp_path)
    assert r.learn("1", ["Shared"], 10) is True
    assert r.learn("1", ["Shared"], 10) is False               # no change, no rewrite
    r.learn("2", ["Shared"], 20)
    assert Registry(tmp_path).folder_map()["shared"] == "2"    # later record wins, case-insensitive
    r.link("1", ["Extra"], "N")
    assert Registry(tmp_path).get("1")["source"] == "manual"
    assert sorted(Registry(tmp_path).get("1")["folders"]) == ["Extra", "Shared"]


def test_manual_link_survives_a_later_scan_of_the_download(tmp_path):
    dl, z = tmp_path / "dl", tmp_path / "Z"
    reg = Registry(tmp_path / "data")
    make_download(dl, "111", {"A": "name=A\nid=A\n"})
    make_local(z, {"A": "name=A\nid=A\n", "NewInV2": "name=New\nid=New\n"})
    reg.link("111", ["NewInV2"], "Mod")                         # user links a folder the download doesn't contain
    entries = library.build_library(dl, z, reg)                 # scans the download and calls learn()
    assert len(entries) == 1 and sorted(entries[0].zomboid_folders) == ["A", "NewInV2"]
    assert sorted(reg.get("111")["folders"]) == ["A", "NewInV2"]


def test_verify_local_mods(tmp_path):
    from pzwd import verify
    z = tmp_path / "Z"
    make_local(z, {"Good": "name=Good\nid=Good\n", "NoId": "name=NoId\n"})
    (z / "mods" / "Empty").mkdir()
    (z / "mods" / "NoInfo").mkdir()
    (z / "mods" / "NoInfo" / "a.lua").write_text("x")
    (z / "mods" / "BlankInfo").mkdir()
    (z / "mods" / "BlankInfo" / "mod.info").write_text("")
    P = lambda n: str(z / "mods" / n)
    assert verify.verify_local_mods([P("Good")], "g").level == verify.OK
    assert verify.verify_local_mods([P("NoId")], "n").level == verify.WARN
    for bad in ("Empty", "NoInfo", "BlankInfo", "Missing"):
        assert verify.verify_local_mods([P(bad)], "b").level == verify.FAIL, bad
    assert verify.verify_local_mods([], "x").level == verify.FAIL
    # several folders: one bad folder fails the whole entry, and it is named in the problem list
    multi = verify.verify_local_mods([P("Good"), P("NoInfo")], "m")
    assert multi.level == verify.FAIL and any("NoInfo" in p for p in multi.problems())


def test_combine_labels_each_place(tmp_path):
    from pzwd import verify
    z = tmp_path / "Z"
    make_local(z, {"Good": "name=Good\nid=Good\n"})
    a = verify.verify_local_mods([str(z / "mods" / "Good")], "k")
    b = verify.verify_local_mods([str(z / "mods" / "Missing")], "k")
    out = verify.combine("k", [("Download", a), ("Zomboid", b)])
    assert out.item_id == "k" and out.level == verify.FAIL
    assert any(c.name.startswith("Zomboid:") for c in out.checks) and any(c.name.startswith("Download:") for c in out.checks)


def test_registry_ignores_corrupt_file(tmp_path):
    (tmp_path / "installed.json").write_text("{not json")
    assert Registry(tmp_path).all() == {}


# ----------------------------------------------------------------- updates without the original download
def test_update_check_uses_recorded_version_when_download_is_gone(tmp_path):
    details = {"111": steam_api.ItemInfo("111", "Cool", result=1, time_updated=2000,
                                         availability=steam_api.AVAILABLE)}
    res = updates.check_updates(tmp_path, ["111"], get_details=lambda ids: details, fallback_ts={"111": 1000})
    assert res[0].state == updates.UPDATE
    res = updates.check_updates(tmp_path, ["111"], get_details=lambda ids: details, fallback_ts={"111": 2000})
    assert res[0].state == updates.UP_TO_DATE
    res = updates.check_updates(tmp_path, ["111"], get_details=lambda ids: details)
    assert res[0].state == updates.UNKNOWN


# ----------------------------------------------------------------- queue integration
def test_download_records_registry_and_install_after_copies(env):
    s, mgr, tmp = env
    s.zomboid_user_dir = str(tmp / "Zomboid")
    assert s.auto_install_zomboid is False
    mgr.add("1000001", install_after=True)                     # global option off, per-item flag on
    mgr.start()
    wait_idle(mgr)
    assert mgr.get("1000001").status == Status.COMPLETED
    assert (tmp / "Zomboid" / "mods" / "FakeMod" / "mod.info").exists()
    rec = mgr.store.installed.get("1000001")
    assert rec and rec["folders"] == ["FakeMod"] and rec["timeupdated"] == 1


def test_install_after_off_does_not_copy(env):
    s, mgr, tmp = env
    s.zomboid_user_dir = str(tmp / "Zomboid")
    mgr.add("1000001")
    mgr.start()
    wait_idle(mgr)
    assert not (tmp / "Zomboid").exists()
    assert mgr.store.installed.get("1000001")["folders"] == ["FakeMod"]


def test_redownload_after_download_deleted_forces_validate(env):
    s, mgr, tmp = env
    s.validate = False
    cmd_off = steamcmd.build_command(Path("/x/steamcmd.sh"), s, "123")
    assert "validate" not in cmd_off
    assert "validate" in steamcmd.build_command(Path("/x/steamcmd.sh"), s, "123", validate=True)
    mgr.add("1000001")
    mgr.start()
    wait_idle(mgr)
    shutil.rmtree(steamcmd.content_root(s.download_dir))       # delete the download
    mgr.redownload("1000001", install_after=False)
    wait_idle(mgr)
    assert mgr.get("1000001").status == Status.COMPLETED
    assert steamcmd.content_dir(s.download_dir, "1000001").exists()
