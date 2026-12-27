"""Mod Order page: arrange downloaded mods, check requirements, export the order for a server."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .. import modorder


class ModOrderPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.entries: dict[str, modorder.ModEntry] = {}
        root = QVBoxLayout(self)

        info = QLabel("Drag mods to set their load order (top loads first), or use the buttons. A mod's requirements "
                      "must be above it. 'Auto-sort' keeps your order but moves requirements up where needed. "
                      "The order is remembered and can be written into a dedicated server's config.")
        info.setWordWrap(True)
        info.setObjectName("muted")
        root.addWidget(info)

        bar = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        self.up_btn = QPushButton("Move up")
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QPushButton("Move down")
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.sort_btn = QPushButton("Auto-sort by requirements")
        self.sort_btn.setObjectName("primary")
        self.sort_btn.clicked.connect(lambda: self.auto_sort())
        for b in (self.refresh_btn, self.up_btn, self.down_btn, self.sort_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        bar.addWidget(self.summary)
        root.addLayout(bar)

        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.model().rowsMoved.connect(lambda *_a: self._order_changed())
        root.addWidget(self.list, 1)

        self.issues = QPlainTextEdit()
        self.issues.setObjectName("log")
        self.issues.setReadOnly(True)
        self.issues.setFixedHeight(120)
        self.issues.setPlaceholderText("Problems with the current order are listed here.")
        root.addWidget(self.issues)

        out = QHBoxLayout()
        self.copy_btn = QPushButton("Copy server lines")
        self.copy_btn.clicked.connect(lambda: self.copy_lines())
        self.write_btn = QPushButton("Write to server .ini…")
        self.write_btn.clicked.connect(lambda: self.write_ini())
        out.addWidget(self.copy_btn)
        out.addWidget(self.write_btn)
        out.addStretch(1)
        root.addLayout(out)

        self.refresh()

    # ---- loading
    def refresh(self) -> None:
        self.refresh_btn.setEnabled(False)
        dl = self.ctx.settings.download_dir
        self.ctx.run_async(lambda _p: modorder.collect_mods(dl), self._loaded,
                           lambda e: (self.refresh_btn.setEnabled(True), self.summary.setText(f"Scan failed: {e}")))

    def _loaded(self, entries: list) -> None:
        self.refresh_btn.setEnabled(True)
        self.entries = {e.mod_id: e for e in entries}
        saved = [i for i in self.ctx.manager.store.load_mod_order() if i in self.entries]
        rest = [e.mod_id for e in entries if e.mod_id not in set(saved)]
        self._fill(saved + rest)
        self._order_changed()

    def _fill(self, ids: list[str]) -> None:
        self.list.clear()
        for mid in ids:
            e = self.entries[mid]
            item = QListWidgetItem(f"{e.label}    [{mid}]    Workshop #{e.workshop_id}")
            item.setData(Qt.ItemDataRole.UserRole, mid)
            tip = f"Requires: {', '.join(e.requires)}" if e.requires else "No requirements declared"
            if e.incompatible:
                tip += f"\nIncompatible with: {', '.join(e.incompatible)}"
            item.setToolTip(tip)
            self.list.addItem(item)

    def _ids(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def _ordered(self) -> list[modorder.ModEntry]:
        return [self.entries[i] for i in self._ids() if i in self.entries]

    # ---- editing
    def _move(self, delta: int) -> None:
        row = self.list.currentRow()
        new = row + delta
        if row < 0 or not (0 <= new < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(new, item)
        self.list.setCurrentRow(new)
        self._order_changed()

    def auto_sort(self) -> None:
        ordered, notes = modorder.sort_by_dependencies(self._ordered(), preferred=self._ids())
        self._fill([e.mod_id for e in ordered])
        self._order_changed(extra_notes=notes)

    def _order_changed(self, extra_notes: list[str] | None = None) -> None:
        ids = self._ids()
        try:
            self.ctx.manager.store.save_mod_order(ids)
        except OSError:
            pass
        issues = modorder.check_order(self._ordered())
        lines = [f"[{i.level.upper()}] {i.text}" for i in issues] + [f"[WARN] {n}" for n in (extra_notes or [])]
        warn = sum(1 for i in issues if i.level == "warn") + len(extra_notes or [])
        self.issues.setPlainText("\n".join(lines) if lines else "No problems found with this order.")
        self.summary.setText(f"{len(ids)} mods, {warn} warning(s)")

    # ---- output
    def copy_lines(self) -> None:
        ws, mods = modorder.server_lines(self._ordered())
        QGuiApplication.clipboard().setText(f"{ws}\n{mods}")
        self.ctx.status_message("Copied WorkshopItems= and Mods= lines.")

    def write_ini(self) -> None:
        ordered = self._ordered()
        if not ordered:
            return
        start = str(Path(self.ctx.settings.zomboid_user_dir) / "Server")
        path, _ = QFileDialog.getOpenFileName(self, "Choose the server's .ini file", start, "Server config (*.ini)")
        if not path:
            return
        if QMessageBox.question(
                self, "Write to server config",
                f"Replace the Mods= and WorkshopItems= lines in:\n{path}\n\nEverything else in the file is kept, and a "
                "backup copy is saved next to it first. Stop the server before changing it.") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            backup = modorder.apply_to_server_ini(path, ordered)
        except OSError as exc:
            QMessageBox.warning(self, "Could not write", str(exc))
            return
        QMessageBox.information(self, "Done", f"Updated {path}" + (f"\nBackup: {backup}" if backup else ""))
