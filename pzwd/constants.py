"""Project-wide constants."""

APP_NAME = "PZ Workshop Downloader"
APP_DIR_NAME = "PZWorkshopDownloader"
APP_VERSION = "1.0.0"

# Project Zomboid's Steam application ID. Workshop items for PZ are published
# under this app, so it is what `workshop_download_item` needs.
PZ_APP_ID = 108600

STEAMCMD_URLS = {
    "win32": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip",
    "linux": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz",
    "darwin": "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_osx.tar.gz",
}

# Valve Web API endpoints. Both are POST and need no API key.
API_COLLECTION_DETAILS = "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/"
API_PUBLISHED_DETAILS = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
WORKSHOP_PAGE = "https://steamcommunity.com/sharedfiles/filedetails/?id={id}"

USER_AGENT = f"{APP_DIR_NAME}/{APP_VERSION}"
