#!/usr/bin/env python3
"""A stand-in for steamcmd used by the tests. Behaviour is chosen by the item id.

It imitates SteamCMD's real output lines and on-disk layout:
  <force_install_dir>/steamapps/workshop/content/108600/<id>/...
  <force_install_dir>/steamapps/workshop/downloads/108600/<id>/...   (staging)
"""
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if args == ["+quit"]:
    print("Steam>Updating Steam... (fake)")
    sys.exit(0)

install = Path(args[args.index("+force_install_dir") + 1])
i = args.index("+workshop_download_item")
app, wid = args[i + 1], args[i + 2]
content = install / "steamapps" / "workshop" / "content" / app / wid
staging = install / "steamapps" / "workshop" / "downloads" / app / wid

print("Redirecting stderr to fake/logs/stderr.txt")
print("Steam Console Client (c) Valve Corporation - version 0")
print("-- type 'quit' to exit --")
print('Logging in user \'anonymous\' to Steam Public...OK')
sys.stdout.flush()


def make_mod(with_info=True, empty_info=False, nbytes=2048):
    mod = content / "mods" / "FakeMod"
    mod.mkdir(parents=True, exist_ok=True)
    if with_info:
        (mod / "mod.info").write_text("" if empty_info else "name=Fake Mod\nid=FakeMod\ndescription=test\n")
    (mod / "media.bin").write_bytes(b"x" * nbytes)
    (install / "steamapps" / "workshop").mkdir(parents=True, exist_ok=True)
    size = sum(p.stat().st_size for p in content.rglob("*") if p.is_file())
    (install / "steamapps" / "workshop" / f"appworkshop_{app}.acf").write_text(
        '"AppWorkshop"\n{\n\t"appid"\t\t"%s"\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"%s"\n\t\t{\n'
        '\t\t\t"size"\t\t"%d"\n\t\t\t"timeupdated"\t\t"1"\n\t\t\t"manifest"\t\t"9"\n\t\t}\n\t}\n}\n' % (app, wid, size))
    return size


def success(size):
    print('Success. Downloaded item %s to "%s" (%d bytes)' % (wid, content, size))


def fail(reason):
    print("ERROR! Download item %s failed (%s)." % (wid, reason))


n = wid[-2:]
if n == "01":
    print("Downloading item %s ..." % wid)
    success(make_mod())
elif n == "02":
    fail("Access Denied")
elif n == "03":
    fail("File Not Found")
elif n == "04":
    fail("No Connection")
elif n == "05":
    success(make_mod(with_info=False))
elif n == "06":
    content.mkdir(parents=True, exist_ok=True)
    success(0)
elif n == "07":          # hang: no output, no disk growth
    time.sleep(60)
elif n == "08":          # slow download with staging growth, for cancel + progress tests
    staging.mkdir(parents=True, exist_ok=True)
    for k in range(60):
        (staging / f"chunk{k}.bin").write_bytes(b"y" * 50000)
        time.sleep(0.5)
    success(make_mod())
elif n == "09":
    fail("Failure")
elif n == "10":
    print("Error! App '108600' state is 0x202 after update job. Disk full")
    fail("Disk Full")
elif n == "11":
    sys.exit(1)
elif n == "12":
    sys.exit(0)
elif n == "13":          # \r progress lines like real SteamCMD
    staging.mkdir(parents=True, exist_ok=True)
    for pct in (10.0, 55.5, 100.0):
        sys.stdout.write("Update state (0x61) downloading, progress: %.2f (%d / 1000)\r" % (pct, int(pct * 10)))
        sys.stdout.flush()
        time.sleep(0.7)
    sys.stdout.write("\n")
    success(make_mod())
elif n == "14":
    print("Login Failure: Rate Limit Exceeded")
    sys.exit(5)
elif n == "15":
    fail("No subscription")
elif n == "16":          # undersized relative to what the API said (size check)
    success(make_mod(nbytes=100))
else:
    fail("Failure")
