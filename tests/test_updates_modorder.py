from pathlib import Path

import pytest

from pzwd import modorder, steam_api, steamcmd, updates


# ----------------------------------------------------------------- helpers
def write_acf(download_dir: Path, item_id: str, timeupdated: int):
    p = steamcmd.acf_path(download_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('"AppWorkshop"\n{\n\t"appid"\t\t"108600"\n\t"WorkshopItemsInstalled"\n\t{\n'
                 f'\t\t"{item_id}"\n\t\t{{\n\t\t\t"size"\t\t"10"\n\t\t\t"timeupdated"\t\t"{timeupdated}"\n'
                 '\t\t\t"manifest"\t\t"9"\n\t\t}\n\t}\n}\n')


def info(wid, ts, availability=steam_api.AVAILABLE, title="T"):
    return steam_api.ItemInfo(item_id=wid, title=title, result=1, time_updated=ts, availability=availability)


def make_mod(download_dir: Path, item_id: str, folders: dict):
    """folders: {relative path under the item: mod.info text}"""
    root = steamcmd.content_dir(download_dir, item_id)
    for rel, text in folders.items():
        d = root / rel
        d.mkdir(parents=True, exist_ok=True)
        (d / "mod.info").write_text(text)


# ----------------------------------------------------------------- update checker
def test_update_states(tmp_path):
    write_acf(tmp_path, "100", 1000)
    details = {
        "100": info("100", 2000, title="Newer"),
        "200": info("200", 500, title="Same-or-older"),
        "300": info("300", 5000, availability=steam_api.NOT_FOUND),
        "400": info("400", 0),
        "500": info("500", 9000),
    }
    write_acf(tmp_path, "200", 1000)
    # 200 acf entry replaced above; rebuild with both
    p = steamcmd.acf_path(tmp_path)
    p.write_text('"AppWorkshop"\n{\n\t"WorkshopItemsInstalled"\n\t{\n'
                 '\t\t"100"\n\t\t{\n\t\t\t"timeupdated"\t\t"1000"\n\t\t}\n'
                 '\t\t"200"\n\t\t{\n\t\t\t"timeupdated"\t\t"1000"\n\t\t}\n'
                 '\t\t"400"\n\t\t{\n\t\t\t"timeupdated"\t\t"1000"\n\t\t}\n'
                 '\t}\n}\n')
    res = {r.item_id: r for r in updates.check_updates(tmp_path, details, get_details=lambda ids: details)}
    assert res["100"].state == updates.UPDATE and res["100"].name == "Newer"
    assert res["200"].state == updates.UP_TO_DATE
    assert res["300"].state == updates.UNAVAILABLE
    assert res["400"].state == updates.UNKNOWN            # Steam gave no update time
    assert res["500"].state == updates.UNKNOWN            # nothing recorded locally
    assert "Re-download" in res["500"].detail


def test_update_check_propagates_api_error(tmp_path):
    def boom(ids):
        raise steam_api.SteamApiError("network", "offline")
    with pytest.raises(steam_api.SteamApiError):
        updates.check_updates(tmp_path, ["1"], get_details=boom)


def test_update_check_empty(tmp_path):
    assert updates.check_updates(tmp_path, [], get_details=lambda ids: 1 / 0) == []


# ----------------------------------------------------------------- mod order
def test_split_ids():
    assert modorder.split_ids("\\ModA,\\ModB; ModC ") == ["ModA", "ModB", "ModC"]
    assert modorder.split_ids("") == []


def test_collect_prefers_newest_version_folder(tmp_path):
    make_mod(tmp_path, "111", {
        "mods/Alpha": "name=Alpha\nid=Alpha\nrequire=\\OldDep\n",
        "mods/Alpha/42": "name=Alpha B42\nid=Alpha\nrequire=\\Base,\\Beta\n",
        "mods/Alpha/42.13": "name=Alpha B42.13\nid=Alpha\nrequire=\\Beta\n",
    })
    make_mod(tmp_path, "222", {"mods/Beta": "name=Beta\nid=Beta\n"})
    ents = {e.mod_id: e for e in modorder.collect_mods(tmp_path)}
    assert set(ents) == {"Alpha", "Beta"}
    assert ents["Alpha"].requires == ["Beta"] and ents["Alpha"].name == "Alpha B42.13"
    assert ents["Alpha"].workshop_id == "111" and ents["Beta"].workshop_id == "222"


def test_collect_skips_mods_without_id_and_duplicates(tmp_path):
    make_mod(tmp_path, "111", {"mods/NoId": "name=No id here\n"})
    make_mod(tmp_path, "222", {"mods/Dup": "name=First\nid=Dup\n"})
    make_mod(tmp_path, "333", {"mods/Dup": "name=Second\nid=Dup\n"})
    ents = modorder.collect_mods(tmp_path)
    assert [(e.mod_id, e.workshop_id) for e in ents] == [("Dup", "222")]


def E(mid, req=(), inc=(), ws="1"):
    return modorder.ModEntry(mod_id=mid, workshop_id=ws, requires=list(req), incompatible=list(inc))


def test_sort_pulls_requirements_first_and_keeps_preference():
    ents = [E("A", req=["C"]), E("B"), E("C", req=["D"]), E("D")]
    out, notes = modorder.sort_by_dependencies(ents, preferred=["B", "A", "C", "D"])
    ids = [e.mod_id for e in out]
    assert ids == ["B", "D", "C", "A"] and not notes
    assert not [i for i in modorder.check_order(out) if i.level == "warn"]


def test_sort_handles_cycles_and_missing():
    ents = [E("A", req=["B"]), E("B", req=["A"]), E("X", req=["NotDownloaded"])]
    out, notes = modorder.sort_by_dependencies(ents)
    assert sorted(e.mod_id for e in out) == ["A", "B", "X"] and notes
    issues = modorder.check_order(out)
    assert any("NotDownloaded" in i.text and i.level == "info" for i in issues)


def test_check_order_flags_wrong_order_and_incompatible():
    issues = modorder.check_order([E("A", req=["B"]), E("B"), E("C", inc=["B"])])
    texts = " | ".join(i.text for i in issues)
    assert "before its requirement 'B'" in texts and "incompatible with 'B'" in texts


def test_server_lines_dedupe_workshop_ids():
    ws, mods = modorder.server_lines([E("A", ws="10"), E("B", ws="10"), E("C", ws="20")])
    assert ws == "WorkshopItems=10;20" and mods == "Mods=A;B;C"


def test_apply_to_server_ini_keeps_other_lines_and_backs_up(tmp_path):
    ini = tmp_path / "servertest.ini"
    ini.write_text("PVP=true\nMods=old1;old2\nPassword=secret\nWorkshopItems=1;2\nMods=dupe\n", encoding="utf-8")
    backup = modorder.apply_to_server_ini(ini, [E("A", ws="10"), E("B", ws="20")])
    lines = ini.read_text().splitlines()
    assert lines == ["PVP=true", "Mods=A;B", "Password=secret", "WorkshopItems=10;20"]
    assert backup.exists() and "old1" in backup.read_text()


def test_apply_to_new_ini_and_crlf(tmp_path):
    new = tmp_path / "new.ini"
    assert modorder.apply_to_server_ini(new, [E("A", ws="10")]) is None
    assert new.read_text().splitlines() == ["WorkshopItems=10", "Mods=A"]
    crlf = tmp_path / "crlf.ini"
    crlf.write_bytes(b"PVP=true\r\nMods=x\r\n")
    modorder.apply_to_server_ini(crlf, [E("A", ws="10")])
    assert b"\r\n" in crlf.read_bytes() and b"Mods=A" in crlf.read_bytes()


def test_order_persistence(tmp_path):
    from pzwd.storage import Store
    s = Store(tmp_path)
    assert s.load_mod_order() == []
    s.save_mod_order(["B", "A"])
    assert Store(tmp_path).load_mod_order() == ["B", "A"]
