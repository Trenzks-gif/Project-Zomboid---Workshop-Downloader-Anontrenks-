"""Shared UI helpers: formatting, theme, thread bridge, async tasks, app context."""
from __future__ import annotations

import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QMessageBox, QVBoxLayout

from ..config import Settings
from ..manager import DownloadManager
from ..models import Status

STATUS_COLORS = {
    Status.WAITING: "#8b93a7",
    Status.DOWNLOADING: "#4c9aff",
    Status.VERIFYING: "#a78bfa",
    Status.COMPLETED: "#3ecf8e",
    Status.FAILED: "#ff5c6c",
    Status.RETRYING: "#f5a524",
    Status.CANCELLED: "#8b93a7",
    Status.VERIFICATION_FAILED: "#ff8a4c",
}

QSS = """
* { font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif; font-size: 13px; }
QMainWindow, QWidget#root { background: #14171f; }
QWidget { color: #e6e9f0; }
QDialog, QMessageBox { background: #14171f; }
QListWidget, QListView { background: #171b27; color: #e6e9f0; border: 1px solid #262d42; border-radius: 8px; outline: 0; }
QListWidget::item { padding: 8px 10px; border-radius: 6px; }
QListWidget::item:selected { background: #263556; color: #ffffff; }
QListWidget::item:hover:!selected { background: #1f2638; }
QTableCornerButton::section { background: #1b2030; border: none; }
QMessageBox QLabel, QDialog QLabel { color: #e6e9f0; background: transparent; }
QComboBox QAbstractItemView { background: #0f1218; color: #e6e9f0; border: 1px solid #2a3248; selection-background-color: #263556; selection-color: #ffffff; outline: 0; }
QMenu { background: #1b2030; color: #e6e9f0; border: 1px solid #2a3248; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 4px; }
QMenu::item:selected { background: #263556; }
QCheckBox { background: transparent; }
QScrollBar:vertical { background: #14171f; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #34405f; border-radius: 5px; min-height: 24px; }
QScrollBar:horizontal { background: #14171f; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: #34405f; border-radius: 5px; min-width: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QListWidget#nav { background: #0f1218; border: none; padding: 8px; min-width: 170px; max-width: 170px; outline: 0; }
QListWidget#nav::item { padding: 11px 12px; border-radius: 8px; margin: 2px 0; }
QListWidget#nav::item:selected { background: #243049; color: #ffffff; }
QListWidget#nav::item:hover:!selected { background: #1a2030; }
QFrame#card { background: #1b2030; border: 1px solid #262d42; border-radius: 10px; }
QLabel#cardValue { font-size: 22px; font-weight: 600; }
QLabel#cardTitle { color: #8b93a7; font-size: 11px; }
QLabel#h1 { font-size: 18px; font-weight: 600; }
QLabel#muted { color: #8b93a7; }
QGroupBox { border: 1px solid #262d42; border-radius: 10px; margin-top: 14px; padding: 14px 12px 12px 12px; background: #171b27; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #aab3c8; font-weight: 600; }
QPushButton { background: #263049; border: 1px solid #34405f; border-radius: 7px; padding: 7px 14px; }
QPushButton:hover { background: #2f3b5a; }
QPushButton:disabled { color: #626b80; background: #1c2233; border-color: #262d42; }
QPushButton#primary { background: #3d7eff; border-color: #3d7eff; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #5a91ff; }
QPushButton#primary:disabled { background: #2a3a63; border-color: #2a3a63; color: #8190b5; }
QPushButton#small { padding: 3px 9px; border-radius: 6px; }
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox, QTextEdit { background: #0f1218; border: 1px solid #2a3248; border-radius: 7px; padding: 6px; selection-background-color: #3d7eff; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color: #626b80; }
QPlainTextEdit#log, QTextEdit#log { font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px; }
QTableWidget { background: #171b27; alternate-background-color: #1a1f2d; border: 1px solid #262d42; border-radius: 8px; gridline-color: #232a3d; selection-background-color: #263556; }
QHeaderView::section { background: #1b2030; color: #aab3c8; padding: 6px; border: none; border-bottom: 1px solid #262d42; font-weight: 600; }
QProgressBar { background: #0f1218; border: 1px solid #2a3248; border-radius: 6px; text-align: center; height: 16px; }
QProgressBar::chunk { background: #3d7eff; border-radius: 5px; }
QTabWidget::pane { border: 1px solid #262d42; border-radius: 8px; }
QTabBar::tab { background: #171b27; padding: 8px 16px; border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 2px; }
QTabBar::tab:selected { background: #243049; }
QStatusBar { background: #0f1218; color: #8b93a7; }
QToolTip { background: #0f1218; color: #e6e9f0; border: 1px solid #34405f; }
"""


