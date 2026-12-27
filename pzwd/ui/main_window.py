"""Main window: navigation, dashboard strip, status bar."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QHBoxLayout, QListWidget, QMainWindow, QMessageBox, QProgressBar, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..constants import APP_NAME
from .common import AppContext, StatCard
from .downloader_page import DownloaderPage
from .library_page import LibraryPage
from .logs_page import LogsPage
from .mod_order_page import ModOrderPage
from .queue_page import QueuePage
from .settings_page import SettingsPage
from .workshop_page import WorkshopPage


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_NAME)
        self.resize(1200, 780)
        ctx.status_message = lambda m: self.statusBar().showMessage(m, 8000)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        downloader = DownloaderPage(ctx)
        workshop = WorkshopPage(ctx, downloader, lambda: self.nav.setCurrentRow(0))
        pages = [("Downloader", downloader), ("Steam Workshop", workshop), ("Download Queue", QueuePage(ctx)),
                 ("Downloaded Mods", LibraryPage(ctx)), ("Mod Order", ModOrderPage(ctx)),
                 ("Logs & Errors", LogsPage(ctx)),
                 ("Settings", SettingsPage(ctx))]
        self.stack = QStackedWidget()
        for name, page in pages:
            self.nav.addItem(name)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        outer.addWidget(self.nav)

        right = QVBoxLayout()
        right.setContentsMargins(16, 14, 16, 8)
        right.setSpacing(12)
        strip = QHBoxLayout()
        self.c_down = StatCard("Mods downloaded")
        self.c_active = StatCard("Active")
        self.c_queued = StatCard("Queued")
        self.c_failed = StatCard("Failed")
        for c in (self.c_down, self.c_active, self.c_queued, self.c_failed):
            strip.addWidget(c)
        self.overall = QProgressBar()
        self.overall.setRange(0, 1000)
        self.overall.setFormat("Overall %p%")
        self.overall.setFixedWidth(260)
        strip.addWidget(self.overall, 0, Qt.AlignmentFlag.AlignVCenter)
        right.addLayout(strip)
        right.addWidget(self.stack, 1)
        outer.addLayout(right, 1)

        self.statusBar().showMessage("Ready")
        ctx.bridge.stats_changed.connect(self.on_stats, Qt.ConnectionType.QueuedConnection)
        self.on_stats(ctx.manager.stats())
        QTimer.singleShot(400, self._first_run_check)

    def on_stats(self, st: dict) -> None:
        self.c_down.set_value(str(st["downloaded"]))
        self.c_active.set_value(str(st["active"]))
        self.c_queued.set_value(str(st["queued"]))
        self.c_failed.set_value(str(st["failed"]))
        self.overall.setValue(int(st["overall"] * 1000))

    def _first_run_check(self) -> None:
        if not self.ctx.steamcmd_path():
            self.statusBar().showMessage("SteamCMD was not found - it will be offered for install when you start a download.")
        waiting = sum(1 for i in self.ctx.manager.items() if i.status.value == "Waiting")
        if waiting:
            self.statusBar().showMessage(f"{waiting} item(s) restored from your last session - press 'Start queue' to resume.")

    def closeEvent(self, event) -> None:
        if self.ctx.manager.is_busy():
            reply = QMessageBox.question(
                self, "Downloads in progress",
                "Downloads are still running. Quit and stop them? Partial data is kept, and you can Retry them next time.")
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.ctx.manager.pause()
            self.ctx.manager.cancel_all()
            deadline = time.time() + 12
            while self.ctx.manager.is_busy() and time.time() < deadline:
                time.sleep(0.1)
        event.accept()
