"""Per-item details: error explanation, suggested fix, destination and the relevant SteamCMD output."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout)

from ..models import Item, RETRYABLE_STATES
from .common import STATUS_COLORS, fmt_bytes, fmt_time


def item_report(item: Item) -> str:
    lines = [
        f"Mod:         {item.display_name}",
        f"Workshop ID: {item.item_id}",
        f"Status:      {item.status.value}",
        f"Attempts:    {item.attempts}",
        f"Destination: {item.dest or '—'}",
        f"Size:        {fmt_bytes(item.bytes_done)} of {fmt_bytes(item.bytes_total)}",
        f"Started:     {fmt_time(item.started_at)}",
        f"Finished:    {fmt_time(item.finished_at)}",
    ]
    if item.error:
        lines += ["", f"Problem:     {item.error.title} [{item.error.code}]",
                  f"Explanation: {item.error.explanation}", f"Suggestion:   {item.error.solution}"]
    if item.warnings:
        lines += ["", "Notes:"] + [f"  - {w}" for w in item.warnings]
    if item.output_tail:
        lines += ["", "SteamCMD output (last lines):"] + [f"  {l}" for l in item.output_tail]
    return "\n".join(lines)


class DetailsDialog(QDialog):
    def __init__(self, ctx, item: Item, parent=None):
        super().__init__(parent)
        self.ctx, self.item = ctx, item
        self.setWindowTitle(f"Details - {item.display_name}")
        self.resize(760, 560)
        lay = QVBoxLayout(self)

        head = QLabel(f"<b>{item.display_name}</b> &nbsp; <span style='color:#8b93a7'>#{item.item_id}</span>")
        head.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(head)
        color = STATUS_COLORS.get(item.status, "#8b93a7")
        st = QLabel(f"<span style='color:{color}; font-weight:600'>{item.status.value}</span>")
        lay.addWidget(st)

        if item.error:
            box = QLabel(
                f"<p><b>{item.error.title}</b></p><p>{item.error.explanation}</p>"
                f"<p><b>What to try:</b> {item.error.solution}</p>")
            box.setWordWrap(True)
            box.setTextFormat(Qt.TextFormat.RichText)
            lay.addWidget(box)

        self.text = QPlainTextEdit()
        self.text.setObjectName("log")
        self.text.setReadOnly(True)
        self.text.setPlainText(item_report(item))
        lay.addWidget(self.text, 1)

        row = QHBoxLayout()
        copy = QPushButton("Copy report")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(item_report(item)))
        row.addWidget(copy)
        logs = QPushButton("Open logs folder")
        logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ctx.manager.store.logs_dir))))
        row.addWidget(logs)
        row.addStretch(1)
        if item.status in RETRYABLE_STATES and (item.error is None or item.error.retryable or
                                                item.status.name == "CANCELLED"):
            retry = QPushButton("Retry")
            retry.setObjectName("primary")
            retry.clicked.connect(self._retry)
            row.addWidget(retry)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def _retry(self) -> None:
        self.ctx.start_with_steamcmd_check(lambda: self.ctx.manager.retry(self.item.item_id))
        self.accept()