def fmt_bytes(n: Optional[float]) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "—"


def fmt_speed(s: Optional[float]) -> str:
    return "—" if s is None else fmt_bytes(s) + "/s"


def fmt_time(ts: Optional[float]) -> str:
    if not ts:
        return "—"
    t = time.localtime(ts)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M:%S", t)
    return time.strftime("%Y-%m-%d %H:%M", t)


class StatCard(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.t = QLabel(title.upper())
        self.t.setObjectName("cardTitle")
        self.v = QLabel("0")
        self.v.setObjectName("cardValue")
        lay.addWidget(self.t)
        lay.addWidget(self.v)

    def set_value(self, text: str) -> None:
        self.v.setText(text)


class Bridge(QObject):
    """Re-emits engine callbacks (worker threads) as Qt signals (delivered on the GUI thread)."""
    item_changed = Signal(object)
    item_removed = Signal(str)
    log_line = Signal(str, str)
    stats_changed = Signal(object)
    history_added = Signal(object)

    def __init__(self, manager: DownloadManager):
        super().__init__()
        manager.on_item.append(self.item_changed.emit)
        manager.on_removed.append(self.item_removed.emit)
        manager.on_log.append(self.log_line.emit)
        manager.on_stats.append(self.stats_changed.emit)
        manager.on_history.append(self.history_added.emit)


class Task(QThread):
    """Run fn(progress) off the GUI thread. Results come back as queued signals."""
    done = Signal(object)
    failed = Signal(object)
    message = Signal(str)

    def __init__(self, fn: Callable, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self._fn(self.message.emit))
        except Exception as exc:  # reported to the UI, never swallowed
            self.failed.emit(exc)


class AppContext(QObject):
    """Everything the pages share."""
    install_message = Signal(str)      # SteamCMD install/update output, shown on the Settings page
    install_state = Signal(bool)       # True while an install is running

    def __init__(self, settings: Settings, manager: DownloadManager):
        super().__init__()
        self.settings = settings
        self.manager = manager
        self.bridge = Bridge(manager)
        self._tasks: set[Task] = set()
        self._installing = False
        self.status_message: Callable[[str], None] = lambda _m: None

    # ---- SteamCMD availability
    def steamcmd_path(self):
        from ..steamcmd import find_steamcmd
        return find_steamcmd(self.settings)

    def install_steamcmd_async(self, then: Callable[[], None] | None = None) -> None:
        from ..steamcmd import install_steamcmd, managed_dir
        if self._installing:
            return
        self._installing = True
        self.install_state.emit(True)
        self.status_message("Installing SteamCMD…")

        def work(progress):
            return str(install_steamcmd(managed_dir(), log=progress))

        def done(path):
            self._installing = False
            self.install_state.emit(False)
            self.install_message.emit(f"SteamCMD ready: {path}")
            self.status_message("SteamCMD installed.")
            if then:
                then()

        def failed(exc):
            self._installing = False
            self.install_state.emit(False)
            self.install_message.emit(f"Install failed: {exc}")
            QMessageBox.critical(None, "SteamCMD install failed",
                                 f"{exc}\n\nCheck your internet connection, or download SteamCMD manually from "
                                 "https://developer.valvesoftware.com/wiki/SteamCMD and set its path in Settings.")

        self.run_async(work, done, failed, self.install_message.emit)

    def ensure_steamcmd(self, then: Callable[[], None]) -> None:
        """Run `then` once SteamCMD is available, offering to install it first if it is missing."""
        if self.steamcmd_path():
            then()
            return
        if not self.settings.auto_install_steamcmd:
            QMessageBox.warning(None, "SteamCMD not found",
                                "SteamCMD was not found. Open Settings and install it or set its path.")
            return
        reply = QMessageBox.question(
            None, "Install SteamCMD?",
            "SteamCMD is not installed. Download it from Valve now (about 3 MB) and set it up automatically?")
        if reply == QMessageBox.StandardButton.Yes:
            self.install_steamcmd_async(then)

    def start_queue(self) -> None:
        self.ensure_steamcmd(self.manager.start)

    def start_with_steamcmd_check(self, action: Callable[[], None]) -> None:
        self.ensure_steamcmd(action)

    def run_async(self, fn: Callable, on_done: Callable | None = None, on_error: Callable | None = None,
                  on_message: Callable | None = None) -> Task:
        task = Task(fn)
        self._tasks.add(task)
        q = Qt.ConnectionType.QueuedConnection
        if on_done:
            task.done.connect(on_done, q)
        if on_error:
            task.failed.connect(on_error, q)
        if on_message:
            task.message.connect(on_message, q)
        task.finished.connect(lambda t=task: self._tasks.discard(t), q)
        task.start()
        return task
