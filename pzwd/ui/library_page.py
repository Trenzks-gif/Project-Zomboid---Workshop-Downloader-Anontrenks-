"""Downloaded Mods page: SteamCMD downloads and the mods found in your Zomboid mods folder."""
from __future__ import annotations

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import steam_api, updates, verify
from ..library import LibraryEntry, build_library, install_to_zomboid
from ..parsing import extract_single_id
from .common import fmt_bytes

COLS = ["Mod", "Workshop ID", "Where", "Size", "Location", "Verification", "Update", "Actions"]
C_MOD, C_ID, C_WHERE, C_SIZE, C_LOC, C_VER, C_UPD, C_ACT = range(8)

LINK_TEXT = {
    "download": "its download is on disk",
    "installed": "remembered from an earlier download",
    "mod.info": "from the Steam link inside the mod's own mod.info",
    "manual": "linked by you",
}


class _Actions(QWidget):
    """Only the buttons that make sense for this entry are shown."""

    def __init__(self, page: "LibraryPage", e: LibraryEntry):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(4)
        key = e.key
        buttons = [("Open folder", page.open_folder)]
        buttons.append(("Verify", page.verify_one))
        buttons.append(("Re-download", page.redownload) if e.item_id else ("Link to Workshop…", page.link))
        if e.in_downloads:
            buttons.append(("Install to Zomboid", page.install))
        for text, slot in buttons:
            b = QPushButton(text)
            b.setObjectName("small")
            b.clicked.connect(lambda _=False, s=slot: s(key))
            lay.addWidget(b)


class LibraryPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.entries: dict[str, LibraryEntry] = {}      # keyed by entry.key (Workshop ID, or "local:<folder>")
        self.rows: dict[str, int] = {}
        self.updates: dict[str, updates.UpdateStatus] = {}
        root = QVBoxLayout(self)

        bar = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(lambda: self.refresh())
        self.verify_all_btn = QPushButton("Verify all")
        self.verify_all_btn.clicked.connect(lambda: self.verify_all())
        self.install_all_btn = QPushButton("Install all to Zomboid")
        self.install_all_btn.clicked.connect(lambda: self.install_all())
        self.check_btn = QPushButton("Check for updates")
        self.check_btn.clicked.connect(lambda: self.check_updates())
        self.update_all_btn = QPushButton("Update all")
        self.update_all_btn.setObjectName("primary")
        self.update_all_btn.setEnabled(False)
        self.update_all_btn.clicked.connect(lambda: self.update_all())
        for b in (self.refresh_btn, self.verify_all_btn, self.check_btn, self.update_all_btn, self.install_all_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        bar.addWidget(self.summary)
        root.addLayout(bar)

        hint = QLabel("Mods already in your Zomboid mods folder (set in Settings) are listed too, so they stay here "
                      "after you delete the SteamCMD download, and they can still be updated. The app remembers which "
                      "Workshop item a mod came from while its download exists. A mod it can't identify shows "
                      "'not linked': use 'Link to Workshop…' once, or download it again.")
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
        for c in (C_ID, C_WHERE, C_SIZE, C_VER, C_UPD, C_ACT):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        # refresh when a download finishes
        ctx.bridge.history_added.connect(lambda _rec: self.refresh(), Qt.ConnectionType.QueuedConnection)
        self.refresh()

    # ---- listing
    def refresh(self) -> None:
        self.refresh_btn.setEnabled(False)
        download_dir = self.ctx.settings.download_dir
        zomboid_dir = self.ctx.settings.zomboid_user_dir
        registry = self.ctx.manager.store.installed
        self.ctx.run_async(lambda _p: build_library(download_dir, zomboid_dir, registry), self._listed,
                           lambda e: (self.refresh_btn.setEnabled(True), self.summary.setText(f"Scan failed: {e}")))

    def _display_name(self, e: LibraryEntry) -> str:
        if e.mod_names:
            return ", ".join(e.mod_names[:3]) + ("…" if len(e.mod_names) > 3 else "")
        if e.item_id:
            queued = self.ctx.manager.get(e.item_id)
            if queued and queued.name:
                return queued.name
            return self.ctx.manager.store.get_name_info(e.item_id).get("name", "") or e.local_name
        return e.local_name

    @staticmethod
    def _where(e: LibraryEntry) -> tuple[str, str]:
        if e.in_downloads and e.in_zomboid:
            return "Downloaded + in Zomboid", "The download is on disk and a copy is in your Zomboid mods folder."
        if e.in_downloads:
            return "Downloaded", "Not copied into your Zomboid mods folder."
        if e.item_id:
            return "In Zomboid", (f"The SteamCMD download is gone. Linked to Workshop #{e.item_id}: "
                                  f"{LINK_TEXT.get(e.link_source, e.link_source)}.")
        return "In Zomboid (not linked)", ("The app doesn't know which Workshop item this came from. "
                                           "Use 'Link to Workshop…' so it can be updated.")

    def _listed(self, entries: list[LibraryEntry]) -> None:
        self.refresh_btn.setEnabled(True)
        old = {k: self.table.item(r, C_VER).text() for k, r in self.rows.items() if self.table.item(r, C_VER)}
        self.table.setRowCount(0)
        self.rows.clear()
        self.entries = {e.key: e for e in entries}
        for e in entries:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.rows[e.key] = r
            self.table.setItem(r, C_MOD, QTableWidgetItem(self._display_name(e) or "(unnamed)"))
            self.table.setItem(r, C_ID, QTableWidgetItem(e.item_id or "—"))
            where, tip = self._where(e)
            wi = QTableWidgetItem(where)
            wi.setToolTip(tip)
            if not e.item_id:
                wi.setForeground(QColor("#f5a524"))
            self.table.setItem(r, C_WHERE, wi)
            self.table.setItem(r, C_SIZE, QTableWidgetItem(fmt_bytes(e.size)))
            self.table.setItem(r, C_LOC, QTableWidgetItem(e.folder_to_open))
            ver = QTableWidgetItem(old.get(e.key) or ("No mod.info found" if not e.has_mod_info else "Not verified"))
            if not e.has_mod_info:
                ver.setForeground(QColor("#ff8a4c"))
            self.table.setItem(r, C_VER, ver)
            self.table.setItem(r, C_UPD, self._update_item(e, self.updates.get(e.item_id)))
            self.table.setCellWidget(r, C_ACT, _Actions(self, e))
        n_dl = sum(1 for e in entries if e.in_downloads)
        n_only = sum(1 for e in entries if not e.in_downloads and e.item_id)
        n_unlinked = sum(1 for e in entries if not e.item_id)
        text = f"{n_dl} downloaded"
        if n_only:
            text += f", {n_only} only in Zomboid"
        if n_unlinked:
            text += f", {n_unlinked} not linked"
        self.summary.setText(text + f", {fmt_bytes(sum(e.size for e in entries))}")

    # ---- updates
    @staticmethod
    def _update_item(e: LibraryEntry, st) -> QTableWidgetItem:
        if not e.item_id:
            it = QTableWidgetItem("Not linked")
            it.setToolTip("Link this mod to its Workshop page to check it for updates.")
            return it
        if st is None:
            return QTableWidgetItem("Not checked")
        it = QTableWidgetItem(updates.STATE_TEXT.get(st.state, st.state))
        colors = {updates.UPDATE: "#f5a524", updates.UP_TO_DATE: "#3ecf8e",
                  updates.UNAVAILABLE: "#ff5c6c", updates.UNKNOWN: "#8b93a7"}
        it.setForeground(QColor(colors.get(st.state, "#8b93a7")))
        it.setToolTip(st.detail)
        return it

    def check_updates(self) -> None:
        ids = [e.item_id for e in self.entries.values() if e.item_id]
        if not ids:
            self.summary.setText("No mods linked to the Workshop yet.")
            return
        dl = self.ctx.settings.download_dir
        fallback = {wid: rec.get("timeupdated") for wid, rec in self.ctx.manager.store.installed.all().items()
                    if rec.get("timeupdated")}
        self.check_btn.setEnabled(False)
        self.summary.setText(f"Checking {len(ids)} mods on Steam…")

        def work(_progress):
            try:
                return updates.check_updates(dl, ids, fallback_ts=fallback)
            except steam_api.SteamApiError as e:
                return e

        self.ctx.run_async(work, self._updates_checked,
                           lambda e: (self.check_btn.setEnabled(True), self.summary.setText(f"Update check failed: {e}")))

    def _updates_checked(self, result) -> None:
        self.check_btn.setEnabled(True)
        if isinstance(result, steam_api.SteamApiError):
            self.summary.setText(f"Could not check for updates: {result.message}")
            return
        self.updates = {s.item_id: s for s in result}
        for key, row in self.rows.items():
            e = self.entries.get(key)
            if e:
                self.table.setItem(row, C_UPD, self._update_item(e, self.updates.get(e.item_id)))
        n = sum(1 for s in result if s.state == updates.UPDATE)
        unknown = sum(1 for s in result if s.state == updates.UNKNOWN)
        text = f"{n} update(s) available out of {len(result)}."
        if unknown:
            text += f" {unknown} could not be compared (hover the Update column; re-downloading once fixes most)."
        self.summary.setText(text)
        self.update_all_btn.setEnabled(n > 0)

    def update_all(self) -> None:
        todo = [s for s in self.updates.values() if s.state == updates.UPDATE]
        if not todo:
            return

        def queue_all():
            # Runs only once SteamCMD is available (the user may be asked to install it first).
            for s in todo:
                e = self.entries.get(s.item_id)
                # A mod that is in your Zomboid folder gets the new version copied there when it finishes.
                self.ctx.manager.add(s.item_id, name=s.name, force=True, install_after=bool(e and e.in_zomboid))
                row = self.rows.get(s.item_id)
                if row is not None:
                    self.table.setItem(row, C_UPD, QTableWidgetItem("Updating…"))
            self.ctx.manager.start()
            self.update_all_btn.setEnabled(False)
            self.ctx.status_message(f"Updating {len(todo)} mod(s). Progress is on the Download Queue page. "
                                    "Press 'Check for updates' again when they finish.")

        self.ctx.ensure_steamcmd(queue_all)

    # ---- linking a Zomboid mod to its Workshop item
    def link(self, key: str) -> None:
        e = self.entries.get(key)
        if not e or e.item_id:
            return
        label = self._display_name(e)
        text, ok = QInputDialog.getText(self, "Link to Workshop",
                                        f"Paste the Workshop link or ID for '{label}':")
        if not ok:
            return
        wid = extract_single_id(text)
        if not wid:
            QMessageBox.warning(self, "Not a Workshop link", "I couldn't find a Workshop ID in that. "
                                "Paste a link like https://steamcommunity.com/sharedfiles/filedetails/?id=1234567890")
            return
        self.summary.setText("Checking that mod on Steam…")

        def work(_progress):
            try:
                return steam_api.get_details([wid]).get(wid)
            except steam_api.SteamApiError as exc:
                return exc

        def done(info):
            title = ""
            if isinstance(info, steam_api.SteamApiError):
                question = f"Could not check Workshop #{wid} on Steam ({info.message}).\n\nLink '{label}' to it anyway?"
            elif info is None or info.availability != steam_api.AVAILABLE:
                why = steam_api.AVAILABILITY_TEXT.get(info.availability, "not available") if info else "not found"
                question = f"Workshop #{wid} is {why}.\n\nLink '{label}' to it anyway?"
            else:
                title = info.title
                question = f"Link '{label}' to the Workshop mod '{title}' (#{wid})?"
            if QMessageBox.question(self, "Link to Workshop", question) != QMessageBox.StandardButton.Yes:
                self.summary.setText("Not linked.")
                return
            self.ctx.manager.store.installed.link(wid, e.zomboid_folders, title)
            self.refresh()
            self.ctx.status_message("Linked. Press 'Check for updates'. The first update also records its version.")

        self.ctx.run_async(work, done, lambda exc: self.summary.setText(f"Lookup failed: {exc}"))

    # ---- actions
    def open_folder(self, key: str) -> None:
        e = self.entries.get(key)
        if e and e.folder_to_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(e.folder_to_open))

    def verify_one(self, key: str) -> None:
        e = self.entries.get(key)
        if e and (e.in_downloads or e.in_zomboid):
            self._verify([key])

    def verify_all(self) -> None:
        self._verify([k for k, e in self.entries.items() if e.in_downloads or e.in_zomboid])

    def _verify(self, keys: list[str]) -> None:
        """Check the SteamCMD download (if it exists) and the copy in the Zomboid folder (if there is one)."""
        if not keys:
            self.summary.setText("Nothing to verify: no mods found in the download folder or the Zomboid mods folder. "
                                 "Check the folders in Settings.")
            return
        dl = self.ctx.settings.download_dir
        todo = []
        for k in keys:
            e = self.entries.get(k)
            if e:
                size = self.ctx.manager.store.get_name_info(e.item_id).get("size") if e.item_id else None
                todo.append((k, e.item_id, e.in_downloads, list(e.zomboid_paths), size))

        def work(progress):
            out = []
            for key, wid, in_dl, zpaths, size in todo:
                progress(key)
                parts = []
                if in_dl:
                    parts.append(("Download", verify.verify_item(dl, wid, size)))
                if zpaths:
                    parts.append(("Zomboid", verify.verify_local_mods(zpaths, key)))
                out.append(verify.combine(key, parts) if len(parts) > 1 else
                           verify.combine(key, [("Download" if in_dl else "Zomboid", parts[0][1])]))
            return out

        ids = keys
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

    def redownload(self, key: str) -> None:
        e = self.entries.get(key)
        if not e or not e.item_id:
            return
        name = self._display_name(e)
        self.ctx.ensure_steamcmd(lambda: self.ctx.manager.redownload(
            e.item_id, "" if name == "(unnamed)" else name, install_after=e.in_zomboid))
        extra = " The new version will be copied into your Zomboid folder." if e.in_zomboid else ""
        self.ctx.status_message(f"Downloading {e.item_id} again (SteamCMD validates and repairs files).{extra}")

    def install_all(self) -> None:
        dest = self.ctx.settings.zomboid_user_dir
        todo = [e for e in self.entries.values() if e.in_downloads]
        if not todo:
            QMessageBox.information(self, "Install all", "There are no SteamCMD downloads on disk to copy.")
            return
        if QMessageBox.question(self, "Install all", f"Copy {len(todo)} downloaded mod(s) into {dest}/mods?") \
                != QMessageBox.StandardButton.Yes:
            return
        done, problems = 0, []
        for e in todo:
            try:
                install_to_zomboid(e.path, dest)
                done += 1
            except (OSError, FileNotFoundError) as exc:
                problems.append(f"{e.item_id}: {exc}")
        text = f"Copied {done} of {len(todo)} downloads to {dest}/mods."
        if problems:
            text += "\n\nCould not copy:\n" + "\n".join(problems[:15])
        QMessageBox.information(self, "Install all", text)
        self.refresh()

    def install(self, key: str) -> None:
        e = self.entries.get(key)
        if not e or not e.in_downloads:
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
        self.refresh()
