"""The mouse setup screen: drag each button to its place, add the ones that are missing, learn what they send.

It edits a copy of the device. Save writes the user's own copy (~/.config/uxremap/devices/<id>/), which wins
over the one shipped with UXremap. xremap and its config are not touched here; the profiles follow the
buttons when the main window takes the result.
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ..model import DEFAULT_DATA_DIR, Control, Device, canonical_signal, save_device, shipped_device_path
from . import learn as L
from .capture import CODE_TO_NAME, pretty
from .mouse_view import MouseView

PICTURES = "Images (*.png *.jpg *.jpeg *.webp *.svg)"
KNOWN_SIGNALS = set(L.MOUSE_SIGNALS) | set(L.BTN_NAMES.values()) | set(CODE_TO_NAME.values())


class SetupDialog(QDialog):
    def __init__(self, device: Device, profiles, parent=None, data_dir: str = DEFAULT_DATA_DIR,
                 passthrough_live: bool = False):
        super().__init__(parent)
        self.setWindowTitle(f"Mouse setup — {device.name}")
        self.original = device
        self.device = device.copy()
        self.profiles = profiles
        self.desktop = next((p for p in profiles if p.kind == "desktop"), None)
        self.data_dir = data_dir
        self.passthrough_live = passthrough_live
        self.saved = None               # the device as written, after Save
        self.current = None
        self._build()
        self._fill()

    # ------------------------------------------------------------------ layout
    def _build(self):
        outer = QVBoxLayout(self)
        intro = QLabel("Drag each dot onto its button. Each label shows what the button sends and what it does on "
                       "the desktop today, so you can tell them apart. Add a button that is missing; Learn listens "
                       "for a real press. Saved for UXremap only: xremap is not touched.")
        intro.setWordWrap(True)
        outer.addWidget(intro)
        row = QHBoxLayout()
        outer.addLayout(row, 1)

        self.view = MouseView(self.device, editable=True)
        self.view.labeler = self.chip_text
        self.view.selected.connect(self.select)
        self.view.moved.connect(lambda _id: self._touched())
        self.view.placed.connect(self._placed)
        row.addWidget(self.view, 1)

        side = QVBoxLayout()
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda it, _p: self.select(it.data(Qt.UserRole) if it else None))
        side.addWidget(self.list, 1)
        side.addWidget(QLabel("Name"))
        self.name = QLineEdit()
        self.name.editingFinished.connect(self._renamed)
        side.addWidget(self.name)
        self.sends = QLabel("")
        self.sends.setWordWrap(True)
        side.addWidget(self.sends)
        sig_row = QHBoxLayout()
        self.btn_learn = QPushButton("Learn")
        self.btn_learn.setToolTip("Press the real button so UXremap hears what it sends.")
        self.btn_learn.clicked.connect(lambda: self.learn(self.control(self.current)))
        self.btn_choose = QPushButton("Choose…")
        self.btn_choose.setToolTip("Pick what it sends from a list, when a press cannot be heard.")
        self.btn_choose.clicked.connect(lambda: self.choose(self.control(self.current)))
        sig_row.addWidget(self.btn_learn)
        sig_row.addWidget(self.btn_choose)
        side.addLayout(sig_row)
        self.btn_remove = QPushButton("Remove this button")
        self.btn_remove.clicked.connect(self.remove)
        side.addWidget(self.btn_remove)
        self.btn_add = QPushButton("Add a button…")
        self.btn_add.clicked.connect(self.start_add)
        side.addWidget(self.btn_add)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        side.addWidget(self.hint)
        panel = QWidget()
        panel.setLayout(side)
        panel.setFixedWidth(260)
        row.addWidget(panel)

        bottom = QHBoxLayout()
        self.btn_picture = QPushButton("Choose picture…")
        self.btn_picture.clicked.connect(self.choose_picture)
        self.btn_drawing = QPushButton("Use the drawing")
        self.btn_drawing.clicked.connect(self.use_drawing)
        self.btn_reset = QPushButton("Start over from UXremap's layout")
        self.btn_reset.clicked.connect(self.reset)
        if not os.path.exists(shipped_device_path(self.device.id)):     # a mouse UXremap does not ship a layout for
            self.btn_reset.setEnabled(False)
            self.btn_reset.setToolTip("UXremap has no ready-made layout for this mouse.")
        for b in (self.btn_picture, self.btn_drawing, self.btn_reset):
            bottom.addWidget(b)
        bottom.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("Save layout")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self.save)
        bottom.addWidget(self.btn_cancel)
        bottom.addWidget(self.btn_save)
        outer.addLayout(bottom)
        self.resize(1120, 720)

    # ------------------------------------------------------------------ what a button shows
    def desktop_action(self, c):
        act = self.desktop.assignments.get(c.signal) if self.desktop and c.signal else None
        return pretty(act) if act is not None else ""

    def chip_text(self, c):
        if not c.signal:
            return c.name, "not learned"
        does = self.desktop_action(c)
        return c.name, f"{L.short(c.signal)} · {does}" if does else L.short(c.signal)

    def uses(self, signal):
        return [p.name for p in self.profiles if signal in p.assignments]

    def control(self, cid):
        return next((c for c in self.device.controls if c.id == cid), None)

    def _fill(self):
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.device.controls:
            item = QListWidgetItem(f"{c.name}   {L.short(c.signal) if c.signal else '?'}")
            item.setData(Qt.UserRole, c.id)
            self.list.addItem(item)
            if c.id == self.current:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self.view.set_device(self.device)
        self.select(self.current)
        self.btn_drawing.setEnabled(bool(self.device.picture))

    def select(self, cid):
        self.current = cid
        self.view.select(cid)
        c = self.control(cid)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == cid and self.list.currentRow() != i:
                self.list.blockSignals(True)
                self.list.setCurrentRow(i)
                self.list.blockSignals(False)
        for w in (self.name, self.btn_learn, self.btn_choose, self.btn_remove):
            w.setEnabled(c is not None)
        if c is None:
            self.name.setText("")
            self.sends.setText("Select a button in the picture or the list.")
            return
        self.name.setText(c.name)
        lines = [f"Sends {c.signal} ({L.describe(c.signal)})." if c.signal else "Not learned yet."]
        does = self.desktop_action(c)
        if does:
            lines.append(f"On the desktop it runs: {does}.")
        if c.core:
            lines.append("A click or the wheel: it can be moved and renamed, not removed or relearned.")
        elif does and not self.passthrough_live:
            lines.append("Learn cannot hear this one yet: xremap turns the press into the desktop action first. "
                         "Place it by what it does.")
        self.sends.setText(" ".join(lines))
        self.btn_learn.setEnabled(not c.core)
        self.btn_choose.setEnabled(not c.core)
        self.btn_remove.setEnabled(not c.core)

    def _touched(self):
        self.hint.setText("Moved. Save layout keeps it.")

    # ------------------------------------------------------------------ naming and signals
    def _renamed(self):
        c = self.control(self.current)
        if c is not None and self.name.text().strip() and self.name.text().strip() != c.name:
            c.name = self.name.text().strip()
            self._fill()

    def ask_learn(self, c, warning):
        """Returns the signal heard, or None. Tests replace this."""
        dlg = L.LearnDialog(self, c.name, nodes=L.default_nodes(self.device.usb), warning=warning)
        return dlg.signal if dlg.exec() == QDialog.Accepted else None

    def ask_choose(self, c):
        current = L.MOUSE_SIGNALS.index(c.signal) if c.signal in L.MOUSE_SIGNALS else 0
        items = [f"{s}  ({L.describe(s)})" for s in L.MOUSE_SIGNALS]
        text, ok = QInputDialog.getItem(self, "What does it send?",
                                        f"Choose what “{c.name}” sends (the mouse's own software decides this):",
                                        items, current, True)
        return text.split()[0] if ok and text.strip() else None

    def ask_yes(self, title, text):
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    def learn(self, c):
        if c is None or c.core:
            return False
        warning = ""
        if self.desktop_action(c) and not self.passthrough_live:
            warning = ("This button runs a desktop action, so pressing it will do that and UXremap will not hear it. "
                       "Esc, then place it by dragging, or use Choose….")
        s = self.ask_learn(c, warning)
        return self.set_signal(c, s) if s else False

    def choose(self, c):
        if c is None or c.core:
            return False
        s = self.ask_choose(c)
        if not s:
            return False
        if canonical_signal(s) not in KNOWN_SIGNALS:       # the list is editable: a typo must not become a signal
            self.hint.setText(f"“{s}” is not a signal xremap knows. Pick one from the list.")
            return False
        return self.set_signal(c, s)

    def set_signal(self, c, signal):
        """Give a button the signal it really sends. If another button already has it, they trade places."""
        signal = canonical_signal(signal)
        if signal == c.signal:
            self.hint.setText(f"Yes: “{c.name}” sends {signal}.")
            return True
        other = next((o for o in self.device.controls if o.signal == signal and o is not c), None)
        if other is not None:
            if other.core:
                QMessageBox.information(self, "Already on the picture",
                                        f"{signal} is “{other.name}”, which is already on the picture.")
                return False
            if not c.signal:                     # a new spot for a button that was already there
                if not self.ask_yes("Already on the picture",
                                    f"That press is “{other.name}” ({signal}). Move it to this spot?"):
                    return False
                other.x, other.y = c.x, c.y
                self.device.controls.remove(c)
                self.current = other.id
            else:
                if not self.ask_yes("Swap them?",
                                    f"That press is {signal}, shown on “{other.name}”. "
                                    f"Swap the places of “{c.name}” and “{other.name}”?"):
                    return False
                self.trade_places(c, other)
                self.current = other.id
            self._fill()
            self.hint.setText("Swapped. Save layout keeps it.")
            return True
        before = c.signal
        c.signal = signal
        if not c.name.strip() or c.name == "New button":
            c.name = L.describe(signal).capitalize()
        used = self.uses(before) if before else []
        self.hint.setText(f"“{c.name}” sends {signal}." +
                          (f" Its settings in {', '.join(used)} move with it." if used else ""))
        self._fill()
        return True

    def trade_places(self, a, b):
        """Two buttons swap everything that says where they are: spot, stack, place name and list order.
        What each one sends stays with it, so no profile changes."""
        a.x, b.x = b.x, a.x
        a.y, b.y = b.y, a.y
        a.group, b.group = b.group, a.group
        a.name, b.name = b.name, a.name
        ctl = self.device.controls
        i, j = ctl.index(a), ctl.index(b)
        ctl[i], ctl[j] = b, a

    # ------------------------------------------------------------------ add and remove
    def start_add(self):
        self.view.placing = True
        self.view.update()
        self.hint.setText("Click the spot on the picture where the new button is.")

    def _placed(self, fx, fy):
        taken = {c.id for c in self.device.controls}
        n = 1
        while f"button{n}" in taken:
            n += 1
        c = Control(id=f"button{n}", name="New button", signal="", x=fx, y=fy)
        self.device.controls.append(c)
        self.current = c.id
        self._fill()
        ok = self.learn(c)
        if not ok and c in self.device.controls and not c.signal:
            if self.ask_yes("Not learned", "Nothing was learned.\n\nIf UXremap heard nothing at all, the mouse may be "
                            "using that button by itself (many mice switch sensitivity with it). Give it a spare "
                            "signal such as F19 first, in Piper (a settings app for gaming mice) or the mouse maker's "
                            "own software, then add it again.\n\n"
                            "Choose what it sends from a list instead?"):
                ok = self.choose(c)
        if c in self.device.controls and not c.signal:
            self.device.controls.remove(c)       # a button nobody can name is not kept
            self.current = None
            self.hint.setText("No button added.")
            self._fill()

    def remove(self):
        c = self.control(self.current)
        if c is None or c.core:
            return
        used = self.uses(c.signal)
        text = f"Remove “{c.name}” from the picture?"
        if used:
            text += f"\n\nIts settings in {', '.join(used)} are removed with it."
        if not self.ask_yes("Remove button", text):
            return
        self.device.controls.remove(c)
        self.current = None
        self._fill()

    # ------------------------------------------------------------------ picture
    def choose_picture(self):
        path, _ = QFileDialog.getOpenFileName(self, "A picture of your mouse", os.path.expanduser("~"), PICTURES)
        if path:
            self.set_picture(path)

    def set_picture(self, path):
        self.device.folder, self.device.picture = os.path.dirname(os.path.abspath(path)), os.path.basename(path)
        self._fill()
        self.hint.setText("New picture: drag each dot onto its button.")

    def use_drawing(self):
        self.device.picture = ""
        self._fill()

    def reset(self):
        if not self.ask_yes("Start over", "Go back to the layout that comes with UXremap? "
                            "Buttons you added are dropped when you save."):
            return
        shipped = Device.load(shipped_device_path(self.device.id))
        self.device = shipped
        self.current = None
        self._fill()

    # ------------------------------------------------------------------ save
    def save(self):
        self._renamed()
        bad = self.device.problems()
        if bad:
            QMessageBox.warning(self, "Cannot save yet", "\n".join(bad))
            return
        self.device.provisional = False
        save_device(self.device, self.data_dir)
        self.saved = self.device
        self.accept()
