"""What UXremap knows: a device, its profiles, and how they are stored on disk."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Optional

SCHEMA_VERSION = 1      # profiles.json's format; a change needs a step in data_version.MIGRATIONS
DEVICE_FORMAT = 1       # a saved mouse layout's format
ACTION_TYPES = ("key", "sequence", "launch", "none")
X_PSEUDO = re.compile(r"^X[A-Z_0-9]+$")


def canonical_signal(name: str) -> str:
    """xremap accepts 'f13', 'KEY_F13', 'btn_left', 'xupscroll'. Store one spelling."""
    n = str(name).strip().upper()
    if not n:
        return ""                                   # not learned yet: stays empty, so problems() can say so
    if n.startswith(("KEY_", "BTN_")) or X_PSEUDO.match(n):
        return n
    return "KEY_" + n


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Action:
    """What a control does. key: one key or combination. sequence: several. launch: a program. none: nothing."""
    type: str
    keys: str = ""
    sequence: list = field(default_factory=list)
    argv: list = field(default_factory=list)
    note: str = ""

    def problems(self) -> list:
        if self.type not in ACTION_TYPES:
            return [f"unknown action type {self.type!r}"]
        if self.type == "key" and not self.keys:
            return ["a key action needs a key"]
        if self.type == "sequence" and not self.sequence:
            return ["a sequence needs at least one key"]
        if self.type == "launch" and not self.argv:
            return ["a launch action needs a program"]
        return []

    def to_dict(self) -> dict:
        d = {"type": self.type}
        if self.type == "key":
            d["keys"] = self.keys
        elif self.type == "sequence":
            d["sequence"] = list(self.sequence)
        elif self.type == "launch":
            d["argv"] = list(self.argv)
        if self.note:
            d["note"] = self.note
        return d

    @staticmethod
    def from_dict(d: dict) -> "Action":
        return Action(type=d["type"], keys=d.get("keys", ""), sequence=list(d.get("sequence", [])),
                      argv=list(d.get("argv", [])), note=d.get("note", ""))


@dataclass
class Target:
    """How xremap recognises the game: by window class or by window title."""
    match: str                      # "class" | "title"
    values: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"match": self.match, "values": list(self.values)}

    @staticmethod
    def from_dict(d: Optional[dict]) -> Optional["Target"]:
        return None if d is None else Target(match=d["match"], values=list(d["values"]))


@dataclass
class Profile:
    id: str
    name: str
    kind: str                       # "desktop" | "game" | "defaults" (what a new game starts with; never written)
    enabled: bool = True
    target: Optional[Target] = None
    assignments: dict = field(default_factory=dict)   # signal -> Action
    note: str = ""

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "enabled": self.enabled,
                "target": self.target.to_dict() if self.target else None,
                "assignments": {s: a.to_dict() for s, a in self.assignments.items()},
                "note": self.note}

    @staticmethod
    def from_dict(d: dict) -> "Profile":
        return Profile(id=d["id"], name=d["name"], kind=d["kind"], enabled=d.get("enabled", True),
                       target=Target.from_dict(d.get("target")),
                       assignments={s: Action.from_dict(a) for s, a in d.get("assignments", {}).items()},
                       note=d.get("note", ""))


@dataclass
class Control:
    id: str
    name: str
    signal: str
    core: bool = False              # left click, right click, wheel: covered by the lockout guards
    x: Optional[float] = None       # position on the picture, 0..1; set on the setup screen
    y: Optional[float] = None
    group: str = ""                 # buttons stacked at one spot share a dot; listed top first

    def to_dict(self) -> dict:
        d = {"id": self.id, "name": self.name, "signal": self.signal}
        if self.core:
            d["core"] = True
        if self.group:
            d["group"] = self.group
        d["x"], d["y"] = (round(self.x, 4) if self.x is not None else None), (round(self.y, 4) if self.y is not None else None)
        return d


@dataclass
class Device:
    id: str
    name: str
    controls: list = field(default_factory=list)
    provisional: bool = False
    usb: list = field(default_factory=list)       # "vendor:product" ids of the mouse's input device, for learning
    picture: str = ""                               # an image file in the device's folder; empty = the drawing
    folder: str = ""                                # where this copy was read from (not saved)
    game_defaults: dict = field(default_factory=dict)  # signal -> action dict: what a new game profile starts with
    format: int = DEVICE_FORMAT     # the layout file's format; newer than this UXremap = read-only
    revision: int = 0               # a built-in layout's revision (shipped files only)
    based_on: Optional[int] = None  # a saved layout: the built-in revision it was last saved against (None: unknown)
    newer_builtin: int = 0          # set on load when UXremap now ships a newer built-in layout (not saved)

    def signals(self) -> list:
        return [c.signal for c in self.controls]

    def core_signals(self) -> set:
        return {c.signal for c in self.controls if c.core}

    def picture_path(self) -> str:
        return os.path.join(self.folder, self.picture) if self.picture and self.folder else ""

    def copy(self) -> "Device":
        return Device(id=self.id, name=self.name, provisional=self.provisional, usb=list(self.usb),
                      picture=self.picture, folder=self.folder, game_defaults=dict(self.game_defaults),
                      format=self.format, revision=self.revision, based_on=self.based_on,
                      newer_builtin=self.newer_builtin, controls=[Control(**vars(c)) for c in self.controls])

    def problems(self) -> list:
        out = []
        ids, sigs = [c.id for c in self.controls], [c.signal for c in self.controls]
        if len(set(ids)) != len(ids):
            out.append("two buttons share an id")
        for c in self.controls:
            if not c.name.strip():
                out.append(f"a button ({c.signal or c.id}) has no name")
            if not c.signal:
                out.append(f"{c.name}: UXremap does not know yet what it sends")
            elif sigs.count(c.signal) > 1:
                out.append(f"{c.name}: another button also sends {c.signal}")
            if c.x is None or c.y is None or not (0 <= c.x <= 1 and 0 <= c.y <= 1):
                out.append(f"{c.name}: has no place on the picture")
        for need in ("BTN_LEFT", "BTN_RIGHT"):
            if need not in self.core_signals():
                out.append(f"the {need} click is missing")
        return out

    def to_dict(self) -> dict:
        """The person's saved copy: its format and the built-in revision it was saved against, never a revision."""
        d = {"format": DEVICE_FORMAT, "id": self.id, "name": self.name, "provisional": self.provisional,
             "usb": list(self.usb), "picture": self.picture, "controls": [c.to_dict() for c in self.controls]}
        if self.based_on is not None:
            d["based_on"] = self.based_on
        if self.game_defaults:
            d["game_defaults"] = dict(self.game_defaults)
        return d

    @staticmethod
    def load(path: str) -> "Device":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return Device(id=d["id"], name=d["name"], provisional=d.get("provisional", False),
                      usb=list(d.get("usb", [])), picture=d.get("picture", ""),
                      game_defaults=dict(d.get("game_defaults", {})),
                      format=d.get("format", 1), revision=d.get("revision", 0), based_on=d.get("based_on"),
                      folder=os.path.dirname(os.path.abspath(path)),
                      controls=[Control(id=c["id"], name=c["name"], signal=canonical_signal(c["signal"]),
                                        core=c.get("core", False), x=c.get("x"), y=c.get("y"),
                                        group=c.get("group", ""))
                                for c in d["controls"]])


