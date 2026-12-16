"""The first start: get xremap ready, in plain words, one screen per case.

Nothing here pops up on its own: each screen says what will happen and how to undo it, and results
appear on the screen itself. UXremap writes only its own files; the person's own are only read.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

from .. import install_help as IH
from ..dropin import CannotShare, args_of
from ..input_devices import BLOCKED, NEEDS_MOUSE, mouse_plan, nodes_for
from ..service_setup import UNIT, create_service, unit_text
from ..setup_state import NO_ACCESS, NO_SERVICE, NOT_INSTALLED, OTHER_START, SHARED_STALE, THEIRS
from ..sharing import Sharing

BEFORE_MOUSE = (NOT_INSTALLED, NO_ACCESS, OTHER_START)      # settled before the mouse is chosen
WITH_MOUSE = (NO_SERVICE, THEIRS, SHARED_STALE)              # these need to know the mouse


COPY_COMMANDS = ("Copy the commands", "Puts the commands above on the clipboard,\nto paste into a terminal.")


class FirstStart(QDialog):
    """Shows the screen for the machine's case until it is settled. self.live is set when it is."""

    def __init__(self, ctx, device=None, parent=None):
        super().__init__(parent)
        self.ctx, self.device, self.live = ctx, device, None
        self.setWindowTitle("UXremap — getting xremap ready" + (" (sandbox)" if ctx.sandbox else ""))
        self.lay = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 15pt; font-weight: 600;")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setOpenExternalLinks(True)
        self.text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.after = QLabel()
        self.after.setWordWrap(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        for w in (self.title, self.text, self.code, self.after, self.status):
            self.lay.addWidget(w)
        self.lay.addStretch(1)
        row = QHBoxLayout()
        self.copy = QPushButton(COPY_COMMANDS[0])
        self.copy.setToolTip(COPY_COMMANDS[1])
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.code.toPlainText()))
        self.again = QPushButton("Check again")
        self.again.setToolTip("Looks at the computer again,\nafter you have done the steps above.")
        self.again.clicked.connect(self.check_again)
        self.go = QPushButton()
        self.go.setDefault(True)
        self.go.clicked.connect(self.do_it)
        self.later = QPushButton("Not now")
        self.later.setToolTip("Closes UXremap. Nothing has been changed.")
        self.later.clicked.connect(self.reject)
        for b in (self.copy, self.again):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.later)
        row.addWidget(self.go)
        self.lay.addLayout(row)
        self.resize(720, 520)
        self.action = None
        self.refresh()

    # ------------------------------------------------------------------ which screen
    def refresh(self, said: str = ""):
        self.state = self.ctx.state()
        live = self.ctx.live(self.state)
        if live is not None or (self.device is None and self.state.case not in BEFORE_MOUSE):
            self.live = live
            self.accept()
            return
        page = {NOT_INSTALLED: self.page_install, NO_ACCESS: self.page_access, OTHER_START: self.page_other,
                NO_SERVICE: self.page_service, THEIRS: self.page_share, SHARED_STALE: self.page_share}
        page[self.state.case]()
        self.status.setText(said)

    def show_page(self, title, text, code="", after="", go=None, action=None, copy=True, again=True):
        """copy: True for the usual "Copy the commands", a (label, tooltip) pair for anything else, False for none."""
        self.title.setText(title)
        label, tip = copy if isinstance(copy, tuple) else COPY_COMMANDS
        self.copy.setText(label)
        self.copy.setToolTip(tip)
        self.text.setText(text)
        self.code.setPlainText(code)
        self.code.setVisible(bool(code))
        lines = min(max(len(self.code.document().toPlainText().splitlines()), 1), 14)
        self.code.setFixedHeight(self.code.fontMetrics().lineSpacing() * (lines + 1) + 16)
        self.after.setText(after)
        self.after.setVisible(bool(after))
        self.copy.setVisible(bool(code) and bool(copy))
        self.again.setVisible(again)
        self.go.setVisible(bool(go))
        self.go.setEnabled(bool(action))
        self.go.setText(go or "")
        self.action = action

    def check_again(self):
        self.ctx.check_again()
        before = self.state.case
        self.refresh()
        if self.isVisible() and self.state.case == before:
            self.status.setText("Looked again: nothing has changed yet.")

    # ------------------------------------------------------------------ the screens
    def page_install(self):
        intro, cmds, link = IH.install_steps(IH.os_release())
        self.show_page("xremap is not installed",
                       "UXremap is a window for xremap, the program that does the remapping. "
                       f"{intro} Run these in a terminal (they ask for your password), then press Check again.",
                       "\n".join(cmds), f'More: <a href="{link}">{link}</a>')

    def page_access(self):
        intro, cmds, caution, link = IH.access_steps()
        self.show_page("xremap needs permission to see your mouse", intro, "\n".join(cmds),
                       f'{caution} More: <a href="{link}">xremap\'s guide</a>.')

    def page_other(self):
        ours = self.ctx.our_config
        how = self.state.why[0] if self.state.why else "xremap is started outside your user services"
        self.show_page("Add UXremap's file to how you start xremap",
                       f"{how}, so UXremap cannot change how it starts, and will not try. Add this "
                       "file at the end of that xremap command, after your own config. Adding --watch=config "
                       "as well lets a Save take effect without restarting xremap. Then press Check again.",
                       ours, "Your own config stays first, so your settings and rules keep working as they are. "
                             "To undo, take the file off the command again.",
                       copy=("Copy the file's path", "Puts the file's path above on the clipboard."))

    def _mouse(self, args):
        """(add_mouse, problem) for the chosen mouse under these start arguments."""
        plan, why = mouse_plan(nodes_for(self.device.usb, self.ctx.devices()), args)
        if plan == BLOCKED:
            return False, why
        return plan == NEEDS_MOUSE, ""

    def page_service(self):
        ours, program = self.ctx.our_config, self.ctx.program
        add_mouse, problem = self._mouse([program, "--watch=device", ours])
        self.add_mouse = add_mouse
        mouse = (" It also listens to plain mice (--mouse), which yours needs." if add_mouse else "")
        self.show_page("Start xremap in the background?",
                       "Nothing starts xremap on this computer yet. UXremap can make a small background service "
                       "for you: it starts xremap when you log in, using UXremap's own config." + mouse +
                       " This is the file it writes:",
                       unit_text(program, ours, add_mouse),
                       f"To undo later: Stop using UXremap… (a button in UXremap's window) removes it (the file goes to the Trash). {problem}",
                       go="Create the service", action=None if problem else self.create, copy=False, again=bool(problem))

    def page_share(self):
        stale = self.state.case == SHARED_STALE
        theirs = ", ".join(c for c in self.state.configs if c != self.ctx.our_config) or "your config"
        add_mouse, problem = self._mouse(args_of(self.state.base_line))
        self.add_mouse = add_mouse
        self.sharing = Sharing(self.state, self.ctx.our_config, self.ctx.service_for(self.state.unit),
                               self.ctx.validator([c for c in self.state.configs if c != self.ctx.our_config]),
                               add_mouse=add_mouse, args_of_pid=self.ctx.args_of_pid, settle=self.ctx.settle,
                               unit_dir=self.ctx.unit_dir)
        try:
            preview = self.sharing.preview()
        except CannotShare as e:                               # a start line UXremap will not rewrite
            preview, problem = "", f"{e}. Add UXremap's file at the end of your xremap command by hand instead."
        mouse = " It also adds --mouse, because xremap only listens to a plain mouse with it." if add_mouse else ""
        if stale:
            title, intro = ("Your xremap service changed", "You changed how your xremap service starts since "
                            "UXremap was added to it. UXremap can rebuild its small add-on from your new start "
                            "line, so your change is kept and UXremap's file is still loaded after yours.")
        else:
            title, intro = ("You already use xremap", f"Your own config ({theirs}) stays exactly as it is: "
                            "UXremap only reads it, and never changes it. UXremap keeps its mouse profiles in a "
                            "file of its own, which xremap loads after yours. Your settings and rules keep "
                            "working, and where they set a mouse button, yours wins.")
        self.show_page(title, intro + mouse + " To do that, UXremap adds this small file next to your "
                       "service file (your service file is not changed):", preview,
                       "To undo later: Stop using UXremap… (a button in UXremap's window) removes this file, and xremap runs exactly as before. "
                       + problem, go="Rebuild it" if stale else "Add UXremap's file",
                       action=None if problem else self.share, copy=False, again=bool(problem))

    # ------------------------------------------------------------------ doing it
    def _busy(self, what):
        self.status.setText(what)
        self.go.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()

    def _done(self, result):
        QApplication.restoreOverrideCursor()
        self.refresh(said=result.detail if not result.ok else "")

    def do_it(self):
        if self.action:
            self.action()

    def create(self):
        self._busy("Creating the service and starting xremap…")
        self._done(create_service(self.ctx.program, self.ctx.our_config, self.ctx.service_for(UNIT),
                                  self.ctx.validator(), add_mouse=self.add_mouse, unit_dir=self.ctx.unit_dir,
                                  args_of_pid=self.ctx.args_of_pid, settle=self.ctx.settle))

    def share(self):
        self._busy("Adding UXremap's file and restarting xremap…")
        self._done(self.sharing.turn_on())


def settle(ctx, device=None, parent=None):
    """Run the first start for this stage. Returns (live or None, closed): closed means the person left."""
    dlg = FirstStart(ctx, device, parent)
    if dlg.result() == QDialog.Accepted:                    # already settled: no window at all
        return dlg.live, False
    ok = dlg.exec() == QDialog.Accepted
    return dlg.live, not ok
