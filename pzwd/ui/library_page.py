"""Downloaded Mods page: what is on disk, verification, re-download and install-to-game helpers."""
from __future__ import annotations

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import verify
from ..library import LibraryEntry, install_to_zomboid, scan_library
from .common import fmt_bytes

COLS = ["Mod", "Workshop ID", "Size", "Location", "Verification", "Actions"]
C_MOD, C_ID, C_SIZE, C_LOC, C_VER, C_ACT = range(6)


class _Actions(QWidget):
    def __init__(self, page: "LibraryPage", wid: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(4)
        for text, slot in (("Open folder", page.open_folder), ("Verify", page.verify_one),
                           ("Re-download", page.redownload), ("Install to Zomboid", page.install)):
            b = QPushButton(text)
            b.setObjectName("small")
            b.clicked.connect(lambda _=False, s=slot: s(wid))
            lay.addWidget(b)


class LibraryPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.entries: dict[str, LibraryEntry] = {}
        self.rows: dict[str, int] = {}
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        self.verify_all_btn = QPushButton("Verify all")
        self.verify_all_btn.clicked.connect(lambda: self.verify_all())
        self.install_all_btn = QPushButton("Install all to Zomboid")
        self.install_all_btn.clicked.connect(lambda: self.install_all())
        bar.addWidget(self.refresh_btn)
        bar.addWidget(self.verify_all_btn)
        bar.addWidget(self.install_all_btn)
        bar.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        bar.addWidget(self.summary)
        root.addLayout(bar)

        hint = QLabel("Files are kept exactly as Steam delivered them. 'Install to Zomboid' copies the mod folders "
                      "into your Zomboid/mods folder (set in Settings) and leaves the download untouched.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(C_MOD, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(C_LOC, QHeaderView.ResizeMode.Stretch)
        for c in (C_ID, C_SIZE, C_VER, C_ACT):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        # refresh when a download finishes
        ctx.bridge.history_added.connect(lambda _rec: self.refresh(), Qt.ConnectionType.QueuedConnection)
        self.refresh()

    # ---- listing
    def refresh(self) -> None:
        self.refresh_btn.setEnabled(False)
        download_dir = self.ctx.settings.download_dir
        self.ctx.run_async(lambda _p: scan_library(download_dir), self._listed,
                           lambda e: (self.refresh_btn.setEnabled(True), self.summary.setText(f"Scan failed: {e}")))

    def _listed(self, entries: list[LibraryEntry]) -> None:
        self.refresh_btn.setEnabled(True)
        old = {wid: self.table.item(r, C_VER).text() for wid, r in self.rows.items() if self.table.item(r, C_VER)}
        self.table.setRowCount(0)
        self.rows.clear()
        self.entries = {e.item_id: e for e in entries}
        for e in entries:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.rows[e.item_id] = r
            cached = self.ctx.manager.store.get_name_info(e.item_id).get("name", "")
            name = ", ".join(e.mod_names[:3]) + ("…" if len(e.mod_names) > 3 else "") if e.mod_names else cached
            queued = self.ctx.manager.get(e.item_id)
            if queued and queued.name and not e.mod_names:
                name = queued.name
            self.table.setItem(r, C_MOD, QTableWidgetItem(name or "(unnamed)"))
            self.table.setItem(r, C_ID, QTableWidgetItem(e.item_id))
            self.table.setItem(r, C_SIZE, QTableWidgetItem(fmt_bytes(e.size)))
            self.table.setItem(r, C_LOC, QTableWidgetItem(e.path))
            ver = QTableWidgetItem(old.get(e.item_id) or ("No mod.info found" if not e.has_mod_info else "Not verified"))
            if not e.has_mod_info:
                ver.setForeground(QColor("#ff8a4c"))
            self.table.setItem(r, C_VER, ver)
            self.table.setCellWidget(r, C_ACT, _Actions(self, e.item_id))
        total = sum(e.size for e in entries)
        self.summary.setText(f"{len(entries)} downloaded, {fmt_bytes(total)}")

    # ---- actions
    def open_folder(self, wid: str) -> None:
        e = self.entries.get(wid)
        if e:
            QDesktopServices.openUrl(QUrl.fromLocalFile(e.path))

    def verify_one(self, wid: str) -> None:
        self._verify([wid])

    def verify_all(self) -> None:
        self._verify(list(self.entries))

    def _verify(self, ids: list[str]) -> None:
        dl = self.ctx.settings.download_dir
        names = {w: self.ctx.manager.store.get_name_info(w) for w in ids}

        def work(progress):
            out = []
            for w in ids:
                progress(w)
                out.append(verify.verify_item(dl, w, names[w].get("size")))
            return out

        self.summary.setText(f"Verifying {len(ids)}…")
        self.ctx.run_async(work, self._verified, lambda e: self.summary.setText(f"Verify failed: {e}"))

    def _verified(self, results: list) -> None:
        bad = 0
        for vr in results:
            r = self.rows.get(vr.item_id)
            if r is None:
                continue
            it = self.table.item(r, C_VER)
            if vr.level == verify.OK:
                it.setText("OK")
                it.setForeground(QColor("#3ecf8e"))
            elif vr.level == verify.WARN:
                it.setText("Warning")
                it.setForeground(QColor("#f5a524"))
            else:
                it.setText("Failed - re-download")
                it.setForeground(QColor("#ff5c6c"))
                bad += 1
            it.setToolTip("\n".join(f"[{c.level.upper()}] {c.name}: {c.detail}" for c in vr.checks))
        self.summary.setText(f"Verified {len(results)}: {bad} failed. Hover the Verification column for details.")

    def redownload(self, wid: str) -> None:
        name = self.table.item(self.rows[wid], C_MOD).text() if wid in self.rows else ""
        self.ctx.ensure_steamcmd(lambda: self.ctx.manager.redownload(wid, name if name != "(unnamed)" else ""))
        self.ctx.status_message(f"Re-downloading {wid} (SteamCMD will validate and repair files).")

    def install_all(self) -> None:
        dest = self.ctx.settings.zomboid_user_dir
        if QMessageBox.question(self, "Install all", f"Copy every downloaded mod into {dest}/mods?") \
                != QMessageBox.StandardButton.Yes:
            return
        done, problems = 0, []
        for wid, e in self.entries.items():
            try:
                install_to_zomboid(e.path, dest)
                done += 1
            except (OSError, FileNotFoundError) as exc:
                problems.append(f"{wid}: {exc}")
        text = f"Copied {done} of {len(self.entries)} downloads to {dest}/mods."
        if problems:
            text += "\n\nCould not copy:\n" + "\n".join(problems[:15])
        QMessageBox.information(self, "Install all", text)

    def install(self, wid: str) -> None:
        e = self.entries.get(wid)
        if not e:
            return
        try:
            copied = install_to_zomboid(e.path, self.ctx.settings.zomboid_user_dir)
        except (OSError, FileNotFoundError) as exc:
            QMessageBox.warning(self, "Could not install", str(exc))
            return
        QMessageBox.information(
            self, "Installed",
            f"Copied {len(copied)} mod folder(s) to {self.ctx.settings.zomboid_user_dir}/mods:\n\n" + "\n".join(copied) +
            "\n\nEnable them in Project Zomboid's Mods menu (or add their Mod IDs to your server's Mods= line).")
