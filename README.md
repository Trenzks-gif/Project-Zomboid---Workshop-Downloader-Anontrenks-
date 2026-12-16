# Project-Zomboid | Workshop-Downloader | Anontrenks

---

## USE IT AT YOUR OWN RISK

Want Project Zomboid Workshop mods without launching Steam or even owning the game on that storefront and you only have the gog version? This is a small desktop app that does the boring part for you. Paste a mod link (or a whole collection), press a button, and it downloads the mods with SteamCMD. No command line needed.

I built it because downloading Workshop mods by hand through SteamCMD is a pain, especially for collections. It's an early version, so if something breaks, please open an issue and tell me what happened.

> **Unofficial.** This project isn't affiliated with or endorsed by Valve or The Indie Stone. Only download content you're allowed to use, and please respect the mod authors.

---

## What it does

- **Download single mods.** Paste one or more Workshop links or IDs and queue them up.
- **Download whole collections.** SteamCMD can't take a collection link, so the app reads the collection from Steam first, then downloads each mod. You can pick the ones you want, and private or deleted mods are marked instead of silently failing.
- **Browse the Workshop inside the app.** There's a Steam Workshop page. Open a mod and hit *Download this*.
- **Shows what's really happening.** Status, progress, size, speed and where each mod is saved.
- **Tells you why something failed.** You get a plain explanation and a suggested fix, such as "access denied", "item deleted", "network dropped" or "disk full", not just "error".
- **Doesn't trust "finished" blindly.** After each download it checks that the files really are there, including the mod's `mod.info`, before marking it complete.
- **Copies mods into your Zomboid folder.** Use the *Install to Zomboid* button, or switch on the option in Settings to do it automatically after every download.
- **Remembers your queue** if you close the app halfway through.

## Just want to use it? (Windows)

1. Go to the [Releases page](https://github.com/Trenzks-gif/Project-Zomboid---Workshop-Downloader-Anontrenks-/releases) and download the latest zip.
2. Extract the whole zip somewhere, for example your Desktop. Don't run it from inside the zip.
3. Open the extracted folder and run `PZWorkshopDownloader.exe`.

**Windows may warn you.** Because the app isn't code-signed, you might see "Windows protected your PC". Click *More info*, then *Run anyway*. Some antivirus programs also flag apps built this way by mistake. The full source code is in this repository if you'd like to check it.

On first use the app will offer to install SteamCMD for you (it downloads it from Valve). Say yes.

## How to use it

**One or more mods**
1. Open the **Downloader** page.
2. Paste Workshop links or IDs, one per line. For example `https://steamcommunity.com/sharedfiles/filedetails/?id=2169435993`.
3. Press **Download**, or **Add to queue** if you want to start later.

**A collection**
1. Paste the collection link into the collection box and press **Load collection**.
2. Look through the list. Unavailable mods are greyed out.
3. Press **Download entire collection**, or tick some mods and press **Download selected**.

**Using the mods in the game**
Go to **Downloaded Mods** and press **Install to Zomboid**. It copies the mod into your `Zomboid/mods` folder and leaves the original download alone. Then switch the mod on in the game's Mods menu. For a dedicated server, add the mod's ID to your server's `Mods=` line and its Workshop ID to `WorkshopItems=`.

If you'd rather not click each time, go to **Settings → Folders** and tick the option to copy finished mods automatically. Check that the *Zomboid user folder* path is right first.

## Where things are saved

| What | Where |
|---|---|
| Downloaded mods | `<download folder>/steamapps/workshop/content/108600/<mod id>/` (default download folder: `PZWorkshopMods` in your user folder) |
| Settings, queue, history, logs | Windows: `%APPDATA%\PZWorkshopDownloader` |

108600 is Project Zomboid's Steam app ID. The mod folders are kept exactly as Steam delivers them.

## Good to know

- **Anonymous login doesn't work for every mod.** That's Steam's rule, not a bug. If a mod fails with "Access Denied" or "No subscription", go to **Settings → Steam login** and use an account that owns Project Zomboid. The app never asks for your password. You sign in once in SteamCMD itself, which remembers the login.
- **Keep simultaneous downloads at 1** unless you have a reason to change it. More than one at a time is best-effort, because SteamCMD isn't designed for it.
- **Private mods can't be downloaded.** The app won't try to get around that.

## Something went wrong?

Open the **Download Queue**, double-click the mod, and read the explanation. It usually tells you what to try. The most common ones:

| Message | What to try |
|---|---|
| SteamCMD failed to start | Settings → Install / Repair SteamCMD. On Linux, install the 32-bit libraries (`lib32gcc-s1`, `lib32stdc++6`) first. |
| Access denied / no subscription | Try account login in Settings. |
| Item does not exist | Check the link. The mod may have been deleted. |
| Network connection interrupted | Check your connection or VPN, then press Retry. It resumes where it left off. |
| Disk full / permission denied | Free some space, or pick a different download folder (avoid Program Files). |
| Verification failed | Press Retry or Re-download. If it keeps happening, the mod itself may be broken. |

Still stuck? Open an issue and paste the text from the mod's **Details** window. Please don't include anything private.

## Run it from source

You need Python 3.10 or newer.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

On Linux or macOS, use `source .venv/bin/activate` instead of the second line.

## Build the exe yourself

```
packaging\build.bat
```

The result is in `dist\PZWorkshopDownloader`. Zip that whole folder to share it. (On Linux/macOS use `bash packaging/build.sh`.) The embedded browser makes the folder a few hundred MB.

## Tests

```
pip install -r requirements-dev.txt
pytest
```

The tests cover the download engine, error detection, verification, collections and the Steam API handling, using a fake SteamCMD and mocked Steam responses. They don't cover the window itself, so the interface has had less testing than the engine. Bug reports are very welcome.

## Project layout

```
pzwd/           the app (engine, Steam API, SteamCMD handling, UI)
  ui/           the windows and pages
tests/          automated tests and a fake SteamCMD
packaging/      build scripts for the exe
```
## License

Released under the MIT License. The app downloads SteamCMD from Valve at runtime and does not include it. PySide6 (Qt for Python) is used under the LGPL.

## Credits

Built on top of [SteamCMD](https://developer.valvesoftware.com/wiki/SteamCMD) by Valve and [PySide6](https://doc.qt.io/qtforpython/) (Qt for Python) and written with the help of Claude (Anthropic) as an AI coding assistant. I tested and published it, and I'm responsible for the project.. Thanks to the Project Zomboid modding community for making the mods this app is for.
