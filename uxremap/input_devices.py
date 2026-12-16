"""The machine's input devices, read from /proc/bus/input/devices, and which of them xremap holds.

The rules mirror xremap 0.15.15's src/device.rs: with no --device given it takes every keyboard
(a device with Space, A and Z) and, with --mouse, every mouse (BTN_LEFT and no absolute axes).
--device and --ignore match a path, an eventN name, an exact name, an 'ids:' pair or part of the name.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Optional

KEY_A, KEY_Z, KEY_SPACE, BTN_LEFT = 30, 44, 57, 0x110
WORD_BITS = struct.calcsize("l") * 8
PROC_DEVICES = "/proc/bus/input/devices"

HELD, NEEDS_MOUSE, BLOCKED = "held", "needs-mouse", "blocked"


@dataclass
class InputNode:
    name: str
    vendor: int
    product: int
    paths: list = field(default_factory=list)      # /dev/input/eventN
    keys: set = field(default_factory=set)
    has_abs: bool = False

    @property
    def is_keyboard(self) -> bool:
        return {KEY_SPACE, KEY_A, KEY_Z} <= self.keys

    @property
    def is_mouse(self) -> bool:
        return BTN_LEFT in self.keys and not self.has_abs

    @property
    def usb(self) -> str:
        return f"{self.vendor:04x}:{self.product:04x}"


def _bits(words: str) -> set:
    out = set()
    for i, word in enumerate(reversed(words.split())):
        value = int(word, 16)
        for b in range(WORD_BITS):
            if value >> b & 1:
                out.add(i * WORD_BITS + b)
    return out


def parse_devices(text: str) -> list:
    nodes = []
    for block in text.split("\n\n"):
        node = InputNode(name="", vendor=0, product=0)
        for line in block.splitlines():
            if line.startswith("I: "):
                parts = dict(p.split("=", 1) for p in line[3:].split() if "=" in p)
                node.vendor, node.product = int(parts.get("Vendor", "0"), 16), int(parts.get("Product", "0"), 16)
            elif line.startswith("N: Name="):
                node.name = line[len("N: Name="):].strip().strip('"')
            elif line.startswith("H: Handlers="):
                node.paths = [f"/dev/input/{h}" for h in line[len("H: Handlers="):].split() if h.startswith("event")]
            elif line.startswith("B: KEY="):
                node.keys = _bits(line[len("B: KEY="):])
            elif line.startswith("B: ABS="):
                node.has_abs = bool(_bits(line[len("B: ABS="):]))
        if node.paths:
            nodes.append(node)
    return nodes


def read_devices(path: str = PROC_DEVICES) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return parse_devices(f.read())
    except OSError:
        return []


def nodes_for(usb_ids, nodes: list) -> list:
    """The nodes of one mouse, by its 'vendor:product' ids (a receiver can have its own pair)."""
    wanted = {u.lower() for u in usb_ids}
    return [n for n in nodes if n.usb in wanted]


def matches(node: InputNode, filt: str) -> bool:
    """xremap's InputDeviceInfo::matches. A symlink filter is resolved as xremap does."""
    if filt in node.paths or filt == node.name:
        return True
    if filt.startswith("event") and any(os.path.basename(p) == filt for p in node.paths):
        return True
    if filt.startswith("ids:"):
        parts = filt.split(":")
        if len(parts) == 3:
            try:
                vid, pid = (int(x[2:] if x.lower().startswith("0x") else x, 16) for x in parts[1:])
            except ValueError:
                vid = pid = 0
            if (vid, pid) != (0, 0) and vid in (0, node.vendor) and pid in (0, node.product):
                return True
    if filt in node.name:
        return True
    if os.path.isabs(filt):
        try:
            return os.path.realpath(filt) in node.paths
        except OSError:
            return False
    return False


def flag_values(args: list, flag: str) -> list:
    """Every value of a repeatable, comma-separated flag: '--device a,b', '--device=a'."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == flag and i + 1 < len(args):
            out += args[i + 1].split(",")
            i += 2
            continue
        if a.startswith(flag + "="):
            out += a[len(flag) + 1:].split(",")
        i += 1
    return [v for v in out if v]


def holds(node: InputNode, args: list) -> bool:
    """Would xremap, started with these arguments, take this node? (is_input_device)"""
    device, ignore = flag_values(args, "--device"), flag_values(args, "--ignore")
    taken = any(matches(node, f) for f in device) if device else \
        (node.is_keyboard or ("--mouse" in args and node.is_mouse))
    return taken and not any(matches(node, f) for f in ignore)


def mouse_plan(mouse_nodes: list, args: list):
    """(HELD | NEEDS_MOUSE | BLOCKED, why). HELD: xremap already takes a node of this mouse that has buttons."""
    if not mouse_nodes:
        return BLOCKED, "the mouse is not plugged in, so UXremap cannot tell whether xremap holds it"
    buttons = [n for n in mouse_nodes if n.keys]
    if any(holds(n, args) for n in buttons):
        return HELD, "xremap already holds this mouse"
    if flag_values(args, "--device"):
        return BLOCKED, ("xremap's start line limits it to certain devices (--device), and this mouse is not "
                         "one of them; add the mouse there")
    if any(any(matches(n, f) for f in flag_values(args, "--ignore")) for n in buttons):
        return BLOCKED, "xremap's start line tells it to ignore this mouse (--ignore)"
    if any(n.is_mouse for n in buttons):
        return NEEDS_MOUSE, "xremap only listens to plain mice with --mouse"
    return BLOCKED, "xremap does not take this device (it reports absolute axes, like a tablet)"



def input_access() -> Optional[str]:
    """None if xremap can run without sudo as this user, else what is missing (running_without_sudo.md)."""
    if not os.access("/dev/uinput", os.R_OK | os.W_OK):
        return "this user cannot write /dev/uinput"
    try:
        events = [os.path.join("/dev/input", e) for e in os.listdir("/dev/input") if e.startswith("event")]
    except OSError:
        events = []
    if not any(os.access(e, os.R_OK) for e in events):
        return "this user cannot read the input devices in /dev/input"
    return None
