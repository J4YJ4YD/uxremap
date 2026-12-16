"""Learning what a mouse button sends: press it once and UXremap names the signal.

Two ears, used together. The input device itself (xremap's output device while xremap runs, the mouse's own
node when it does not) gives the kernel's exact code; reading it needs membership of the 'input' group.
The window's own Qt events are the fallback and the cross-check. A button that xremap turns into an
action (a launch, another key) cannot be heard as itself by either ear unless the pass-through block is live.
"""
from __future__ import annotations

import os
import struct

from PySide6.QtCore import QObject, QSocketNotifier, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .capture import CODE_TO_NAME

EV_KEY, EV_REL = 1, 2
REL_HWHEEL, REL_WHEEL = 6, 8
BTN_NAMES = {0x110: "BTN_LEFT", 0x111: "BTN_RIGHT", 0x112: "BTN_MIDDLE", 0x113: "BTN_SIDE", 0x114: "BTN_EXTRA",
             0x115: "BTN_FORWARD", 0x116: "BTN_BACK", 0x117: "BTN_TASK"}
EVENT = struct.Struct("llHHi")              # struct input_event on 64-bit Linux: time, type, code, value

# What a mouse button can send, for choosing by hand when a press cannot be heard.
MOUSE_SIGNALS = (list(BTN_NAMES.values()) + [f"KEY_F{n}" for n in range(13, 25)]
                 + ["XUPSCROLL", "XDOWNSCROLL", "XLEFTSCROLL", "XRIGHTSCROLL"])

_WORDS = {"BTN_LEFT": "left click", "BTN_RIGHT": "right click", "BTN_MIDDLE": "wheel click",
          "BTN_SIDE": "mouse button 4", "BTN_EXTRA": "mouse button 5", "BTN_FORWARD": "mouse button 6",
          "BTN_BACK": "mouse button 7", "BTN_TASK": "mouse button 8", "XUPSCROLL": "wheel up",
          "XDOWNSCROLL": "wheel down", "XLEFTSCROLL": "wheel tilt left", "XRIGHTSCROLL": "wheel tilt right"}


def describe(signal: str) -> str:
    """'mouse button 4', 'the F19 key', 'wheel tilt left'."""
    if signal in _WORDS:
        return _WORDS[signal]
    return f"the {signal[4:] if signal.startswith('KEY_') else signal} key"


def short(signal: str) -> str:
    """For a chip: 'F13', 'B4', 'Tilt L'."""
    return {"BTN_LEFT": "L", "BTN_RIGHT": "R", "BTN_MIDDLE": "Mid", "BTN_SIDE": "B4", "BTN_EXTRA": "B5",
            "BTN_FORWARD": "B6", "BTN_BACK": "B7", "BTN_TASK": "B8", "XUPSCROLL": "Up", "XDOWNSCROLL": "Down",
            "XLEFTSCROLL": "Tilt L", "XRIGHTSCROLL": "Tilt R"}.get(signal, signal[4:] if signal.startswith("KEY_") else signal)


# ---------------------------------------------------------------- the input device

def parse_proc_devices(text: str) -> list:
    """/proc/bus/input/devices -> [{name, usb, events}]. Readable by everyone."""
    out = []
    for block in text.strip().split("\n\n"):
        d = {"name": "", "usb": "", "events": []}
        for line in block.splitlines():
            if line.startswith("N: Name="):
                d["name"] = line[8:].strip().strip('"').strip()
            elif line.startswith("I: "):
                f = dict(kv.split("=", 1) for kv in line[3:].split() if "=" in kv)
                d["usb"] = f"{f.get('Vendor', '')}:{f.get('Product', '')}".lower()
            elif line.startswith("H: Handlers="):
                d["events"] = [h for h in line[12:].split() if h.startswith("event")]
        out.append(d)
    return out


def learn_nodes(usb_ids, proc_text: str, output_name: str = "xremap") -> list:
    """xremap's output device, and the mouse's own node(s). Whichever is not grabbed will speak."""
    want = {u.lower() for u in usb_ids}
    nodes = []
    for d in parse_proc_devices(proc_text):
        if d["name"] == output_name or d["usb"] in want:
            nodes += [f"/dev/input/{e}" for e in d["events"]]
    return nodes


def decode(buf: bytes) -> list:
    return [EVENT.unpack_from(buf, i)[2:] for i in range(0, len(buf) - EVENT.size + 1, EVENT.size)]


def raw_signal(etype: int, code: int, value: int):
    """A press or a wheel step, as xremap names it; None for movement, releases and the rest."""
    if etype == EV_KEY and value == 1:
        return BTN_NAMES.get(code) or CODE_TO_NAME.get(code)
    if etype == EV_REL and value:
        if code == REL_WHEEL:
            return "XUPSCROLL" if value > 0 else "XDOWNSCROLL"
        if code == REL_HWHEEL:                  # the kernel's sign: positive = right
            return "XRIGHTSCROLL" if value > 0 else "XLEFTSCROLL"
    return None


# ---------------------------------------------------------------- what the window sees

def qt_button_signal(button: int):
    """Qt numbers mouse buttons as bits from BTN_LEFT upward (Left=1, Right=2, Middle=4, Back=8 …)."""
    if button <= 0 or button & (button - 1):
        return None
    return BTN_NAMES.get(0x110 + button.bit_length() - 1)


def qt_wheel_signal(dx: int, dy: int, inverted: bool = False):
    """Qt's sign: positive y = away from the user (up), positive x = left. Natural scrolling flips both."""
    if inverted:
        dx, dy = -dx, -dy
    if dy and abs(dy) >= abs(dx):
        return "XUPSCROLL" if dy > 0 else "XDOWNSCROLL"
    if dx:
        return "XLEFTSCROLL" if dx > 0 else "XRIGHTSCROLL"
    return None