SHIPPED_DEVICES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "devices")
DEFAULT_DATA_DIR = os.path.expanduser("~/.config/uxremap")


def shipped_device_path(device_id: str) -> str:
    return os.path.join(SHIPPED_DEVICES, device_id, "device.json")


def user_device_path(device_id: str, data_dir: str = DEFAULT_DATA_DIR) -> str:
    return os.path.join(data_dir, "devices", device_id, "device.json")


def load_device(device_id: str, data_dir: str = DEFAULT_DATA_DIR) -> Device:
    """The user's own copy (made on the setup screen) wins over the one shipped with UXremap."""
    user, shipped = user_device_path(device_id, data_dir), shipped_device_path(device_id)
    device = Device.load(user if os.path.exists(user) else shipped)
    if os.path.exists(user) and os.path.exists(shipped):
        builtin = Device.load(shipped)
        if not device.game_defaults:
            device.game_defaults = builtin.game_defaults        # a layout saved before defaults existed
        if device.based_on is not None and builtin.revision > device.based_on:
            device.newer_builtin = builtin.revision             # offered on the status line, never applied
    return device


def save_device(device: Device, data_dir: str = DEFAULT_DATA_DIR) -> str:
    """Write the user's copy. A picture from elsewhere is copied into the device's folder first."""
    path = user_device_path(device.id, data_dir)
    if os.path.exists(path) and Device.load(path).format > DEVICE_FORMAT:
        raise ValueError(f"the saved layout for {device.name} was made by a newer UXremap; this one never writes it")
    shipped = shipped_device_path(device.id)
    if os.path.exists(shipped):
        device.based_on = Device.load(shipped).revision         # the built-in layout the person has now seen
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    src = device.picture_path()
    if src and os.path.abspath(os.path.dirname(src)) != os.path.abspath(folder):
        name = "picture" + os.path.splitext(src)[1].lower()
        shutil.copyfile(src, os.path.join(folder, name))
        device.picture = name
    device.folder = folder
    write_atomic(path, json.dumps(device.to_dict(), indent=2, ensure_ascii=False) + "\n")
    return path


