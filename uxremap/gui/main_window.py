"""The main window: profiles on the left, the mouse in the middle, the selected control on the right."""
from __future__ import annotations

import json
import os
import re
import subprocess

import yaml

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from ..applier import REJECTED, RESTORE_FAILED, SAVED, UNCHANGED
from ..data_version import NewerData
from ..dropin import is_ours
from ..model import Action, Profile, Target, apply_device_change, canonical_signal
from . import windows as W
from .capture import CODE_TO_NAME, KeyListener, name_from_scancode, pretty
from .extras import BackupsDialog, ToggleDialog
from .learn import RawListener, default_nodes, short
from .mouse_view import MouseView
from .polish import Pulse, install_tooltip_wrapping
from ..service_setup import made_by_uxremap, remove_service
from ..setup_state import SetupState, dropin_path
from ..sharing import Sharing
from .setup_dialog import SetupDialog

QT_KEY_FALLBACK = {Qt.Key_Space: "KEY_SPACE", Qt.Key_Return: "KEY_ENTER", Qt.Key_Enter: "KEY_KPENTER",
                   Qt.Key_Tab: "KEY_TAB", Qt.Key_Backspace: "KEY_BACKSPACE", Qt.Key_Escape: "KEY_ESC",
                   Qt.Key_Shift: "KEY_LEFTSHIFT", Qt.Key_Control: "KEY_LEFTCTRL", Qt.Key_Alt: "KEY_LEFTALT",
                   Qt.Key_Meta: "KEY_LEFTMETA", Qt.Key_Up: "KEY_UP", Qt.Key_Down: "KEY_DOWN",
                   Qt.Key_Left: "KEY_LEFT", Qt.Key_Right: "KEY_RIGHT"}


_RX_META = set("\\.+*?()|[]{}^$#&-~")


SHARED_CLASSES = W.SHARED_CLASSES     # classes many games share: a game is picked by its title instead
SAVE_ERRORS = (OSError, subprocess.SubprocessError, yaml.YAMLError, ValueError)


def title_pattern(title: str) -> str:
    """A window title as an exact xremap regex: '/^Halo: Campaign Evolved$/'. Escapes only what is special to
    both Rust's regex (xremap) and Python's (the seen light), so it stays readable."""
    return "/^" + "".join("\\" + ch if ch in _RX_META else ch for ch in title) + "$/"


def split_targets(text: str) -> list:
    """The window field's text as a list of values. Commas separate values, but a comma inside a /.../
    pattern belongs to it: a picked title such as 'Halo: Reach, Remastered' stays one value."""
    out, pending = [], None
    for part in text.split(","):
        if pending is not None:
            pending += "," + part
            if pending.strip().endswith("/"):
                out.append(pending.strip())
                pending = None
            continue
        value = part.strip()
        if value.startswith("/") and not (len(value) >= 2 and value.endswith("/")):
            pending = part
        elif value:
            out.append(value)
    if pending is not None and pending.strip():
        out.append(pending.strip())
    return out


def key_name(event):
    """The xremap name of a key event: from the hardware scan code, else from Qt's own key."""
    name = name_from_scancode(event.nativeScanCode())
    if name:
        return name
    k = event.key()
    if k in QT_KEY_FALLBACK:
        return QT_KEY_FALLBACK[k]
    if Qt.Key_A <= k <= Qt.Key_Z:
        return "KEY_" + chr(k)
    if Qt.Key_0 <= k <= Qt.Key_9:
        return "KEY_" + chr(k)
    if Qt.Key_F1 <= k <= Qt.Key_F24:
        return f"KEY_F{k - Qt.Key_F1 + 1}"
    return None


class KeepDialog(QDialog):
    """'Keep these changes?' A change to a click or the wheel reverts by itself unless Keep is pressed."""

    def __init__(self, parent, seconds: int = 15):
        super().__init__(parent)
        self.setWindowTitle("Keep these changes?")
        self.left = seconds
        self.label = QLabel()
        box = QDialogButtonBox()
        keep = box.addButton("Keep", QDialogButtonBox.AcceptRole)
        revert = box.addButton("Revert now", QDialogButtonBox.RejectRole)
        revert.setDefault(True)
        keep.clicked.connect(self.accept)
        revert.clicked.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.label)
        lay.addWidget(box)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._show()

    def _show(self):
        self.label.setText("A click or the wheel now does something different in a game profile.\n"
                           f"Check that the mouse still works. Reverting in {self.left} s unless you press Keep.")

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self.reject()
        else:
            self._show()


