"""Which mice are plugged in, what each one reports, and a starting layout for a mouse UXremap does not know.

Everything comes from /proc/bus/input/devices, which anyone may read. A mouse is an input device that reports
a left click and pointer movement. Its button list comes from the kernel's capability bits, which is what the
mouse claims to have: a cheap mouse may claim a button it lacks, so the setup screen lets the user remove it.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .model import SHIPPED_DEVICES, Control, Device

BTN = {0x110: "BTN_LEFT", 0x111: "BTN_RIGHT", 0x112: "BTN_MIDDLE", 0x113: "BTN_SIDE", 0x114: "BTN_EXTRA",
       0x115: "BTN_FORWARD", 0x116: "BTN_BACK", 0x117: "BTN_TASK"}
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0, 1, 6, 8

# A generic mouse on the placeholder drawing: the top as on the G604, the side buttons on the thumb shelf.
_PLACE = {
    "BTN_LEFT": ("left", "Left click", 0.47, 0.22, True),
    "BTN_RIGHT": ("right", "Right click", 0.84, 0.22, True),
    "BTN_MIDDLE": ("wheel", "Wheel click", 0.655, 0.22, True),
    "XUPSCROLL": ("wheel_up", "Wheel up", 0.655, 0.10, True),
    "XDOWNSCROLL": ("wheel_down", "Wheel down", 0.655, 0.34, True),
    "BTN_EXTRA": ("forward", "Forward", 0.2075, 0.52, False),
    "BTN_SIDE": ("back", "Back", 0.2075, 0.63, False),
    "BTN_FORWARD": ("button6", "Button 6", 0.2075, 0.74, False),
    "BTN_BACK": ("button7", "Button 7", 0.115, 0.52, False),
    "BTN_TASK": ("button8", "Button 8", 0.115, 0.63, False),
}


@dataclass
class Mouse:
    name: str
    usb: str                                    # "vendor:product"
    events: list = field(default_factory=list)
    buttons: list = field(default_factory=list)  # BTN_ names, in kernel order
    wheel: bool = False

    def summary(self) -> str:
        extra = [b for b in self.buttons if b not in ("BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE")]
        words = {"BTN_SIDE": "back", "BTN_EXTRA": "forward", "BTN_FORWARD": "button 6", "BTN_BACK": "button 7",
                 "BTN_TASK": "button 8"}
        parts = [f"{len(self.buttons)} buttons"] + (["wheel"] if self.wheel else [])
        if extra:
            parts.append("side: " + ", ".join(words.get(b, b) for b in extra))
        return " · ".join(parts)


def bits(words: str) -> set:
    """A capability bitmap from /proc ('1f0000 0 0 0 0', most significant word first) as a set of bit numbers."""
    ws = words.split()
    out = set()
    for i, w in enumerate(ws):
        v, base = int(w, 16), (len(ws) - 1 - i) * 64
        while v:
            low = v & -v
            out.add(base + low.bit_length() - 1)
            v ^= low
    return out


def find_mice(proc_text: str, output_name: str = "xremap") -> list:
    """Every device that reports a left click and pointer movement, except xremap's own output device."""
    mice = []
    for block in proc_text.strip().split("\n\n"):
        name, usb, events, key, rel = "", "", [], set(), set()
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line[8:].strip().strip('"').strip()
            elif line.startswith("I: "):
                f = dict(kv.split("=", 1) for kv in line[3:].split() if "=" in kv)
                usb = f"{f.get('Vendor', '')}:{f.get('Product', '')}".lower()
            elif line.startswith("H: Handlers="):
                events = [h for h in line[12:].split() if h.startswith("event")]
            elif line.startswith("B: KEY="):
                key = bits(line[7:])
            elif line.startswith("B: REL="):
                rel = bits(line[7:])
        if name == output_name or 0x110 not in key or not {REL_X, REL_Y} <= rel:
            continue
        mice.append(Mouse(name=name, usb=usb, events=events, buttons=[BTN[c] for c in sorted(BTN) if c in key],
                          wheel=REL_WHEEL in rel))
    return mice


def read_mice() -> list:
    try:
        with open("/proc/bus/input/devices", encoding="utf-8", errors="replace") as f:
            return find_mice(f.read())
    except OSError:
        return []


def known_device(mouse: Mouse, shipped_dir: str = SHIPPED_DEVICES):
    """The id of a layout shipped with UXremap for this mouse (matched by USB id), or None."""
    try:
        ids = sorted(os.listdir(shipped_dir))
    except OSError:
        return None
    for dev_id in ids:
        path = os.path.join(shipped_dir, dev_id, "device.json")
        if os.path.exists(path) and mouse.usb in [u.lower() for u in Device.load(path).usb]:
            return dev_id
    return None


def device_id_for(mouse: Mouse) -> str:
    return re.sub(r"[^a-z0-9]+", "-", mouse.name.lower()).strip("-") or mouse.usb.replace(":", "-")


def new_device(mouse: Mouse) -> Device:
    """A starting layout for a mouse UXremap does not know: every button it reports, placed on the drawing."""
    signals = list(mouse.buttons) + (["XUPSCROLL", "XDOWNSCROLL"] if mouse.wheel else [])
    controls = []
    for sig in signals:
        cid, name, x, y, core = _PLACE[sig]
        controls.append(Control(id=cid, name=name, signal=sig, core=core, x=x, y=y))
    return Device(id=device_id_for(mouse), name=mouse.name, controls=controls, provisional=True, usb=[mouse.usb])