class RawListener(QObject):
    """Reads input-event nodes without grabbing them. Nodes it may not open are skipped."""
    heard = Signal(str)

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.fds, self.notifiers = [], []
        for path in paths:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            n = QSocketNotifier(fd, QSocketNotifier.Read, self)
            n.activated.connect(lambda *_a, fd=fd: self._read(fd))
            self.fds.append(fd)
            self.notifiers.append(n)

    @property
    def listening(self) -> int:
        return len(self.fds)

    def _read(self, fd):
        try:
            buf = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            buf = b""
        if not buf:                             # the node went away (xremap restarted); stop watching it
            for n in self.notifiers:
                if int(n.socket()) == fd:
                    n.setEnabled(False)
            return
        for etype, code, value in decode(buf):
            s = raw_signal(etype, code, value)
            if s:
                self.heard.emit(s)

    def close(self):
        for n in self.notifiers:
            n.setEnabled(False)
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds, self.notifiers = [], []


def default_nodes(usb_ids) -> list:
    try:
        with open("/proc/bus/input/devices", encoding="utf-8", errors="replace") as f:
            return learn_nodes(usb_ids, f.read())
    except OSError:
        return []


class LearnDialog(QDialog):
    """'Press the button now.' Then: 'Heard mouse button 4. Use it?'"""
    QT_GRACE_MS = 150       # how long a window event waits for the device's exact answer
    SETTLE_MS = 400         # after hearing, before the dialog's own buttons take clicks

    def __init__(self, parent, control_name: str, nodes=None, warning: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Learn a button")
        self.signal = None
        self.raw_sig = self.qt_sig = None
        self.got = False
        self.raw = RawListener(nodes if nodes is not None else [], self)
        self.raw.heard.connect(self._raw)
        self.grace = QTimer(self, singleShot=True, interval=self.QT_GRACE_MS)
        self.grace.timeout.connect(lambda: self._finish(self.qt_sig))
        self.settle = QTimer(self, singleShot=True, interval=self.SETTLE_MS)
        self.settle.timeout.connect(self._ask)

        self.prompt = f"Press “{control_name}” on the mouse now."
        self.title = QLabel(self.prompt)
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        ears = ("the mouse itself and this window" if self.raw.listening else "this window only "
                "(UXremap cannot read the input devices. To fix that, run sudo gpasswd -a $USER input in a terminal, then log out and back in (programs running as you can then read the keyboard too, as xremap's own guide warns))")
        self.body = QLabel("Keep the pointer over this box. Esc stops.\n"
                           f"Listening to {ears}." + (f"\n\n{warning}" if warning else ""))
        self.body.setWordWrap(True)
        self.body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.use = QPushButton("Use it")
        self.again = QPushButton("Listen again")
        self.cancel = QPushButton("Cancel")
        self.use.clicked.connect(self.accept)
        self.again.clicked.connect(self.listen)
        self.cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        for b in (self.use, self.again, self.cancel):
            row.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addWidget(self.title)
        lay.addWidget(self.body, 1)
        lay.addLayout(row)
        self.resize(460, 220)
        self.listen()

    # ---- listening
    def listen(self):
        self.signal = self.raw_sig = self.qt_sig = None
        self.got = False
        for b in (self.use, self.again, self.cancel):
            b.setVisible(False)
        self.title.setText(self.prompt)
        self.setFocus()
        self.grabMouse()
        self.grabKeyboard()

    def _release(self):
        self.releaseMouse()
        self.releaseKeyboard()

    def _raw(self, s):
        if s == "KEY_ESC":
            return self.reject()
        if not self.got:
            self.raw_sig = s
            self._finish(s)

    def _qt(self, s):
        if self.got:
            if self.qt_sig is None:
                self.qt_sig = s               # the window's view of the same press, kept for the cross-check
            return
        self.qt_sig = s
        if not self.raw.listening:
            self._finish(s)
        elif not self.grace.isActive():
            self.grace.start()

    def _finish(self, s):
        if self.got or s is None:
            return
        self.got, self.signal = True, s
        self.grace.stop()
        self.settle.start()

    def _ask(self):
        self._release()
        s = self.signal
        self.title.setText(f"Heard: {s}  ({describe(s)})")
        lines = []
        if self.raw_sig and self.qt_sig and self.qt_sig != self.raw_sig:
            lines.append(f"The window saw it as {self.qt_sig}; the mouse's own report is used.")
        if s in ("BTN_LEFT", "BTN_RIGHT"):
            lines.append("That is a click. If you meant another button, press Listen again.")
        lines.append("Use it for this button?")
        self.body.setText("\n".join(lines))
        for b in (self.use, self.again, self.cancel):
            b.setVisible(True)
        self.use.setDefault(True)

    # ---- Qt events while listening
    def mousePressEvent(self, e):
        if self.got:
            return super().mousePressEvent(e)
        self._qt(qt_button_signal(int(e.button().value)))

    def wheelEvent(self, e):
        d = e.angleDelta()
        s = qt_wheel_signal(d.x(), d.y(), e.inverted())
        if s:
            self._qt(s)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            return self.reject()
        if self.got:
            return super().keyPressEvent(e)
        if e.isAutoRepeat():
            return
        from .main_window import key_name
        self._qt(key_name(e))

    def reject(self):
        self._release()
        self.raw.close()
        super().reject()

    def accept(self):
        self._release()
        self.raw.close()
        super().accept()
