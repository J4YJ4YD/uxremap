"""Toggle scripts for a mouse button: focus the app if it is open, open it if not.

The window class comes from what xremap has actually seen when it can (the journal), from the app's
.desktop file otherwise. kdotool matches classes as a case-insensitive pattern, so the class is written
anchored and escaped: '^org\\.kde\\.dolphin$' matches Dolphin and nothing that merely contains it.
"""
from __future__ import annotations

import configparser
import os
import re
import shlex
from dataclasses import dataclass, field

APP_DIRS = ["~/.local/share/applications", "~/.local/share/flatpak/exports/share/applications",
            "/var/lib/flatpak/exports/share/applications", "/usr/local/share/applications", "/usr/share/applications"]
BIN_DIR = "~/.local/bin"
FIELD_CODE = re.compile(r"%[fFuUdDnNickvm]")
MODES = {
    "focus": "Bring it to the front if it is open; open it if not",
    "another": "The same, and if it is already in front, open another window (handy for a terminal)",
    "minimize": "The same, and if it is already in front, minimise it",
}
_SAYS = {
    "focus": "bring it to the front if it is open, open it if not",
    "another": "bring it to the front if it is open, open it if not; if it is already in front, open another window",
    "minimize": "bring it to the front if it is open, open it if not; if it is already in front, minimise it",
}


@dataclass
class App:
    id: str
    name: str
    argv: list = field(default_factory=list)
    wm_class: str = ""
    path: str = ""


def exec_argv(line: str) -> list:
    """A .desktop Exec line as a command: field codes (%U, %f …) dropped, %% kept as %."""
    try:
        parts = shlex.split(line)
    except ValueError:
        parts = line.split()
    out = []
    for p in parts:
        if FIELD_CODE.fullmatch(p):
            continue
        p = FIELD_CODE.sub("", p).replace("%%", "%")
        if p:
            out.append(p)
    return out


def parse_desktop(path: str):
    cp = configparser.RawConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            cp.read_file(f)
    except (OSError, configparser.Error):
        return None
    if "Desktop Entry" not in cp:
        return None
    e = cp["Desktop Entry"]
    if e.get("Type") != "Application" or e.get("NoDisplay", "").lower() == "true" or e.get("Hidden", "").lower() == "true":
        return None
    argv = exec_argv(e.get("Exec", ""))
    if not argv or not e.get("Name"):
        return None
    return App(id=os.path.basename(path)[:-len(".desktop")], name=e.get("Name"), argv=argv,
               wm_class=e.get("StartupWMClass", ""), path=path)


def installed_apps(dirs=APP_DIRS) -> list:
    """Apps from the menu's .desktop files; a user's own copy wins over the system's."""
    found = {}
    for d in dirs:
        d = os.path.expanduser(d)
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if n.endswith(".desktop") and n[:-8] not in found:
                app = parse_desktop(os.path.join(d, n))
                if app is not None:
                    found[app.id] = app
    return sorted(found.values(), key=lambda a: a.name.lower())


def guess_class(app: App, seen_classes) -> tuple:
    """(class, how): 'seen' when xremap has reported a window of this app, else from the .desktop file."""
    seen = {c.lower(): c for c in seen_classes}
    exe = os.path.basename(app.argv[0]) if app.argv else ""
    for cand in (app.wm_class, app.id, exe, app.id.rsplit(".", 1)[-1]):
        if cand and cand.lower() in seen:
            return seen[cand.lower()], "seen"
    if app.wm_class:
        return app.wm_class, "desktop file"
    return app.id or exe, "guess"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "app"


def script_path(app: App, bin_dir: str = BIN_DIR) -> str:
    return os.path.join(os.path.expanduser(bin_dir), f"{slug(app.name)}-toggle.sh")


def class_pattern(wm_class: str) -> str:
    return "^" + re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", wm_class) + "$"


# One press could run a script twice: a tilt on the wheel brought an app forward and then minimised it.
# A press within the pause of the last one is ignored, and each ignored press restarts it, so the kernel's
# repeats of a held button (every 33 ms) are caught. 200 ms felt right in use; it is shorter than the
# 250 ms before the first repeat, so a hold longer than that can still count twice.
PAUSE_MS = 200


def script_text(app: App, wm_class: str, mode: str, how: str, today: str, path: str) -> str:
    launch = shlex.join(app.argv) + " &"
    where = {"seen": "seen by xremap", "desktop file": "from the app's .desktop file, not yet seen by xremap",
             "guess": "a guess from the app's name; check it"}.get(how, how)
    head = [
        "#!/usr/bin/env bash",
        f"# {path.replace(os.path.expanduser('~'), '~')}",
        f"# {app.name}: {_SAYS[mode]}.",
        f"# Made by UXremap on {today}. Window class '{wm_class}' ({where}).",
        "",
        "# Holding the button sends it again and again; only the first press counts. A press within",
        "# PAUSE_MS of the last one is ignored, so the button works again once it has been let go that long.",
        f"PAUSE_MS={PAUSE_MS}",
        'STAMP="${XDG_RUNTIME_DIR:-/tmp}/uxremap-${0##*/}.last"',
        'exec 9>>"$STAMP"',
        "flock 9",
        "NOW=${EPOCHREALTIME/[.,]/}",
        'LAST=$(<"$STAMP")',
        'echo "$NOW" >"$STAMP"',
        "flock -u 9",
        'if [[ $LAST =~ ^[0-9]+$ ]] && (( NOW - LAST < PAUSE_MS * 1000 )); then',
        "    exit 0",
        "fi",
        "",
        f"WINDOWS=$(kdotool search --class {shlex.quote(class_pattern(wm_class))})",
        "",
        'if [ -z "$WINDOWS" ]; then',
        f"    {launch}",
        "    exit 0",
        "fi",
        "",
    ]
    if mode == "focus":
        body = ['kdotool windowactivate "$(echo "$WINDOWS" | head -n1)"']
    else:
        act = launch if mode == "another" else 'kdotool windowminimize "$ACTIVE"'
        body = ["ACTIVE=$(kdotool getactivewindow)",
                'if echo "$WINDOWS" | grep -qx "$ACTIVE"; then',
                f"    {act}",
                "else",
                '    kdotool windowactivate "$(echo "$WINDOWS" | head -n1)"',
                "fi"]
    return "\n".join(head + body) + "\n"


MARK = "Made by UXremap"


def made_by_uxremap(path: str) -> bool:
    """A script UXremap wrote carries its mark in the first lines; a hand-written one does not."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return any(MARK in f.readline() for _ in range(8))
    except OSError:
        return False


def write_script(path: str, text: str, replace_own: bool = False) -> None:
    """Write a new script. An existing file is replaced only when UXremap made it and replace_own is set;
    anything written by hand is never touched (FileExistsError)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        if not (replace_own and made_by_uxremap(path)):
            raise FileExistsError(path)
        tmp = path + ".uxremap-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
