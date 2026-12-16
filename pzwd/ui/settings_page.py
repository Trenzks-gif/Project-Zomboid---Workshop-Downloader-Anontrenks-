"""Settings page."""
from __future__ import annotations

import subprocess
import sys
from dataclasses import fields, replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..config import Settings
from ..steamcmd import find_steamcmd, managed_dir


def _path_row(line: QLineEdit, on_browse) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(line, 1)
    b = QPushButton("Browse…")
    b.clicked.connect(lambda: on_browse())
    h.addWidget(b)
    return w


class SettingsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        root = QVBoxLayout(self)

        # ---- SteamCMD
        box = QGroupBox("SteamCMD")
        f = QFormLayout(box)
        self.sc_path = QLineEdit(s.steamcmd_path)
        self.sc_path.setPlaceholderText("Leave empty to auto-detect")
        f.addRow("Installation (file or folder):", _path_row(self.sc_path, self._browse_steamcmd))
        self.sc_state = QLabel("")
        self.sc_state.setWordWrap(True)
        f.addRow("Detected:", self.sc_state)
        row = QHBoxLayout()
        self.install_btn = QPushButton("Install / Repair SteamCMD")
        self.install_btn.clicked.connect(self._install)
        row.addWidget(self.install_btn)
        row.addStretch(1)
        wrap = QWidget()
        wrap.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        f.addRow("", wrap)
        self.auto_install = QCheckBox("Offer to install SteamCMD automatically when it is missing")
        self.auto_install.setChecked(s.auto_install_steamcmd)
        f.addRow("", self.auto_install)
        self.install_log = QPlainTextEdit()
        self.install_log.setObjectName("log")
        self.install_log.setReadOnly(True)
        self.install_log.setFixedHeight(90)
        f.addRow("Install output:", self.install_log)
        root.addWidget(box)

        # ---- folders
        fb = QGroupBox("Folders")
        ff = QFormLayout(fb)
        self.dl_dir = QLineEdit(s.download_dir)
        ff.addRow("Download folder:", _path_row(self.dl_dir, lambda: self._browse_dir(self.dl_dir)))
        note = QLabel("Mods are stored by SteamCMD in  <download folder>/steamapps/workshop/content/108600/<id>/")
        note.setObjectName("muted")
        ff.addRow("", note)
        self.zomboid_dir = QLineEdit(s.zomboid_user_dir)
        ff.addRow("Zomboid user folder:", _path_row(self.zomboid_dir, lambda: self._browse_dir(self.zomboid_dir)))
        self.auto_zomboid = QCheckBox("Automatically copy each finished mod into the Zomboid folder's mods folder")
        self.auto_zomboid.setChecked(s.auto_install_zomboid)
        ff.addRow("", self.auto_zomboid)
        root.addWidget(fb)

        # ---- login
        lb = QGroupBox("Steam login")
        lf = QFormLayout(lb)
        self.login_mode = QComboBox()
        self.login_mode.addItem("Anonymous (no account needed)", "anonymous")
        self.login_mode.addItem("Steam account (cached credentials)", "account")
        self.login_mode.setCurrentIndex(0 if s.login_mode == "anonymous" else 1)
        self.login_mode.currentIndexChanged.connect(self._login_changed)
        lf.addRow("Mode:", self.login_mode)
        self.username = QLineEdit(s.steam_username)
        lf.addRow("Steam username:", self.username)
        self.login_help = QLabel(
            "Anonymous works for most public Workshop items. Some items are refused anonymously; for those, use an "
            "account that owns Project Zomboid. This app never asks for or stores your password: sign in once in "
            "SteamCMD itself (button below) and SteamCMD caches the login.")
        self.login_help.setWordWrap(True)
        self.login_help.setObjectName("muted")
        lf.addRow("", self.login_help)
        self.signin_btn = QPushButton("Open SteamCMD to sign in…")
        self.signin_btn.clicked.connect(self._sign_in)
        lf.addRow("", self.signin_btn)
        root.addWidget(lb)

        # ---- downloads
        db = QGroupBox("Downloads & logging")
        df = QFormLayout(db)
        self.conc = QSpinBox()
        self.conc.setRange(1, 4)
        self.conc.setValue(s.concurrency)
        df.addRow("Simultaneous downloads:", self.conc)
        cn = QLabel("1 is the most reliable. Values above 1 run several SteamCMD processes against the same folder, "
                    "which SteamCMD is not designed for; if you see random failures, set this back to 1.")
        cn.setWordWrap(True)
        cn.setObjectName("muted")
        df.addRow("", cn)
        self.retries = QSpinBox()
        self.retries.setRange(0, 10)
        self.retries.setValue(s.auto_retries)
        df.addRow("Automatic retries (network errors):", self.retries)
        self.stall = QSpinBox()
        self.stall.setRange(30, 3600)
        self.stall.setSuffix(" s")
        self.stall.setValue(s.stall_timeout)
        df.addRow("Stop a stuck download after:", self.stall)
        self.validate = QCheckBox("Validate files after download (passes 'validate' to SteamCMD; recommended)")
        self.validate.setChecked(s.validate)
        df.addRow("", self.validate)
        self.log_file = QCheckBox("Write SteamCMD output to log files (failed downloads are always logged)")
        self.log_file.setChecked(s.log_to_file)
        df.addRow("", self.log_file)
        root.addWidget(db)

        save_row = QHBoxLayout()
        self.save_btn = QPushButton("Save settings")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self.save)
        save_row.addStretch(1)
        save_row.addWidget(self.save_btn)
        root.addLayout(save_row)
        root.addStretch(1)

        ctx.install_message.connect(self._install_msg, Qt.ConnectionType.QueuedConnection)
        ctx.install_state.connect(self._install_state, Qt.ConnectionType.QueuedConnection)
        self._login_changed()
        self.refresh_detected()

    # ---- helpers
    def refresh_detected(self) -> None:
        # Use a throwaway copy so unsaved form edits never change the live settings.
        exe = find_steamcmd(self._collect(replace(self.ctx.settings)))
        self.sc_state.setText(f"Found: {exe}" if exe else
                              f"Not found. 'Install / Repair' will set it up in {managed_dir()}")

    def _browse_steamcmd(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select the steamcmd executable")
        if path:
            self.sc_path.setText(path)
            self.refresh_detected()

    def _browse_dir(self, line: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose folder", line.text())
        if d:
            line.setText(d)

    def _login_changed(self) -> None:
        account = self.login_mode.currentData() == "account"
        self.username.setEnabled(account)
        self.signin_btn.setEnabled(account)

    def _install(self) -> None:
        self.install_log.clear()
        self.ctx.install_steamcmd_async(self.refresh_detected)

    def _install_msg(self, text: str) -> None:
        self.install_log.appendPlainText(text)

    def _install_state(self, running: bool) -> None:
        self.install_btn.setEnabled(not running)

    def _sign_in(self) -> None:
        exe = find_steamcmd(self.ctx.settings)
        user = self.username.text().strip()
        if not exe or not user:
            QMessageBox.information(self, "Sign in", "Set a Steam username and make sure SteamCMD is installed first.")
            return
        if sys.platform == "win32":
            subprocess.Popen([str(exe), "+login", user], creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            QMessageBox.information(
                self, "Sign in",
                f"Run this in a terminal, enter your password / Steam Guard code once, then type 'quit':\n\n"
                f"\"{exe}\" +login {user}")

    def _collect(self, s) -> "Settings":
        """Copy the form's current values into `s` and return it."""
        s.steamcmd_path = self.sc_path.text().strip()
        s.download_dir = self.dl_dir.text().strip() or s.download_dir
        s.zomboid_user_dir = self.zomboid_dir.text().strip() or s.zomboid_user_dir
        s.auto_install_steamcmd = self.auto_install.isChecked()
        s.auto_install_zomboid = self.auto_zomboid.isChecked()
        s.login_mode = self.login_mode.currentData()
        s.steam_username = self.username.text().strip()
        s.concurrency = self.conc.value()
        s.auto_retries = self.retries.value()
        s.stall_timeout = self.stall.value()
        s.validate = self.validate.isChecked()
        s.log_to_file = self.log_file.isChecked()
        return s.clamp()

    def save(self) -> None:
        new = self._collect(replace(self.ctx.settings))
        if new.login_mode == "account" and not new.steam_username:
            QMessageBox.warning(self, "Steam username missing",
                                "Account login needs a username. Enter it, or switch back to Anonymous.")
            return
        try:
            new.save()
            # apply in place: the engine and other pages hold a reference to this same object
            for f in fields(new):
                setattr(self.ctx.settings, f.name, getattr(new, f.name))
        except OSError as e:
            QMessageBox.critical(self, "Could not save settings", str(e))
            return
        self.refresh_detected()
        self.ctx.status_message("Settings saved. They apply to downloads that start from now on.")
