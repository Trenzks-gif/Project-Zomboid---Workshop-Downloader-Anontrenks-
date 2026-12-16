"""Logs & Errors page: live SteamCMD output and download history."""
from __future__ import annotations

import time

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from ..models import Status
from .common import STATUS_COLORS, fmt_bytes

FILTERS = ["All", "Successful", "Failed", "Incomplete"]


def _category(rec: dict) -> str:
    s = rec.get("status")
    if s == Status.COMPLETED.value:
        return "Incomplete" if rec.get("warnings") else "Successful"
    if s == Status.FAILED.value:
        return "Failed"
    return "Incomplete"       # cancelled / verification failed


def _record_text(rec: dict) -> str:
    err = rec.get("error") or {}
    out = [f"{rec.get('name') or 'Workshop item'}  (#{rec.get('item_id')})",
           f"Result: {rec.get('status')}   Attempts: {rec.get('attempts')}   "
           f"Size: {fmt_bytes(rec.get('bytes'))}   Duration: {rec.get('duration', 0):.0f}s",
           f"Destination: {rec.get('dest') or '—'}"]
    if err:
        out += ["", f"{err.get('title')} [{err.get('code')}]", err.get("explanation", ""),
                f"What to try: {err.get('solution', '')}"]
    if rec.get("warnings"):
        out += ["", "Notes:"] + [f"  - {w}" for w in rec["warnings"]]
    if rec.get("output_tail"):
        out += ["", "SteamCMD output:"] + [f"  {l}" for l in rec["output_tail"]]
    return "\n".join(out)


class LogsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.records: list[dict] = []
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        # ---- live log
        live = QWidget()
        lv = QVBoxLayout(live)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(10000)
        lv.addWidget(self.log, 1)
        row = QHBoxLayout()
        copy = QPushButton("Copy logs")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.log.toPlainText()))
        clear = QPushButton("Clear view")
        clear.clicked.connect(lambda: self.log.clear())
        folder = QPushButton("Open logs folder")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ctx.manager.store.logs_dir))))
        for b in (copy, clear, folder):
            row.addWidget(b)
        row.addStretch(1)
        lv.addLayout(row)
        tabs.addTab(live, "Live SteamCMD log")

        # ---- history
        hist = QWidget()
        hv = QVBoxLayout(hist)
        top = QHBoxLayout()
        top.addWidget(QLabel("Show:"))
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.filter.currentIndexChanged.connect(lambda _i: self.rebuild())
        top.addWidget(self.filter)
        top.addStretch(1)
        copy_sel = QPushButton("Copy details")
        copy_sel.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.detail.toPlainText()))
        top.addWidget(copy_sel)
        hv.addLayout(top)

        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time", "Mod", "Workshop ID", "Result", "Problem"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selected)
        split.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setObjectName("log")
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a history entry to see the explanation and SteamCMD output.")
        split.addWidget(self.detail)
        split.setSizes([300, 240])
        hv.addWidget(split, 1)
        tabs.addTab(hist, "History & errors")

        self.records = ctx.manager.store.load_history()
        self.rebuild()
        q = Qt.ConnectionType.QueuedConnection
        ctx.bridge.log_line.connect(self.on_log, q)
        ctx.bridge.history_added.connect(self.on_history, q)

    def on_log(self, item_id: str, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log.appendPlainText(f"[{stamp}] {('#' + item_id + ' ') if item_id else ''}{line}")

    def on_history(self, rec: dict) -> None:
        self.records.append(rec)
        self.rebuild()

    def rebuild(self) -> None:
        want = self.filter.currentText()
        shown = [r for r in reversed(self.records) if want == "All" or _category(r) == want]
        self._shown = shown
        self.table.setRowCount(len(shown))
        for i, r in enumerate(shown):
            self.table.setItem(i, 0, QTableWidgetItem(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.get("ts", 0)))))
            self.table.setItem(i, 1, QTableWidgetItem(r.get("name") or "—"))
            self.table.setItem(i, 2, QTableWidgetItem(str(r.get("item_id", ""))))
            res = QTableWidgetItem(str(r.get("status", "")))
            try:
                res.setForeground(QColor(STATUS_COLORS[Status(r.get("status"))]))
            except (ValueError, KeyError):
                pass
            self.table.setItem(i, 3, res)
            err = r.get("error") or {}
            self.table.setItem(i, 4, QTableWidgetItem(err.get("title", "") or ("; ".join(r.get("warnings") or []))))
        self.detail.clear()

    def _selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows and rows[0].row() < len(self._shown):
            self.detail.setPlainText(_record_text(self._shown[rows[0].row()]))