class MainWindow(QMainWindow):
    def __init__(self, session):
        super().__init__()
        self.s = session
        self.dirty = False
        self.listener = None            # a KeyListener while waiting for a key
        self.control_id = None
        self.windows = []
        self.setWindowTitle("UXremap" + (" — sandbox" if session.sandbox else " — practice mode" if session.practice else ""))
        session.project.ensure_defaults(session.device)
        self.tester = None              # the button listener while the window is in front (live highlight)
        install_tooltip_wrapping(QApplication.instance())
        self.stopped = False
        self.just_saved = False         # Save reads "Saved!" from a successful Save until the next change
        self.s.read_theirs()
        self._build()
        self.mouse.set_claims(self.s.claims())
        self._fill_profiles(select_id="desktop")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_live)
        self.timer.start(2000)
        self.refresh_live()
        self._startup_status()

    def say(self, text: str):
        """The status line: results and hints, where the eye already is. Never a pop-up."""
        self.status.setText(text)

    def _startup_status(self):
        said = [self.s.read_only] if self.s.read_only else []
        if self.s.theirs:
            n = sum(t.rule_count for t in self.s.theirs)
            said.append(f"Your own config is loaded first: {n} rule{'s' if n != 1 else ''}, untouched.")
        if self.s.theirs_problem:
            said.append(f"Your own config could not be read: {self.s.theirs_problem}")
        if self.s.applier.leftover() is not None:
            said.append("An earlier save did not finish (UXremap closed before the change was kept), so xremap may "
                        "be running a change you never kept. Backups… can put back the config from before it.")
        if self.s.hand_edited:
            said.append("The config was edited by hand since UXremap last saved it; Save will replace it "
                        "with UXremap's version.")
        elif self.dirty and self._only_the_writing_differs():
            said.append("This version of UXremap writes your config a little differently, for the same "
                        "profiles. Nothing changes until you press Save.")
        said += self.s.notes
        self.say(" ".join(said))

    def _only_the_writing_differs(self) -> bool:
        """The profiles are as saved, yet the config would come out different: a newer UXremap's wording."""
        saved = self.s._profiles_text()
        try:
            return saved is not None and json.loads(saved) == self.s.project.to_dict() and \
                self.s.config_text() != (self.s.applier.current_text() or "")
        except ValueError:
            return False

    # ------------------------------------------------------------------ layout
    def _build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        if self.s.practice:
            banner = QLabel(f"Sandbox ({os.path.dirname(self.s.data_dir)}): a pretend machine with its own data, "
                            "services and xremap config. Nothing of your real setup is read or changed."
                            if self.s.sandbox else
                            "Practice mode: Save writes a scratch copy. Your real xremap config is not changed.")
            banner.setWordWrap(True)
            banner.setStyleSheet("padding:6px; background: palette(alternate-base); border: 1px solid palette(mid);")
            outer.addWidget(banner)
        row = QHBoxLayout()
        outer.addLayout(row, 1)

        left = QVBoxLayout()
        left.addWidget(QLabel("Profiles"))
        self.list = QListWidget()
        self.list.setFixedWidth(210)
        self.list.currentItemChanged.connect(self._profile_changed)
        self.list.itemChanged.connect(self._item_changed)
        left.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        for text, slot in (("New", self.new_profile), ("Duplicate", self.duplicate_profile), ("Delete", self.delete_profile)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
            setattr(self, f"btn_{text.lower()}", b)
        left.addLayout(buttons)
        self.target_box = QFrame()
        t = QVBoxLayout(self.target_box)
        t.setContentsMargins(0, 8, 0, 0)
        t.addWidget(QLabel("Game window"))
        self.match = QComboBox()
        self.match.addItems(["Match the window class", "Match the window title"])
        self.match.currentIndexChanged.connect(self._target_edited)
        t.addWidget(self.match)
        self.target = QLineEdit()
        self.target.setPlaceholderText("Pick the game's window below")
        self.target.setToolTip("The game's window class: the name your desktop gives its windows, often the "
                               "program's name in small letters (or match its title instead). Pick window fills it "
                               "in; the profile then switches on. Several values: separate them with commas.")
        self.target.editingFinished.connect(self._target_edited)
        t.addWidget(self.target)
        pick_row = QHBoxLayout()
        self.pick = QPushButton("Pick window")
        self.pick.setToolTip("Choose from the windows xremap has seen. Start the game and click into it first.")
        self.pick.clicked.connect(self.pick_window)
        pick_row.addWidget(self.pick)
        self.browse = QPushButton("Browse…")
        self.browse.setToolTip("Choose the game's .exe. Its name, in small letters, is usually the window class under "
                               "Proton; the light below says whether xremap has really seen it.")
        self.browse.clicked.connect(self.browse_exe)
        pick_row.addWidget(self.browse)
        t.addLayout(pick_row)
        self.seen = QLabel()
        t.addWidget(self.seen)
        self.off_hint = QLabel("Off: tick it in the list to use it.")
        self.off_hint.setWordWrap(True)
        t.addWidget(self.off_hint)
        left.addWidget(self.target_box)
        row.addLayout(left)

        self.mouse = MouseView(self.s.device)
        self.mouse.selected.connect(self.select_control)
        self.mouse.assign_requested.connect(self.start_assign)
        row.addWidget(self.mouse, 1)

        right = QVBoxLayout()
        self.ctl_name = QLabel("Select a button")
        f = self.ctl_name.font()
        f.setBold(True)
        self.ctl_name.setFont(f)
        right.addWidget(self.ctl_name)
        self.ctl_sends = QLabel("")
        self.ctl_sends.setWordWrap(True)
        right.addWidget(self.ctl_sends)
        self.btn_assign = QPushButton("Assign")
        self.btn_assign.clicked.connect(lambda: self.start_assign(self.control_id))
        right.addWidget(self.btn_assign)
        self.btn_key = QPushButton("Choose a key…")
        self.btn_key.setToolTip("Pick a key from the list, for keys that are hard to press (media keys, F13–F24 …).")
        self.btn_key.clicked.connect(self.choose_key)
        right.addWidget(self.btn_key)
        self.btn_script = QPushButton("Run a script…")
        self.btn_script.clicked.connect(self.choose_script)
        right.addWidget(self.btn_script)
        self.btn_toggle = QPushButton("Bring an app forward…")
        self.btn_toggle.setToolTip("Make a toggle script for a button: it brings the "
                                   "app to the front, or opens it if it is not running.")
        self.btn_toggle.clicked.connect(self.make_toggle)
        right.addWidget(self.btn_toggle)
        self.btn_clear = QPushButton("Use desktop action")
        self.btn_clear.clicked.connect(self.clear_assignment)
        right.addWidget(self.btn_clear)
        self.ctl_note = QLabel("")
        self.ctl_note.setWordWrap(True)
        right.addWidget(self.ctl_note)
        right.addStretch(1)
        self.btn_setup = QPushButton("Set up the mouse…")
        self.btn_setup.setToolTip("Arrange the buttons on the picture, add missing ones, learn what they send.")
        self.btn_setup.clicked.connect(self.setup_mouse)
        right.addWidget(self.btn_setup)
        panel = QWidget()
        panel.setLayout(right)
        panel.setFixedWidth(210)
        row.addWidget(panel)

        bottom = QHBoxLayout()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bottom.addWidget(self.status, 1)
        self.live = QLabel("")
        self.live.setToolTip("The profile xremap is using right now, from the window it last reported.")
        bottom.addWidget(self.live)
        self.btn_stop = QPushButton("Stop using UXremap…")
        self.btn_stop.clicked.connect(self.stop_using)
        bottom.addWidget(self.btn_stop)
        self.btn_backups = QPushButton("Backups…")
        self.btn_backups.setToolTip("Put back one of the last three configs that worked.")
        self.btn_backups.clicked.connect(self.show_backups)
        bottom.addWidget(self.btn_backups)
        self.chk_pass = QCheckBox("Pass-through")
        self.chk_pass.setToolTip("While a UXremap window is in front, the mouse buttons send themselves instead of their "
                                 "desktop actions, so pressing one here never opens an app and Learn can hear every "
                                 "button. Other windows are not affected. Clicks and the wheel are always left alone.")
        self.chk_pass.setChecked(self.s.passthrough)
        self.chk_pass.toggled.connect(self._passthrough_toggled)
        bottom.addWidget(self.chk_pass)
        self.btn_save = QPushButton("Save")
        self.btn_save.clicked.connect(self.save)
        bottom.addWidget(self.btn_save)
        self.pulse = Pulse(self.btn_save)
        widths = []
        for text in ("Save", "Save *", "Saved!"):           # wide enough for each, so the bar never jumps
            self.btn_save.setText(text)
            widths.append(self.btn_save.sizeHint().width())
        self.btn_save.setMinimumWidth(max(widths))
        self._show_dirty()
        self._stop_state()
        if self.s.read_only:
            for b in (self.btn_backups, self.btn_setup):
                b.setEnabled(False)
                b.setToolTip(self.s.read_only)
        outer.addLayout(bottom)
        self.setCentralWidget(root)
        self.resize(1140, 660)

    # ------------------------------------------------------------------ profiles
    @property
    def profile(self):
        item = self.list.currentItem()
        pid = item.data(Qt.UserRole) if item else "desktop"
        return next((p for p in self.s.project.profiles if p.id == pid), self.s.project.desktop)

    def _fill_profiles(self, select_id=None):
        select_id = select_id or self.profile.id
        self.list.blockSignals(True)
        self.list.clear()
        defaults = [self.s.project.defaults] if self.s.project.defaults else []
        for p in [self.s.project.desktop] + defaults + self.s.project.games:
            item = QListWidgetItem(p.name)
            item.setData(Qt.UserRole, p.id)
            if p.kind == "game":
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
                item.setCheckState(Qt.Checked if p.enabled else Qt.Unchecked)
                item.setToolTip("On: used whenever its game window is in front. Double-click to rename." if p.enabled else
                                "Off: xremap does not use this profile. Tick it to switch it on.")
                if not p.enabled:
                    f = item.font()
                    f.setItalic(True)
                    item.setFont(f)
                    item.setForeground(self.palette().placeholderText())
            elif p.kind == "defaults":
                item.setToolTip("What every new game profile starts with, and what Use default key puts back. "
                                "Never used by xremap itself.")
                f = item.font()
                f.setItalic(True)
                item.setFont(f)
            else:
                item.setToolTip("The fallback: used whenever no game with a profile has focus. Cannot be deleted.")
            self.list.addItem(item)
            if p.id == select_id:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if self.list.currentItem() is None:
            self.list.setCurrentRow(0)
        self._profile_changed()

    def _profile_changed(self, *_):
        p = self.profile
        game = p.kind == "game"
        self.target_box.setVisible(game)
        self.off_hint.setVisible(game and not p.enabled)
        self.btn_duplicate.setEnabled(True)
        self.btn_delete.setEnabled(game)
        if game:
            self.match.blockSignals(True)
            self.match.setCurrentIndex(1 if (p.target and p.target.match == "title") else 0)
            self.match.blockSignals(False)
            self.target.setText(", ".join(p.target.values) if p.target else "")
        locked = [c.id for c in self.s.device.controls if c.core and not game]   # clicks and wheel: game profiles only
        self.mouse.show_profile(p, self.s.project.desktop, locked)
        self.select_control(self.control_id)
        self._update_seen()

    def _item_changed(self, item):
        p = next((x for x in self.s.project.profiles if x.id == item.data(Qt.UserRole)), None)
        if p is None or p.kind != "game":
            return
        enabled, name = item.checkState() == Qt.Checked, item.text().strip() or p.name
        if enabled != p.enabled or name != p.name:
            p.enabled, p.name = enabled, name
            self._changed()

    def _new_id(self, name):
        taken = {p.id for p in self.s.project.profiles}
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "profile"
        pid, n = base, 2
        while pid in taken:
            pid, n = f"{base}-{n}", n + 1
        return pid

    def new_profile(self):
        name, ok = QInputDialog.getText(self, "New profile", "Name of the game:")
        if ok and name.strip():
            self.add_profile(name.strip())

    def add_profile(self, name, assignments=None, target=None, enabled=False):
        if assignments is None and self.s.project.defaults is not None:     # a new game starts from the defaults
            assignments = {s: Action.from_dict(a.to_dict()) for s, a in self.s.project.defaults.assignments.items()}
        p = Profile(id=self._new_id(name), name=name, kind="game", enabled=enabled, target=target,
                    assignments=dict(assignments or {}))
        defaults = [self.s.project.defaults] if self.s.project.defaults else []
        self.s.project.profiles = self.s.project.games + [p] + [self.s.project.desktop] + defaults
        self._changed()
        self._fill_profiles(select_id=p.id)
        return p

    def duplicate_profile(self):
        src = self.profile
        copy = {s: Action.from_dict(a.to_dict()) for s, a in src.assignments.items()
                if s not in self.s.device.core_signals() or src.kind == "game"}
        self.add_profile(f"{src.name} copy", assignments=copy,
                         target=Target(src.target.match, list(src.target.values)) if src.target else None)

    def delete_profile(self):
        p = self.profile
        if p.kind != "game":
            return
        if QMessageBox.question(self, "Delete profile", f"Delete the profile “{p.name}”?") != QMessageBox.Yes:
            return
        self.s.project.profiles = [x for x in self.s.project.profiles if x.id != p.id]
        self._changed()
        self._fill_profiles(select_id="desktop")

    # ------------------------------------------------------------------ the game's window
    def _target_edited(self, *_):
        p = self.profile
        if p.kind != "game":
            return
        values = split_targets(self.target.text())
        kind = "title" if self.match.currentIndex() == 1 else "class"
        new = Target(kind, values) if values else None
        if (new.to_dict() if new else None) != (p.target.to_dict() if p.target else None):
            switch_on = p.target is None and new is not None and not p.enabled
            p.target = new
            if switch_on:                                     # a profile with a window to match is meant to be used
                p.enabled = True
                self._fill_profiles(select_id=p.id)
            self._changed()
            if switch_on:
                self.say(f"{p.name} is switched on: it is used whenever that window is in front.")
        self._update_seen()

    def pick_window(self):
        recent = [(cap, cls) for cap, cls in W.distinct_recent(self.windows) if cls != "uxremap"]
        if not recent:
            QMessageBox.information(self, "Pick window", "xremap has not reported any window yet. "
                                    "Start the game, click into it, then come back and try again.")
            return
        menu = QMenu(self)
        for cap, cls in recent:
            label = f"{cls}   —   {cap[:50]}" if cap else cls
            act = menu.addAction(label)
            act.setData((cap, cls))
        chosen = menu.exec(self.pick.mapToGlobal(self.pick.rect().bottomLeft()))
        if chosen is None:
            return
        cap, cls = chosen.data()
        if cls in SHARED_CLASSES and cap:
            self.match.setCurrentIndex(1)                    # a class many games share: match this game's title instead
            self.target.setText(title_pattern(cap))           # the whole title, so a browser tab about the game never matches
        else:
            self.match.setCurrentIndex(0)
            self.target.setText(cls)
        self._target_edited()

    def browse_exe(self):
        start = next((d for d in (os.path.expanduser("~/.local/share/Steam/steamapps/common"),
                                  os.path.expanduser("~/Games/Heroic"), os.path.expanduser("~/Games"))
                      if os.path.isdir(d)), os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Choose the game's program", start,
                                              "Windows programs (*.exe);;All files (*)")
        if path:
            self.match.setCurrentIndex(0)
            self.target.setText(os.path.basename(path).lower())
            self._target_edited()

    def _update_seen(self):
        p = self.profile
        if p.kind != "game" or not p.target:
            self.seen.setText("")
            return
        ok = W.was_seen(p.target, self.windows)
        self.seen.setText("● seen" if ok else "○ not seen yet")
        self.seen.setToolTip("xremap has reported a window that matches, so this profile will fire." if ok else
                             "xremap has not reported a matching window since it last started. "
                             "Start the game and click into it to check.")

    def refresh_live(self):
        """Read the windows xremap has reported (the journal), then show what is live. Runs on the timer while
        this window is in front, and when it comes to the front; an edit only redraws (_show_live)."""
        self.windows = W.seen_windows(self.s.env.unit) if self.s.env and self.s.env.unit else []
        self._show_live()

    def _show_live(self):
        self.live.setText("Live now: " + W.live_profile(self.s.project, self.windows).name)
        self._update_seen()

    # ------------------------------------------------------------------ the selected control
    def control(self, control_id):
        return next((c for c in self.s.device.controls if c.id == control_id), None)

    def select_control(self, control_id):
        self.control_id = control_id
        c, p = self.control(control_id), self.profile
        self.mouse.select(control_id)
        if c is None:
            self.ctl_name.setText("Select a button")
            self.ctl_sends.setText("Click a button in the picture. Double-click to assign a key.")
            for b in (self.btn_assign, self.btn_key, self.btn_script, self.btn_toggle, self.btn_clear):
                b.setEnabled(False)
            self.ctl_note.setText("")
            return
        locked = c.core and p.kind != "game"
        act = p.assignments.get(c.signal)
        default = self.default_for(c.signal)
        self.ctl_name.setText(c.name if c.core else f"{c.name} · {short(c.signal)}")
        if self.listener is not None:
            self.ctl_sends.setText("Press a key or a combination…\nEsc cancels.")
        elif locked:
            self.ctl_sends.setText("Clicks and the wheel cannot be changed on the desktop, so the mouse always works "
                                   "there." if p.kind == "desktop" else "Clicks and the wheel are left alone in a new game.")
        elif act is None:
            fallback = self.s.project.desktop.assignments.get(c.signal) if p.kind != "desktop" else None
            self.ctl_sends.setText("Not set in this profile." + (f"\nFalls back to the desktop: {pretty(fallback)}"
                                                                 if fallback else ""))
        elif act.type == "none":
            self.ctl_sends.setText("Does nothing here.")
        elif act.type == "launch":
            self.ctl_sends.setText("Runs: " + " ".join(act.argv))
        else:
            self.ctl_sends.setText("Sends: " + (act.keys if act.type == "key" else ", ".join(act.sequence)))
        self.btn_assign.setEnabled(not locked)
        self.btn_assign.setText("Listening… (Esc cancels)" if self.listener is not None else "Assign")
        self.btn_key.setEnabled(not locked)
        self.btn_script.setEnabled(not locked and not c.core)
        self.btn_toggle.setEnabled(not locked and not c.core)
        if p.kind == "game":
            does = lambda a: {k: v for k, v in a.to_dict().items() if k != "note"} if a else None
            same = does(act) == does(default)                 # what it does; a note is not a difference
            self.btn_clear.setEnabled(not locked and not same)
            self.btn_clear.setText("Use default key")
            self.btn_clear.setToolTip(f"Put back this button's default: {pretty(default)}" if default else
                                      "This button has no default, so it falls back to the desktop.")
        else:
            self.btn_clear.setEnabled(not locked and act is not None)
            self.btn_clear.setText("Clear")
            self.btn_clear.setToolTip("")
        self.ctl_note.setText(f"Note: {act.note}" if act is not None and act.note else "")
        cl = self.s.claim(c.signal)
        if cl and cl[1]:                                      # their rule wins in every window
            self.ctl_sends.setText(f"Set in your own config, in every window: {cl[0]}.\nChange or remove it in "
                                   f"{os.path.basename(cl[3])} to manage it here.")
            for b in (self.btn_assign, self.btn_key, self.btn_script, self.btn_toggle, self.btn_clear):
                b.setEnabled(False)
        elif cl:
            said = f"{cl[2][:1].upper()}{cl[2][1:]}, your own config sets this: {cl[0]}."
            self.ctl_note.setText(said + ("\n" + self.ctl_note.text() if self.ctl_note.text() else ""))

    def theirs_everywhere(self, signal) -> bool:
        cl = self.s.claim(signal)
        return bool(cl and cl[1])

    def default_for(self, signal):
        d = self.s.project.defaults
        return d.assignments.get(signal) if d else None

    def set_assignment(self, action):
        c = self.control(self.control_id)
        if c is None or (c.core and self.profile.kind != "game") or self.theirs_everywhere(c.signal):
            return
        old = self.profile.assignments.get(c.signal)
        if old is not None and not action.note:
            action.note = old.note
        self.profile.assignments[c.signal] = action
        self._changed()

    def clear_assignment(self):
        """In a game: back to the button's default. Elsewhere: not set."""
        c, p = self.control(self.control_id), self.profile
        if c is None:
            return
        default = self.default_for(c.signal) if p.kind == "game" else None
        if default is not None:
            p.assignments[c.signal] = Action.from_dict(default.to_dict())
            self._changed()
        elif p.assignments.pop(c.signal, None) is not None:
            self._changed()

    def choose_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a script or program to run")
        if path:
            self.set_assignment(Action("launch", argv=[path]))

    def choose_key(self):
        names = sorted(set(CODE_TO_NAME.values()))
        nothing = "(nothing: the button does nothing)"
        text, ok = QInputDialog.getItem(self, "Choose a key", "Type to search (a combination works too: C-KEY_S is Ctrl+S):",
                                        [nothing] + names, 0, True)
        if not ok or not text.strip():
            return
        if text == nothing:
            return self.set_assignment(Action("none"))
        parts = text.strip().split("-")
        key = canonical_signal(parts[-1])
        mods = [m for m in parts[:-1] if m in ("C", "Shift", "M", "Super", "Alt", "Ctrl")]
        if key not in names or len(mods) != len(parts) - 1:
            QMessageBox.warning(self, "Not a key", f"{text} is not a key this xremap knows.")
            return
        self.set_assignment(Action("key", keys="-".join(mods + [key])))

    def make_toggle(self):
        dlg = ToggleDialog(self, W.classes_seen(self.s.env.unit) if self.s.env and self.s.env.unit else [])
        if dlg.exec() == QDialog.Accepted and dlg.result_path:
            self.set_assignment(Action("launch", argv=[dlg.result_path]))

    # ------------------------------------------------------------------ test buttons
    # ------------------------------------------------------------------ live highlight
    IGNORED = {"BTN_LEFT", "BTN_RIGHT", "XUPSCROLL", "XDOWNSCROLL"}     # how the window itself is used
    GLOW_MS = 1500

    def changeEvent(self, event):
        if event.type() == QEvent.ActivationChange:
            active = self.isActiveWindow()
            self._listen(active and self.listener is None)
            timer = getattr(self, "timer", None)        # not made yet while the window is being built
            if timer is not None and active:            # the journal is read only while UXremap is in front
                self.refresh_live()
                timer.start(2000)
            elif timer is not None:
                timer.stop()
        super().changeEvent(event)

    def _relisten(self):
        """After xremap restarted (a Save, a Restore, Stop): its output device is a new one, so the button
        listener is rebuilt; the old node is gone and the mouse is grabbed by xremap again."""
        self._listen(False)
        self._listen(self.isActiveWindow() and self.listener is None)

    def _listen(self, on: bool):
        """While this window is in front, a pressed button lights up in the picture."""
        if on and self.tester is None:
            self.tester = RawListener(default_nodes(self.s.device.usb), self)
            if not self.tester.listening:
                self.tester = None
                self.say("UXremap cannot read the mouse, so pressed buttons are not shown. To fix that, "
                         "run sudo gpasswd -a $USER input in a terminal, then log out and back in (programs running as you can then read the keyboard too, as xremap's own guide warns).")
                return
            self.tester.heard.connect(self._heard)
        elif not on and self.tester is not None:
            self.tester.close()
            self.tester = None

    def _heard(self, signal):
        if signal in self.IGNORED or self.listener is not None:
            return
        c = next((c for c in self.s.device.controls if c.signal == signal), None)
        if c is None:
            return
        self.select_control(c.id)
        self.mouse.flash(c.id, self.GLOW_MS)
        label, fallback = self.mouse.label_for(c)
        self.say(f"Pressed: {c.name} ({short(signal)}) → {label}" + (" (from the desktop)" if fallback else ""))

    # ------------------------------------------------------------------ listening for a key
    def start_assign(self, control_id):
        c = self.control(control_id)
        if c is None or (c.core and self.profile.kind != "game") or self.theirs_everywhere(c.signal) or self.stopped:
            return
        self.control_id = control_id
        self._listen(False)
        self.listener = KeyListener()
        self.grabKeyboard()
        self.select_control(control_id)

    def stop_assign(self):
        self.listener = None
        self.releaseKeyboard()
        self._listen(self.isActiveWindow())
        self.select_control(self.control_id)

    def keyPressEvent(self, event):
        if self.listener is None:
            return super().keyPressEvent(event)
        if event.isAutoRepeat():
            return
        name = key_name(event)
        if name == "KEY_ESC":
            return self.stop_assign()
        if name is None:
            self.ctl_sends.setText("That key has no name UXremap knows. Try another, or Esc to cancel.")
            return
        done = self.listener.press(name)
        if done:
            self._captured(done)

    def keyReleaseEvent(self, event):
        if self.listener is None:
            return super().keyReleaseEvent(event)
        if event.isAutoRepeat():
            return
        name = key_name(event)
        done = self.listener.release(name) if name else None
        if done:
            self._captured(done)

    def _captured(self, keys):
        self.listener = None
        self.releaseKeyboard()
        self._listen(self.isActiveWindow())
        self.set_assignment(Action("key", keys=keys))

    def _passthrough_toggled(self, on):
        if on != self.s.passthrough:
            self.s.passthrough = on
            self._changed()

    # ------------------------------------------------------------------ backups
    def show_backups(self):
        dlg = BackupsDialog(self, self.s.applier)
        if dlg.exec() != QDialog.Accepted or dlg.chosen is None:
            return
        n = dlg.chosen
        which = "the config from before the unfinished save" if n == 0 else f"backup {n}"
        text = f"Put {which} back? The config in use now becomes backup 1." if n else \
            f"Put {which} back? The change that was never kept is dropped."
        if self.dirty:
            text += "\n\nYour unsaved changes here are dropped."
        if QMessageBox.question(self, "Restore a backup", text) != QMessageBox.Yes:
            return
        self.setCursor(Qt.WaitCursor)
        try:
            result = self.s.restore(n, lambda: KeepDialog(self).exec() == QDialog.Accepted)
        except NewerData as e:                              # checked before anything is touched
            self.say(f"{which[:1].upper()}{which[1:]} was not restored: its profiles were {e}. Nothing was changed.")
            return None
        except ValueError as e:
            self.say(f"{which[:1].upper()}{which[1:]} was not restored: its profiles cannot be read ({e}). "
                     "Nothing was changed.")
            return None
        except SAVE_ERRORS as e:
            QMessageBox.warning(self, "Not restored", f"The restore stopped with an error, so xremap's config may "
                                                      f"not have changed:\n\n{e}")
            return None
        finally:
            self.unsetCursor()
            self._relisten()
        if result.ok:
            self.just_saved = False                         # a restored backup is not a Save
            self._show_dirty()
            self.chk_pass.blockSignals(True)
            self.chk_pass.setChecked(self.s.passthrough)
            self.chk_pass.blockSignals(False)
            self._fill_profiles(select_id="desktop")
            self.say(" ".join([f"{which[:1].upper()}{which[1:]} is back in use." if result.status == SAVED else
                               "That backup is already in use."] + self.s.notes))
        elif result.status == REJECTED:
            QMessageBox.warning(self, "Not restored", "xremap would not accept that backup, so nothing was changed.\n\n"
                                + result.detail)
        elif result.status == RESTORE_FAILED:
            QMessageBox.critical(self, "xremap is not running", result.detail)
        else:
            QMessageBox.information(self, "Not restored", result.detail)

    # ------------------------------------------------------------------ the mouse setup screen
    def setup_mouse(self):
        dlg = SetupDialog(self.s.device, self.s.project.profiles, self, data_dir=self.s.data_dir,
                          passthrough_live=self.s.passthrough_live())
        if dlg.exec() == QDialog.Accepted and dlg.saved is not None:
            self.take_device(dlg.saved)

    def take_device(self, device):
        """The setup screen saved a new layout: the profiles follow the buttons."""
        said = apply_device_change(self.s.project, self.s.device, device)
        self.s.device = device
        self.mouse.set_device(device)
        if self.control(self.control_id) is None:
            self.control_id = None
        self.s.read_theirs()                                # their rules, for the buttons as they are now
        self.mouse.set_claims(self.s.claims())
        self._profile_changed()
        self._show_dirty()                                  # with Pass-through on, a new button changes the config too
        if said:
            self.say(" ".join(said) + " Save writes this to xremap's config.")
        elif self.dirty and not self.s.read_only:
            self.say("The new layout changes xremap's config (Pass-through lists every button). Save writes it.")
        return said

    # ------------------------------------------------------------------ saving
    def _changed(self):
        self._show_dirty()
        self.mouse.update()
        self.select_control(self.control_id)
        self._show_live()

    def has_changes(self) -> bool:
        """Is there anything Save would write? Compared with the files, so a change undone by hand counts as none."""
        try:
            text = self.s.config_text()
        except ValueError:
            return True                                   # not valid yet: Save will say why
        if text != (self.s.applier.current_text() or ""):
            return True
        saved = self.s._profiles_text()
        if saved is None:
            return True
        def norm(d):                                      # a setting switched off is the same as one never set
            d = dict(d)
            d["settings"] = {k: v for k, v in (d.get("settings") or {}).items() if v not in (False, None, "")}
            return d
        try:
            return norm(json.loads(saved)) != norm(self.s.project.to_dict())
        except ValueError:
            return True

    def _show_dirty(self):
        self.dirty = self.has_changes()
        if self.dirty:
            self.just_saved = False
        if self.s.read_only or self.stopped:                # newer data, or UXremap was stopped: never written here
            self.btn_save.setText("Save")
            self.btn_save.setEnabled(False)
            self.btn_save.setToolTip(self.s.read_only or "UXremap is stopped. Open it again to save changes.")
            self.pulse.off()
            self._save_look()
            return
        self.btn_save.setText("Save *" if self.dirty else "Saved!" if self.just_saved else "Save")
        self.btn_save.setEnabled(self.dirty or self.s.hand_edited)
        self.btn_save.setToolTip("Write your profiles to xremap's config. xremap checks it first; if it will not "
                                 "load, nothing is changed." if self.btn_save.isEnabled() else
                                 "Nothing has changed since the last save.")
        (self.pulse.on if self.btn_save.isEnabled() else self.pulse.off)()
        self._save_look()

    def _save_look(self):
        """Greyed-out Save normally; "Saved!" in the normal text colour, so it can be read.
        Runs after the pulse, which clears the button's styling when it stops."""
        if self.btn_save.isEnabled():
            if ":disabled" in self.btn_save.styleSheet():   # the pulse owns the look now; its first frame is next
                self.btn_save.setStyleSheet("")
            return
        if self.just_saved and not self.dirty:
            text = QApplication.palette(self.btn_save).buttonText().color().name()
            self.btn_save.setStyleSheet(f"QPushButton:disabled {{ color: {text}; }}")
        else:
            self.btn_save.setStyleSheet("")

    def problems(self):
        return self.s.project.problems(self.s.device)

    def save(self, confirm=None):
        if self.stopped or self.s.read_only:
            return None
        bad = self.problems()
        if bad:
            QMessageBox.warning(self, "Cannot save yet", "\n".join(bad))
            return None
        self.s.read_theirs()                                  # their file may have changed since: read it again
        self.mouse.set_claims(self.s.claims())
        self.setCursor(Qt.WaitCursor)
        try:
            result = self.s.save(confirm or (lambda: KeepDialog(self).exec() == QDialog.Accepted))
        except SAVE_ERRORS as e:                              # a hung or missing xremap, a disk error: say so, stay open
            QMessageBox.warning(self, "Not saved", f"The save stopped with an error, so xremap's config may not have "
                                                   f"changed:\n\n{e}")
            return None
        finally:
            self.unsetCursor()
            self._relisten()
        if result.status in (SAVED, UNCHANGED):
            self.just_saved = True
            self._show_dirty()
            said = "Saved." if result.status == SAVED else "Nothing new for xremap."
            said += "".join(f" {g.name} is off: tick it to use it." for g in self.s.project.games
                            if not g.enabled and g.assignments)
            said += self._theirs_win_note()
            self.say(said)
            self.select_control(self.control_id)
        elif result.status == REJECTED:
            QMessageBox.warning(self, "Not saved", "xremap would not accept this config, so nothing was changed.\n\n" + result.detail)
        elif result.status == RESTORE_FAILED:
            QMessageBox.critical(self, "xremap is not running", result.detail)
        else:
            QMessageBox.information(self, "Reverted", result.detail)
        return result

    def _theirs_win_note(self) -> str:
        """After a Save: buttons UXremap sets that the person's own config sets first (theirs wins there)."""
        used = {sig for p in [self.s.project.desktop] + [g for g in self.s.project.games if g.enabled]
                for sig in p.assignments}
        out = []
        for c in self.s.device.controls:
            cl = self.s.claim(c.signal) if c.signal in used else None
            if cl:
                out.append(f"{c.name} is set in your own config" + ("" if cl[1] else f" {cl[2]}"))
        return (" " + "; ".join(out) + ", so yours is used there.") if out else ""

    # ------------------------------------------------------------------ stop using UXremap
    def _stop_state(self):
        """What Stop using UXremap would do here, or why there is nothing to undo."""
        live, why, self._stop = self.s.live, "", None
        case = getattr(live, "case", None)
        if self.s.practice and not self.s.sandbox:
            why = "Not in practice mode: practice never changes how xremap runs."
        elif case == "shared" and self._our_dropin():
            self._stop = "dropin"
        elif case == "shared":
            why = ("UXremap's file is on your own xremap start line, not added by UXremap: take it off that line "
                   "to stop.")
        elif case == "owned" and live.unit and made_by_uxremap(self._unit_text()):
            self._stop = "service"
        elif case == "other-start":
            why = "xremap is started outside your user services: take UXremap's file off that command to stop."
        else:
            why = ("Nothing to undo: xremap's config here is the one UXremap writes, and xremap's service is "
                   "your own.")
        self.btn_stop.setEnabled(self._stop is not None and not self.stopped)
        self.btn_stop.setToolTip(why or ("Takes UXremap's file off xremap's start, so xremap runs exactly as you "
                                         "set it up. UXremap's profiles are kept." if self._stop == "dropin" else
                                         "Stops and removes the background service UXremap made (the file goes "
                                         "to the Trash). xremap stays installed; UXremap's profiles are kept."))

    def _our_dropin(self) -> bool:
        """Is UXremap's own drop-in what adds its file to the service? (Not so when the person added it by hand.)"""
        try:
            with open(dropin_path(self.s.live.unit, self.s.live.unit_dir), encoding="utf-8") as f:
                return is_ours(f.read())
        except (OSError, TypeError):
            return False

    def _unit_text(self) -> str:
        try:
            with open(os.path.join(self.s.live.unit_dir, self.s.live.unit), encoding="utf-8") as f:
                return f.read()
        except (OSError, TypeError):
            return ""

    def stop_using(self, confirm=None):
        if self._stop is None:
            return None
        ask = ("UXremap's file will be taken off xremap's start, and xremap restarted. Your own config "
               "keeps working exactly as before." if self._stop == "dropin" else
               "The background service UXremap made will be stopped and its file moved to the Trash. "
               "xremap stays installed.") + (f"\n\nUXremap's profiles stay in {self.s.data_dir}, so you can "
                                             "come back later.")
        if not (confirm or (lambda: QMessageBox.question(self, "Stop using UXremap", ask) == QMessageBox.Yes))():
            return None
        live = self.s.live
        self.setCursor(Qt.WaitCursor)
        try:
            if self._stop == "dropin":
                state = SetupState("shared", unit=live.unit)
                result = Sharing(state, live.config, live.service, None, unit_dir=live.unit_dir).turn_off()
            else:
                result = remove_service(live.service, unit_dir=live.unit_dir, trash_dir=live.trash_dir)
        finally:
            self.unsetCursor()
            self._relisten()                                # xremap restarted (or stopped)
        if result.ok:
            self.stopped = True
            self.dirty = self.just_saved = False
            self.btn_save.setText("Save")
            self.btn_save.setEnabled(False)
            self.pulse.off()
            self._save_look()
            self.say(f"Stopped. {result.detail[:1].upper()}{result.detail[1:]}. Open UXremap again to come back.")
        else:
            self.say(result.detail)
        self._stop_state()
        return result

    def _ask_save_on_close(self) -> str:
        """'save', 'discard' or 'cancel'. Esc and the window's own close button mean cancel."""
        box = QMessageBox(QMessageBox.Question, "UXremap", "Save changes before closing?",
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Save)
        box.setEscapeButton(QMessageBox.Cancel)
        box.button(QMessageBox.Discard).setText("Don't Save")
        box.exec()
        clicked = box.clickedButton()
        return ("save" if clicked is box.button(QMessageBox.Save) else
                "discard" if clicked is box.button(QMessageBox.Discard) else "cancel")

    def closeEvent(self, event):
        if self.listener is not None:
            self.stop_assign()                              # gives the keyboard back before asking
        if self.dirty and not self.s.read_only and not self.stopped:
            answer = self._ask_save_on_close()
            if answer == "cancel":
                event.ignore()
                return
            if answer == "save":
                result = self.save()
                if result is None or not result.ok:         # save() has said why; stay open
                    event.ignore()
                    return
        if self.tester is not None:
            self.tester.close()
            self.tester = None
        event.accept()
