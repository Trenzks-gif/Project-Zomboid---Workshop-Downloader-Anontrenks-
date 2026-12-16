"""Steam Workshop page: the real Project Zomboid Workshop inside the app, with one-click queueing."""
from __future__ import annotations

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .. import steam_api
from ..config import app_data_dir
from ..constants import PZ_APP_ID
from ..parsing import item_id_from_page_url

HOME = f"https://steamcommunity.com/app/{PZ_APP_ID}/workshop/"

try:  # QtWebEngine ships with the normal `pip install PySide6`, but fail gracefully if it is missing
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEB = True
except ImportError:  # pragma: no cover
    HAVE_WEB = False


class WorkshopPage(QWidget):
    def __init__(self, ctx, downloader_page, goto_downloader):
        super().__init__()
        self.ctx = ctx
        self.downloader = downloader_page
        self.goto_downloader = goto_downloader
        self.view = None
        self.current_id: str | None = None
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.back = QPushButton("◀")
        self.fwd = QPushButton("▶")
        self.reload_btn = QPushButton("⟳")
        self.home = QPushButton("Workshop home")
        for b in (self.back, self.fwd, self.reload_btn):
            b.setFixedWidth(38)
        self.url = QLineEdit()
        self.url.setPlaceholderText("Steam Workshop address")
        self.url.returnPressed.connect(self._go)
        self.ext = QPushButton("Open in my browser")
        for w in (self.back, self.fwd, self.reload_btn, self.home):
            bar.addWidget(w)
        bar.addWidget(self.url, 1)
        bar.addWidget(self.ext)
        root.addLayout(bar)

        act = QHBoxLayout()
        self.page_label = QLabel("Browse the Workshop and open a mod or collection page.")
        self.page_label.setObjectName("muted")
        self.add_btn = QPushButton("Add this to queue")
        self.dl_btn = QPushButton("Download this")
        self.dl_btn.setObjectName("primary")
        self.add_btn.setEnabled(False)
        self.dl_btn.setEnabled(False)
        self.add_btn.clicked.connect(lambda: self._queue_current(start=False))
        self.dl_btn.clicked.connect(lambda: self._queue_current(start=True))
        act.addWidget(self.page_label, 1)
        act.addWidget(self.add_btn)
        act.addWidget(self.dl_btn)
        root.addLayout(act)

        self.holder = QVBoxLayout()
        root.addLayout(self.holder, 1)
        self.home.clicked.connect(lambda: self._load(HOME))
        self.ext.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.url.text() or HOME)))
        if not HAVE_WEB:
            self.back.setEnabled(False)
            self.fwd.setEnabled(False)
            self.reload_btn.setEnabled(False)
            self.home.setEnabled(False)
            msg = QLabel("The embedded browser (QtWebEngine) isn't available in this install.\n"
                         "Reinstall with:  pip install --force-reinstall PySide6\n"
                         "Meanwhile, use 'Open in my browser' and paste the mod or collection link on the Downloader page.")
            msg.setWordWrap(True)
            self.holder.addWidget(msg)

    # The web view is created on first show so app start-up stays fast.
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if HAVE_WEB and self.view is None:
            self._create_view()

    def _create_view(self) -> None:
        # Persistent profile: Steam cookies (age check, optional sign-in) survive restarts.
        # The profile must be destroyed AFTER the page that uses it. Qt deletes a parent's children after the
        # parent itself has finished destructing, so the profile is made a child of the page (not of this widget).
        profile = QWebEngineProfile("PZWorkshop")
        storage = app_data_dir() / "webprofile"
        storage.mkdir(parents=True, exist_ok=True)
        profile.setPersistentStoragePath(str(storage))
        profile.setCachePath(str(storage / "cache"))
        page = QWebEnginePage(profile, self)
        profile.setParent(page)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        self.holder.addWidget(self.view, 1)
        self.view.urlChanged.connect(self._url_changed)
        self.back.clicked.connect(self.view.back)
        self.fwd.clicked.connect(self.view.forward)
        self.reload_btn.clicked.connect(self.view.reload)
        self._load(HOME)

    def _load(self, url: str) -> None:
        if self.view is not None:
            self.view.setUrl(QUrl(url))

    def _go(self) -> None:
        text = self.url.text().strip()
        if not text:
            return
        if "://" not in text:
            text = "https://" + text
        self._load(text)

    def _url_changed(self, qurl: QUrl) -> None:
        url = qurl.toString()
        self.url.setText(url)
        self.current_id = item_id_from_page_url(url)
        on = self.current_id is not None
        self.add_btn.setEnabled(on)
        self.dl_btn.setEnabled(on)
        self.page_label.setText(f"Mod or collection page detected (ID {self.current_id}) - ready to queue."
                                if on else "Browse the Workshop and open a mod or collection page.")

    # ---- queue what is on screen
    def _queue_current(self, start: bool) -> None:
        wid = self.current_id
        if not wid:
            return
        self.page_label.setText(f"Checking {wid} on Steam…")
        self.add_btn.setEnabled(False)
        self.dl_btn.setEnabled(False)

        def lookup(_p):
            try:
                return steam_api.get_details([wid]).get(wid)
            except steam_api.SteamApiError as e:
                return e

        def done(info):
            self.add_btn.setEnabled(True)
            self.dl_btn.setEnabled(True)
            if info is not None and not isinstance(info, Exception) and info.file_type == steam_api.FILETYPE_COLLECTION:
                # Collections are resolved on the Downloader page, where you can pick individual mods.
                self.downloader.coll_input.setText(wid)
                self.goto_downloader()
                self.downloader.load_collection()
                self.page_label.setText("Collection detected - opened on the Downloader page so you can choose mods.")
                return
            self.downloader.input.setPlainText(wid)
            self.downloader.queue_text(start=start)
            self.page_label.setText(f"Sent {wid} to the queue - see the Downloader / Download Queue pages for the result.")

        self.ctx.run_async(lookup, done, lambda e: self.page_label.setText(f"Lookup failed: {e}"))
