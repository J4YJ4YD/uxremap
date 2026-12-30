"""Step 5's dialogs: make a toggle script for an app, and look at or restore a backup."""
from __future__ import annotations

import os
import shutil
import time

import yaml
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QVBoxLayout)

from ..generator import PASSTHROUGH_NAME
from . import toggles as T


class ToggleDialog(QDialog):
    """Pick an app; UXremap writes a script that brings it to the front, or opens it, and the button runs that."""

    def __init__(self, parent, seen_classes, apps=None, bin_dir: str = T.BIN_DIR, today: str = None):
        super().__init__(parent)
        self.setWindowTitle("Make a toggle script")
        self.seen = list(seen_classes)
        self.apps = apps if apps is not None else T.installed_apps()
        self.bin_dir, self.today = bin_dir, today or time.strftime("%Y-%m-%d")
        self.app, self.how, self.guessed = None, "", ""
        self.result_path = None

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Which app should this button bring to the front?"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type to search your apps")
        self.search.textChanged.connect(self._fill)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self._picked())
        lay.addWidget(self.list, 1)
        other = QPushButton("Another program…")
        other.clicked.connect(self.other_program)
        lay.addWidget(other, 0, Qt.AlignLeft)

        lay.addWidget(QLabel("Its window class (how the script finds its windows)"))
        self.cls = QLineEdit()
        self.cls.textEdited.connect(self._class_edited)
        lay.addWidget(self.cls)
        self.cls_note = QLabel("")
        self.cls_note.setWordWrap(True)
        lay.addWidget(self.cls_note)

        lay.addWidget(QLabel("When the button is pressed"))
        self.modes = QButtonGroup(self)
        for i, (key, text) in enumerate(T.MODES.items()):
            rb = QRadioButton(text)
            rb.setProperty("mode", key)
            rb.setChecked(i == 0)
            self.modes.addButton(rb)
            lay.addWidget(rb)
        self.where = QLabel("")
        self.where.setWordWrap(True)
        lay.addWidget(self.where)
        self.warn = QLabel("" if shutil.which("kdotool") else
                           "kdotool is not installed, and toggle scripts need it to find windows. Install it from your "
                           "distribution's packages or from https://github.com/jinliu/kdotool, then open this again.")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)

        box = QDialogButtonBox()
        self.make_btn = box.addButton("Make it", QDialogButtonBox.AcceptRole)
        box.addButton(QDialogButtonBox.Cancel)
        self.make_btn.clicked.connect(self.make)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(560, 640)
        self._fill("")

    @property
    def mode(self) -> str:
        b = self.modes.checkedButton()
        return b.property("mode") if b else "focus"

    def _fill(self, text):
        self.list.clear()
        t = (text or "").lower()
        for a in self.apps:
            if t and t not in a.name.lower() and t not in a.id.lower():
                continue
            item = QListWidgetItem(a.name)
            item.setToolTip(f"{a.id}\n{' '.join(a.argv)}")
            item.setData(Qt.UserRole, a)
            self.list.addItem(item)
        self._picked()

    def _picked(self):
        item = self.list.currentItem()
        if item is not None:
            self.set_app(item.data(Qt.UserRole))
        else:
            self._update()

    def set_app(self, app):
        self.app = app
        self.guessed, self.how = T.guess_class(app, self.seen)
        self.cls.setText(self.guessed)
        self._update()

    def other_program(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a program", "/usr/bin")
        if path:
            name = os.path.basename(path)
            self.set_app(T.App(id=name, name=name, argv=[path]))

    def _class_edited(self, text):
        t = text.strip()
        self.how = "seen" if t.lower() in {c.lower() for c in self.seen} else ("typed in" if t != self.guessed else self.how)
        self._update()

    def _update(self):
        ok = self.app is not None and bool(self.cls.text().strip()) and bool(shutil.which("kdotool"))
        self.make_btn.setEnabled(ok)
        if self.app is None:
            self.cls_note.setText("")
            self.where.setText("")
            return
        self.cls_note.setText({
            "seen": "✔ xremap has seen windows with this class, so the script will find them.",
            "desktop file": "From the app's own file; xremap has not seen it yet. Open the app once and click into it, "
                            "and the class will be confirmed next time.",
            "guess": "A guess from the app's name. Open the app once and click into it, then make the script again.",
            "typed in": "Typed in by you; xremap has not seen a window with this class.",
        }.get(self.how, ""))
        path = T.script_path(self.app, self.bin_dir)
        if os.path.exists(path) and T.made_by_uxremap(path):
            self.where.setText(f"{path} was made by UXremap earlier. Make it updates it to the choice above.")
        elif os.path.exists(path):
            self.where.setText(f"⚠ {path} is your own script, so Make it uses it exactly as it is: the choice above "
                               "does not apply to it. Nothing you wrote is ever replaced.")
        else:
            self.where.setText(f"The script will be saved as {path}.")

    def make(self):
        if self.app is None:
            return
        path = T.script_path(self.app, self.bin_dir)
        if not os.path.exists(path) or T.made_by_uxremap(path):   # hand-written scripts are used as they are
            text = T.script_text(self.app, self.cls.text().strip(), self.mode, self.how, self.today, path)
            try:
                T.write_script(path, text, replace_own=True)
            except OSError as e:
                QMessageBox.warning(self, "Not saved", f"The script could not be written:\n{e}")
                return
        self.result_path = path
        self.accept()


def summary(text: str) -> str:
    """'Desktop + Crysis Remastered, pass-through on' — what a config holds, in a line."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return "not readable"
    if not isinstance(data, dict):
        return "not readable"
    names, passthrough = [], False
    for e in data.get("keymap") or []:
        if isinstance(e, dict):
            if e.get("name") == PASSTHROUGH_NAME:
                passthrough = True
            else:
                names.append(str(e.get("name") or "unnamed"))
    return ", ".join(names) + (", pass-through on" if passthrough else "")


class BackupsDialog(QDialog):
    """The three kept configs, newest first, each with what it holds; one can be put back."""

    def __init__(self, parent, applier):
        super().__init__(parent)
        self.setWindowTitle("Backups")
        self.applier = applier
        self.chosen = None
        lay = QVBoxLayout(self)
        intro = QLabel("UXremap keeps the last three configs that worked. Restoring one goes through the same checks "
                       "as Save, and the config in use now becomes backup 1, so nothing is lost.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self._show())
        lay.addWidget(self.list)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.restore_btn = QPushButton("Restore this one")
        self.restore_btn.clicked.connect(self._restore)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(self.restore_btn)
        row.addWidget(close)
        lay.addLayout(row)
        self.resize(620, 560)
        leftover = applier.leftover()
        if leftover is not None:                    # a save that never finished: the config from before it comes first
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(applier.previous_path)))
            item = QListWidgetItem(f"Before the unfinished save — written {when} — {summary(leftover)} "
                                   "(the change after it was never kept)")
            item.setData(Qt.UserRole, (0, leftover))
            self.list.addItem(item)
        for n, path in applier.backups():
            with open(path, encoding="utf-8") as f:
                body = f.read()
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))
            made = "with its UXremap profiles" if applier.companion_text(n) else "written before UXremap"
            item = QListWidgetItem(f"Backup {n} — written {when} — {summary(body)} ({made})")
            item.setData(Qt.UserRole, (n, body))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.text.setPlainText("No backups yet: the first one is made by the first save.")
        self._show()

    def _show(self):
        item = self.list.currentItem()
        self.restore_btn.setEnabled(item is not None)
        if item is not None:
            self.text.setPlainText(item.data(Qt.UserRole)[1])

    def _restore(self):
        item = self.list.currentItem()
        if item is not None:
            self.chosen = item.data(Qt.UserRole)[0]
            self.accept()
