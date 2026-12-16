"""Turn a key press in the window into the name xremap uses. Pure functions: no Qt needed to test them."""
from __future__ import annotations

import json
import os

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_HERE, "keycodes.json"), encoding="utf-8") as _f:
    CODE_TO_NAME = {int(k): v for k, v in json.load(_f).items()}

# evdev key name -> the modifier prefix xremap writes in a combination
MODIFIERS = {
    "KEY_LEFTCTRL": "C", "KEY_RIGHTCTRL": "C",
    "KEY_LEFTSHIFT": "Shift", "KEY_RIGHTSHIFT": "Shift",
    "KEY_LEFTALT": "M", "KEY_RIGHTALT": "M",
    "KEY_LEFTMETA": "Super", "KEY_RIGHTMETA": "Super",
}
_ORDER = ["C", "Shift", "M", "Super"]


def name_from_scancode(native_scancode: int):
    """Qt reports the X keycode, which is the kernel's key code plus 8."""
    return CODE_TO_NAME.get(native_scancode - 8) if native_scancode and native_scancode > 8 else None


def combination(held_modifier_names, key_name: str) -> str:
    """Held modifiers plus a key, as xremap writes it: C-Shift-KEY_F."""
    prefixes = {MODIFIERS[m] for m in held_modifier_names if m in MODIFIERS}
    return "-".join([p for p in _ORDER if p in prefixes] + [key_name])


class KeyListener:
    """Feed it presses and releases; it answers with the finished assignment, or None while still listening.

    A plain key finishes at once. A modifier held with a key becomes a combination. A modifier pressed
    and released alone becomes that key itself, so a button can *be* Shift (sprint) or Ctrl (crouch).
    """

    def __init__(self):
        self.held = []
        self.used_in_combo = False

    def press(self, name: str):
        if name in MODIFIERS:
            if name not in self.held:
                self.held.append(name)
            return None
        self.used_in_combo = True
        return combination(self.held, name)

    def release(self, name: str):
        if name in MODIFIERS and name in self.held:
            alone = len(self.held) == 1 and not self.used_in_combo
            self.held.remove(name)
            if alone:
                return name
        return None


def pretty(action) -> str:
    """A short label for the picture: 'M', 'Shift', 'Super-d', 'konsole', '8, 9'."""
    if action is None:
        return ""
    if action.type == "none":
        return "nothing"
    if action.type == "launch":
        base = os.path.basename(action.argv[0]) if action.argv else "script"
        return base.replace("-toggle.sh", "").replace(".sh", "")
    if action.type == "sequence":
        return ", ".join(_short(k) for k in action.sequence)
    return _short(action.keys)


_NICE = {"LEFTSHIFT": "Shift", "RIGHTSHIFT": "R Shift", "LEFTCTRL": "Ctrl", "RIGHTCTRL": "R Ctrl", "LEFTALT": "Alt",
         "RIGHTALT": "R Alt", "LEFTMETA": "Super", "RIGHTMETA": "R Super", "SPACE": "Space", "ENTER": "Enter",
         "ESC": "Esc", "TAB": "Tab", "BACKSPACE": "Bksp", "GRAVE": "`", "C": "Ctrl", "M": "Alt"}


def _short(keys: str) -> str:
    parts = str(keys).split("-")
    out = []
    for i, p in enumerate(parts):
        last = i == len(parts) - 1
        u = p.upper()
        u = u[4:] if u.startswith("KEY_") else u
        if last:
            out.append(_NICE.get(u, u if len(u) > 1 else u.upper()) if u not in ("C", "M") else u)
        else:
            out.append(_NICE.get(u, p))
    return "+".join(out)
