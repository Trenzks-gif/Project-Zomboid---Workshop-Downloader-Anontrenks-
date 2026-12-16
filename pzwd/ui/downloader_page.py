"""Downloader page: single mods/IDs and Workshop collections."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import steam_api
from ..library import is_downloaded
from ..manager import AddResult
from ..parsing import extract_single_id, extract_workshop_ids
from .common import fmt_bytes

COLS = ["", "Mod", "Workshop ID", "Size", "Status on Steam", "On disk"]


class DownloaderPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.collection: steam_api.CollectionResult | None = None
        root = QVBoxLayout(self)

        # ---- single mods ------------------------------------------------------------
        box = QGroupBox("Single mods")
        v = QVBoxLayout(box)
        v.addWidget(QLabel("Paste one or more Workshop URLs or item IDs (one per line, or separated by spaces/commas)."))
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("https://steamcommunity.com/sharedfiles/filedetails/?id=2169435993\n2200148440")
        self.input.setFixedHeight(90)
        v.addWidget(self.input)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Add to queue")
        self.add_btn.clicked.connect(lambda: self.queue_text(start=False))
        self.dl_btn = QPushButton("Download")
        self.dl_btn.setObjectName("primary")
        self.dl_btn.clicked.connect(lambda: self.queue_text(start=True))
        row.addWidget(self.add_btn)
        row.addWidget(self.dl_btn)
        row.addStretch(1)
        v.addLayout(row)
        self.single_status = QLabel("")
        self.single_status.setObjectName("muted")
        self.single_status.setWordWrap(True)
        v.addWidget(self.single_status)
        root.addWidget(box)

        # ---- collection -------------------------------------------------------------
        cbox = QGroupBox("Workshop collection")
        cv = QVBoxLayout(cbox)
        cv.addWidget(QLabel("SteamCMD cannot download a collection directly, so the collection is read from Steam "
                            "first and its mods are queued one by one."))
        crow = QHBoxLayout()
        self.coll_input = QLineEdit()
        self.coll_input.setPlaceholderText("Collection URL or ID")
        self.coll_input.returnPressed.connect(self.load_collection)
        self.load_btn = QPushButton("Load collection")
        self.load_btn.clicked.connect(self.load_collection)
        crow.addWidget(self.coll_input, 1)
        crow.addWidget(self.load_btn)
        cv.addLayout(crow)
        self.coll_status = QLabel("")
        self.coll_status.setObjectName("muted")
        self.coll_status.setWordWrap(True)
        cv.addWidget(self.coll_status)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (2, 3, 5):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        cv.addWidget(self.table, 1)

        brow = QHBoxLayout()
        self.sel_all = QPushButton("Select all available")
        self.sel_all.clicked.connect(lambda: self._set_checks(True))
        self.sel_none = QPushButton("Select none")
        self.sel_none.clicked.connect(lambda: self._set_checks(False))
        self.add_sel = QPushButton("Add selected to queue")
        self.add_sel.clicked.connect(lambda: self.queue_collection(selected_only=True, start=False))
        self.dl_sel = QPushButton("Download selected")
        self.dl_sel.clicked.connect(lambda: self.queue_collection(selected_only=True, start=True))
        self.dl_all = QPushButton("Download entire collection")
        self.dl_all.setObjectName("primary")
        self.dl_all.clicked.connect(lambda: self.queue_collection(selected_only=False, start=True))
        for b in (self.sel_all, self.sel_none):
            brow.addWidget(b)
        brow.addStretch(1)
        for b in (self.add_sel, self.dl_sel, self.dl_all):
            brow.addWidget(b)
        cv.addLayout(brow)
        self._collection_buttons(False)
        root.addWidget(cbox, 1)

    # ================================================================== single mods
    def queue_text(self, start: bool) -> None:
        ids, bad = extract_workshop_ids(self.input.toPlainText())
        if not ids:
            self.single_status.setText("No Workshop ID found. Paste a Workshop URL (…?id=1234567890) or the numeric ID.")
            return
        notes = []
        if bad:
            notes.append(f"Ignored (not a Workshop link or ID): {', '.join(bad[:5])}{'…' if len(bad) > 5 else ''}")
        self._set_single_busy(True, "Checking mods on Steam…")

        def lookup(_progress):
            try:
                return steam_api.get_details(ids)
            except steam_api.SteamApiError as e:
                return e

        def done(result):
            self._set_single_busy(False)
            infos = result if isinstance(result, dict) else {}
            if isinstance(result, steam_api.SteamApiError):
                notes.append(f"Could not check mods on Steam ({result.message}); queuing them without checking.")
            self._enqueue(ids, infos, start, notes)

        self.ctx.run_async(lookup, done, lambda e: (self._set_single_busy(False),
                                                    self.single_status.setText(f"Lookup failed: {e}")))

    def _set_single_busy(self, busy: bool, text: str = "") -> None:
        for b in (self.add_btn, self.dl_btn):
            b.setEnabled(not busy)
        if busy:
            self.single_status.setText(text)

    def _enqueue(self, ids, infos, start, notes) -> None:
        added = dup = have = 0
        skipped: list[str] = []
        for wid in ids:
            info = infos.get(wid)
            if info and info.file_type == steam_api.FILETYPE_COLLECTION:
                skipped.append(f"{wid}: this is a collection - use the collection box below")
                continue
            if info and info.availability != steam_api.AVAILABLE:
                skipped.append(f"{wid}: {steam_api.AVAILABILITY_TEXT.get(info.availability, info.availability)}")
                continue
            res = self.ctx.manager.add(wid, name=info.title if info else "", expected_size=info.size if info else None,
                                       availability=info.availability if info else "")
            if res == AddResult.ADDED:
                added += 1
                if info and info.title:
                    self.ctx.manager.store.set_name_info(wid, info.title, info.size)
            elif res == AddResult.DUPLICATE:
                dup += 1
            elif res == AddResult.ALREADY_DOWNLOADED:
                have += 1
        parts = [f"Added {added} to the queue."]
        if dup:
            parts.append(f"{dup} already in the queue.")
        if have:
            parts.append(f"{have} already downloaded (use 'Downloaded Mods → Re-download' to fetch again).")
        parts += notes
        self.single_status.setText(" ".join(parts))
        if skipped:
            QMessageBox.information(self, "Some items were not queued", "\n".join(skipped))
        if added:
            self.input.clear()
            if start:
                self.ctx.start_queue()

    # ================================================================== collections
    def load_collection(self) -> None:
        cid = extract_single_id(self.coll_input.text())
        if not cid:
            self.coll_status.setText("Enter a collection URL or ID.")
            return
        self.load_btn.setEnabled(False)
        self.coll_status.setText("Contacting Steam…")
        self.table.setRowCount(0)
        self._collection_buttons(False)

        def work(progress):
            return steam_api.resolve_collection(cid, progress=progress)

        self.ctx.run_async(work, self._collection_loaded, self._collection_failed,
                           on_message=self.coll_status.setText)

    def _collection_failed(self, exc) -> None:
        self.load_btn.setEnabled(True)
        if isinstance(exc, steam_api.SteamApiError):
            extra = ""
            if exc.kind in ("network", "http", "bad_response"):
                extra = ("\n\nAlternative: open the collection in your browser, copy the mod links/IDs, and paste them "
                         "into the 'Single mods' box above - they are queued the same way.")
            self.coll_status.setText(exc.message + extra)
        else:
            self.coll_status.setText(f"Unexpected error: {exc}")

    def _collection_loaded(self, res: steam_api.CollectionResult) -> None:
        self.load_btn.setEnabled(True)
        self.collection = res
        dl_dir = self.ctx.settings.download_dir
        self.table.setRowCount(len(res.entries))
        n_ok = 0
        for r, e in enumerate(res.entries):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            if e.available:
                chk.setCheckState(Qt.CheckState.Checked)
                n_ok += 1
            else:
                chk.setFlags(Qt.ItemFlag.NoItemFlags)
                chk.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(r, 0, chk)
            name = QTableWidgetItem(e.name or "(name unavailable)")
            self.table.setItem(r, 1, name)
            self.table.setItem(r, 2, QTableWidgetItem(e.item_id))
            self.table.setItem(r, 3, QTableWidgetItem(fmt_bytes(e.info.size) if e.info and e.info.size else "—"))
            status = QTableWidgetItem(steam_api.AVAILABILITY_TEXT.get(e.availability, e.availability))
            if not e.available:
                status.setForeground(Qt.GlobalColor.red if e.availability != steam_api.UNKNOWN else Qt.GlobalColor.yellow)
                for c in (1, 2, 3):
                    self.table.item(r, c).setForeground(Qt.GlobalColor.gray)
            self.table.setItem(r, 4, status)
            self.table.setItem(r, 5, QTableWidgetItem("Downloaded" if is_downloaded(dl_dir, e.item_id) else ""))
        bad = len(res.entries) - n_ok
        title = res.title or f"Collection {res.collection_id}"
        msg = f"{title}: {len(res.entries)} mods, {n_ok} available"
        if bad:
            msg += f", {bad} unavailable (private, deleted or inaccessible - they will not be queued)"
        msg += f". Source: {res.method}."
        if res.nested:
            msg += f" Includes {len(res.nested)} nested collection(s)."
        if res.warnings:
            msg += "\n" + "\n".join(res.warnings)
        self.coll_status.setText(msg)
        self._collection_buttons(bool(res.entries))

    def _collection_buttons(self, on: bool) -> None:
        for b in (self.sel_all, self.sel_none, self.add_sel, self.dl_sel, self.dl_all):
            b.setEnabled(on)

    def _set_checks(self, checked: bool) -> None:
        if not self.collection:
            return
        for r, e in enumerate(self.collection.entries):
            it = self.table.item(r, 0)
            if e.available:
                it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def queue_collection(self, selected_only: bool, start: bool) -> None:
        if not self.collection:
            return
        added = dup = have = 0
        for r, e in enumerate(self.collection.entries):
            if not e.available:
                continue
            if selected_only and self.table.item(r, 0).checkState() != Qt.CheckState.Checked:
                continue
            res = self.ctx.manager.add(e.item_id, name=e.name, expected_size=e.info.size if e.info else None,
                                       availability=e.availability)
            if res == AddResult.ADDED:
                added += 1
                if e.name:
                    self.ctx.manager.store.set_name_info(e.item_id, e.name, e.info.size if e.info else None)
            elif res == AddResult.DUPLICATE:
                dup += 1
            elif res == AddResult.ALREADY_DOWNLOADED:
                have += 1
        text = f"Added {added} mods to the queue."
        if dup:
            text += f" {dup} already queued."
        if have:
            text += f" {have} already downloaded (skipped; use Re-download on the Downloaded Mods page)."
        self.coll_status.setText(text)
        if added and start:
            self.ctx.start_queue()