def apply_device_change(project: "Project", old: Device, new: Device) -> list:
    """Make the profiles follow the buttons after the setup screen.

    A button whose signal was corrected keeps its assignments (they move to the new signal). A removed
    button's assignments go, unless another button still sends that signal. Returns what changed, in words.
    """
    old_by_id = {c.id: c for c in old.controls}
    new_sigs = set(new.signals())
    rename = {old_by_id[c.id].signal: c.signal for c in new.controls
              if c.id in old_by_id and old_by_id[c.id].signal != c.signal}
    gone = {c.signal for c in old.controls if c.signal not in new_sigs and c.signal not in rename}
    said = []
    for p in project.profiles:
        out = {}
        for sig, act in p.assignments.items():
            if sig in gone:
                said.append(f"{p.name}: {sig} removed with its button")
                continue
            to = rename.get(sig, sig)
            if to != sig:
                said.append(f"{p.name}: {sig} moved to {to}")
            out[to] = act
        p.assignments = out
    return said


@dataclass
class Project:
    device_id: str
    profiles: list = field(default_factory=list)      # games in list order; the desktop profile anywhere
    settings: dict = field(default_factory=dict)
    last_written_sha256: str = ""
    version: int = SCHEMA_VERSION

    @property
    def desktop(self) -> Profile:
        return next(p for p in self.profiles if p.kind == "desktop")

    @property
    def games(self) -> list:
        return [p for p in self.profiles if p.kind == "game"]

    @property
    def defaults(self):
        return next((p for p in self.profiles if p.kind == "defaults"), None)

    def ensure_defaults(self, device: "Device") -> bool:
        """Every project has one 'Defaults for new games' profile, first filled from the device file."""
        if self.defaults is not None:
            return False
        start = {canonical_signal(sig): Action.from_dict(a) for sig, a in (device.game_defaults or {}).items()
                 if canonical_signal(sig) in set(device.signals())}
        self.profiles.append(Profile(id="defaults", name="Defaults for new games", kind="defaults", assignments=start,
                                     note="What a new game profile starts with. Never written to xremap."))
        return True

    def problems(self, device: Device) -> list:
        out = []
        desktops = [p for p in self.profiles if p.kind == "desktop"]
        if len(desktops) != 1:
            return [f"there must be exactly one Desktop profile, found {len(desktops)}"]
        ids = [p.id for p in self.profiles]
        if len(set(ids)) != len(ids):
            out.append("two profiles share an id")
        known, core = set(device.signals()), device.core_signals()
        for p in self.profiles:
            if p.kind == "game" and p.enabled and not (p.target and p.target.values):
                out.append(f"{p.name}: an enabled game profile needs a window to match")
            if p.kind == "game" and p.target and p.target.match not in ("class", "title"):
                out.append(f"{p.name}: unknown match kind {p.target.match!r}")
            for sig, act in p.assignments.items():
                if sig not in known:
                    out.append(f"{p.name}: {sig} is not a control of {device.name}")
                if p.kind in ("desktop", "defaults") and sig in core:
                    out.append(f"{p.name}: {sig} is a core control and can be changed in a game profile only")
                out.extend(f"{p.name}: {sig}: {m}" for m in act.problems())
        return out

    def to_dict(self) -> dict:
        return {"version": self.version, "device_id": self.device_id,
                "profiles": [p.to_dict() for p in self.profiles],
                "settings": dict(self.settings), "last_written_sha256": self.last_written_sha256}

    @staticmethod
    def from_dict(d: dict) -> "Project":
        if d.get("version") != SCHEMA_VERSION:
            raise ValueError(f"profiles file is version {d.get('version')}, this UXremap reads version {SCHEMA_VERSION}")
        return Project(device_id=d["device_id"], profiles=[Profile.from_dict(p) for p in d["profiles"]],
                       settings=dict(d.get("settings", {})), last_written_sha256=d.get("last_written_sha256", ""),
                       version=SCHEMA_VERSION)


def write_atomic(path: str, text: str) -> None:
    """Write beside the target, then swap it in, so a crash never leaves half a file.
    A symlink (a dotfile manager's) is followed: the file it points to is replaced and the link stays."""
    path = os.path.realpath(path)
    tmp = f"{path}.uxremap-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save_project(path: str, project: Project) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    write_atomic(path, json.dumps(project.to_dict(), indent=2, ensure_ascii=False) + "\n")


def load_project(path: str) -> Project:
    with open(path, encoding="utf-8") as f:
        return Project.from_dict(json.load(f))
