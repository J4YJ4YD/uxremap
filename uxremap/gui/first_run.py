"""The first start: which mouse should UXremap set up?

A mouse UXremap knows (matched by USB id) comes with its layout ready. Any other starts with every button it
reports, on the drawing, saved as the user's own layout; the setup screen then arranges, adds and removes.
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout)

from .. import mice as M
from ..model import SHIPPED_DEVICES, load_device, save_device, user_device_path


class FirstRunDialog(QDialog):
    def __init__(self, parent, data_dir: str, read=M.read_mice, shipped_dir: str = SHIPPED_DEVICES):
        super().__init__(parent)
        self.setWindowTitle("UXremap — which mouse?")
        self.data_dir, self.read, self.shipped_dir = data_dir, read, shipped_dir
        self.device = None
        lay = QVBoxLayout(self)
        intro = QLabel("Which mouse should UXremap set up? A mouse UXremap knows comes with its layout ready. "
                       "Any other starts with the buttons it reports; you can then arrange them, add missing ones "
                       "and remove extras in Set up the mouse…")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda *_: self.use())
        lay.addWidget(self.list, 1)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        refresh = QPushButton("Look again")
        refresh.setToolTip("Plugged a mouse in just now? Look again.")
        refresh.clicked.connect(self.fill)
        row.addWidget(refresh)
        row.addStretch(1)
        box = QDialogButtonBox()
        self.use_btn = box.addButton("Use this mouse", QDialogButtonBox.AcceptRole)
        box.addButton(QDialogButtonBox.Cancel)
        self.use_btn.clicked.connect(self.use)
        box.rejected.connect(self.reject)
        row.addWidget(box)
        lay.addLayout(row)
        self.resize(620, 380)
        self.fill()

    def fill(self):
        self.list.clear()
        found = [(m, M.known_device(m, self.shipped_dir)) for m in self.read()]
        found.sort(key=lambda mk: (mk[1] is None, mk[0].name.lower()))       # known mice first
        for m, known in found:
            tag = "layout ready" if known else "new layout from its buttons"
            item = QListWidgetItem(f"{m.name}   ({m.usb})\n    {m.summary()} — {tag}")
            item.setData(Qt.UserRole, (m, known))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
            self.note.setText("A keyboard can report a mouse of its own; if one is listed, it is not your mouse.")
        else:
            self.note.setText("No mouse found. Plug one in, then Look again.")
        self.use_btn.setEnabled(self.list.count() > 0)

    def use(self):
        item = self.list.currentItem()
        if item is None:
            return
        mouse, known = item.data(Qt.UserRole)
        if known:
            self.device = load_device(known, self.data_dir)
        else:
            dev_id = M.device_id_for(mouse)
            if os.path.exists(user_device_path(dev_id, self.data_dir)):
                self.device = load_device(dev_id, self.data_dir)    # set up before: keep that layout
            else:
                self.device = M.new_device(mouse)
                save_device(self.device, self.data_dir)
        self.accept()


def choose_device(data_dir: str, parent=None):
    """For open_session(choose=…): ask, and return the Device, or None if cancelled."""
    dlg = FirstRunDialog(parent, data_dir)
    return dlg.device if dlg.exec() == QDialog.Accepted else None
