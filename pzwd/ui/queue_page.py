"""Download Queue page."""
from __future__ import annotations

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..models import ACTIVE_STATES, Item, RETRYABLE_STATES, Status
from .common import STATUS_COLORS, fmt_bytes, fmt_speed, fmt_time
from .details_dialog import DetailsDialog

COLS = ["Mod", "Workshop ID", "Status", "Progress", "Size", "Speed", "Started", "Finished", "Actions"]
C_MOD, C_ID, C_STATUS, C_PROG, C_SIZE, C_SPEED, C_START, C_END, C_ACT = range(9)


class _Actions(QWidget):
    def __init__(self, page: "QueuePage", item_id: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(4)

        def btn(text, slot):
            b = QPushButton(text)
            b.setObjectName("small")
            b.clicked.connect(lambda: slot(item_id))
            lay.addWidget(b)
            return b

        self.details = btn("Details", page.show_details)
        self.retry = btn("Retry", page.retry)
        self.cancel = btn("Cancel", page.cancel)
        self.folder = btn("Folder", page.open_folder)
        self.remove = btn("Remove", page.remove)

    def refresh(self, item: Item) -> None:
        active = item.status in ACTIVE_STATES
        self.cancel.setVisible(active or item.status == Status.WAITING)
        self.retry.setVisible(item.status in RETRYABLE_STATES and (item.error is None or item.error.retryable
                                                                  or item.status == Status.CANCELLED))
        self.folder.setVisible(item.status in (Status.COMPLETED, Status.VERIFICATION_FAILED))
        self.details.setVisible(bool(item.error or item.warnings or item.output_tail))


class QueuePage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.rows: dict[str, int] = {}
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.start_btn = QPushButton("Start queue")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(lambda: ctx.start_queue())
        self.pause_btn = QPushButton("Pause (finish current)")
        self.pause_btn.clicked.connect(lambda: ctx.manager.pause())
        self.cancel_btn = QPushButton("Cancel all")
        self.cancel_btn.clicked.connect(lambda: ctx.manager.cancel_all())
        self.clear_btn = QPushButton("Clear completed")
        self.clear_btn.clicked.connect(lambda: ctx.manager.clear_finished())
        for b in (self.start_btn, self.pause_btn, self.cancel_btn, self.clear_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        bar.addWidget(self.summary)
        root.addLayout(bar)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(C_MOD, QHeaderView.ResizeMode.Stretch)
        for c in (C_ID, C_STATUS, C_SIZE, C_SPEED, C_START, C_END, C_ACT):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(C_PROG, 170)
        h.setSectionResizeMode(C_PROG, QHeaderView.ResizeMode.Fixed)
        self.table.cellDoubleClicked.connect(self._double_click)
        root.addWidget(self.table, 1)

        q = Qt.ConnectionType.QueuedConnection
        ctx.bridge.item_changed.connect(self.on_item, q)
        ctx.bridge.item_removed.connect(self.on_removed, q)
        for it in ctx.manager.items():
            self.on_item(it)

    # ---- model -> view
    def on_item(self, item: Item) -> None:
        row = self.rows.get(item.item_id)
        if row is None:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.rows[item.item_id] = row
            for c in (C_MOD, C_ID, C_STATUS, C_SIZE, C_SPEED, C_START, C_END):
                self.table.setItem(row, c, QTableWidgetItem(""))
            bar = QProgressBar()
            bar.setRange(0, 1000)
            self.table.setCellWidget(row, C_PROG, bar)
            self.table.setCellWidget(row, C_ACT, _Actions(self, item.item_id))
        t = self.table
        t.item(row, C_MOD).setText(item.display_name)
        t.item(row, C_MOD).setToolTip(item.dest or "")
        t.item(row, C_ID).setText(item.item_id)
        st = t.item(row, C_STATUS)
        label = item.status.value
        if item.status in (Status.RETRYING, Status.DOWNLOADING) and item.attempts > 1:
            label += f" (attempt {item.attempts})"
        st.setText(label)
        st.setForeground(QColor(STATUS_COLORS.get(item.status, "#e6e9f0")))
        if item.error:
            st.setToolTip(f"{item.error.title}\n{item.error.explanation}\n\nTry: {item.error.solution}")
        else:
            st.setToolTip("\n".join(item.warnings))

        bar: QProgressBar = t.cellWidget(row, C_PROG)
        if item.status == Status.COMPLETED:
            bar.setRange(0, 1000)
            bar.setValue(1000)
            bar.setFormat("100%" if not item.warnings else "100% (see notes)")
        elif item.status == Status.DOWNLOADING and item.progress is None:
            bar.setRange(0, 0)                    # busy indicator: no measurable progress yet
            bar.setFormat("")
        elif item.progress is not None and item.status in ACTIVE_STATES:
            bar.setRange(0, 1000)
            bar.setValue(int(item.progress * 1000))
            bar.setFormat(f"{item.progress * 100:.0f}%")
        else:
            bar.setRange(0, 1000)
            bar.setValue(int((item.progress or 0) * 1000) if item.status != Status.WAITING else 0)
            bar.setFormat("" if item.status == Status.WAITING else f"{(item.progress or 0) * 100:.0f}%")

        if item.bytes_total:
            t.item(row, C_SIZE).setText(f"{fmt_bytes(item.bytes_done)} / {fmt_bytes(item.bytes_total)}"
                                        if item.status in ACTIVE_STATES else fmt_bytes(item.bytes_done or item.bytes_total))
        else:
            t.item(row, C_SIZE).setText(fmt_bytes(item.bytes_done))
        t.item(row, C_SPEED).setText(fmt_speed(item.speed) if item.status == Status.DOWNLOADING else "—")
        t.item(row, C_START).setText(fmt_time(item.started_at))
        t.item(row, C_END).setText(fmt_time(item.finished_at))
        t.cellWidget(row, C_ACT).refresh(item)
        self._update_summary()

    def on_removed(self, item_id: str) -> None:
        if item_id not in self.rows:
            return
        self.table.setRowCount(0)
        self.rows.clear()
        for it in self.ctx.manager.items():
            self.on_item(it)
        self._update_summary()

    def _update_summary(self) -> None:
        items = self.ctx.manager.items()
        self.summary.setText(f"{len(items)} items")

    # ---- actions
    def _item(self, item_id: str):
        return self.ctx.manager.get(item_id)

    def show_details(self, item_id: str) -> None:
        it = self._item(item_id)
        if it:
            DetailsDialog(self.ctx, it, self).exec()

    def _double_click(self, row: int, _col: int) -> None:
        for wid, r in self.rows.items():
            if r == row:
                self.show_details(wid)
                return

    def retry(self, item_id: str) -> None:
        self.ctx.ensure_steamcmd(lambda: self.ctx.manager.retry(item_id))

    def cancel(self, item_id: str) -> None:
        self.ctx.manager.cancel(item_id)

    def remove(self, item_id: str) -> None:
        self.ctx.manager.remove(item_id)

    def open_folder(self, item_id: str) -> None:
        it = self._item(item_id)
        if it and it.dest:
            QDesktopServices.openUrl(QUrl.fromLocalFile(it.dest))
