"""A background service for someone with no xremap set up yet: made by UXremap, on their yes.

It starts xremap at login on UXremap's own config, like a hand-made one would. It is only ever written
where no service of that name exists, and removing it moves the file to the Trash.
"""
from __future__ import annotations

import os
import shutil
import time
import urllib.parse
from typing import Callable

from . import dropin
from .applier import stays_up
from .model import write_atomic
from .setup_state import USER_UNIT_DIR
from .sharing import NOTHING, OFF, ON, REFUSED, REVERTED, STARTER, STUCK, Result, read_args

UNIT = "xremap.service"
MARK = "# Made by UXremap"


def unit_text(program: str, our_config: str, add_mouse: bool) -> str:
    flags = "--watch=device" + (" --mouse" if add_mouse else "")
    return (f"{MARK}, on your yes. It starts xremap at login with UXremap's own config.\n"
            "# To remove it, use Stop using UXremap, or: systemctl --user disable --now xremap.service,\n"
            "# then delete this file.\n"
            "[Unit]\nDescription=xremap input remapper (set up by UXremap)\nAfter=graphical-session.target\n\n"
            "[Service]\n"
            f"ExecStart={dropin.quote(program)} {flags} {dropin.quote(our_config)}\n"
            "Restart=on-failure\nRestartSec=3\n\n"
            "[Install]\nWantedBy=graphical-session.target\n")


def made_by_uxremap(text: str) -> bool:
    return text.startswith(MARK)


def create_service(program: str, our_config: str, service, validate: Callable, add_mouse: bool = False,
                   unit_dir: str = USER_UNIT_DIR, args_of_pid: Callable = read_args, settle: float = 3.0) -> Result:
    path = os.path.join(unit_dir, UNIT)
    if os.path.exists(path):
        return Result(REFUSED, f"{path} already exists; UXremap never replaces a service")
    if not os.path.exists(our_config):
        os.makedirs(os.path.dirname(our_config), exist_ok=True)
        write_atomic(our_config, STARTER)
    ok, msg = validate(our_config)
    if not ok:
        return Result(REFUSED, "xremap would not load UXremap's config: " + (msg or "invalid"))
    os.makedirs(unit_dir, exist_ok=True)
    write_atomic(path, unit_text(program, our_config, add_mouse))
    service.daemon_reload()
    service.enable()
    before = service.restarts()
    service.restart()
    if stays_up(service, before, settle) and our_config in args_of_pid(service.main_pid()):
        return Result(ON, "xremap now starts at login with UXremap's config")
    service.disable_and_stop()
    os.remove(path)
    service.daemon_reload()
    return Result(REVERTED, "xremap did not stay running, so the service was taken away again. "
                            "Check that the permission steps are done and the computer was restarted since.")


def remove_service(service, unit_dir: str = USER_UNIT_DIR, trash_dir: str = None) -> Result:
    """Stop and disable a service UXremap made, and move its file to the Trash. xremap stays installed;
    UXremap's own files and profiles stay too."""
    path = os.path.join(unit_dir, UNIT)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return Result(NOTHING, "there is no xremap service to remove")
    if not made_by_uxremap(text):
        return Result(REFUSED, "this xremap service was not made by UXremap; it is left alone")
    service.disable_and_stop()
    where = to_trash(path, trash_dir)
    service.daemon_reload()
    return Result(OFF if where else STUCK, f"the service is stopped and its file is in the Trash ({where})"
                  if where else "the service is stopped, but its file could not be moved to the Trash")


def to_trash(path: str, trash_dir: str = None) -> str:
    """Move a file to the desktop's Trash (freedesktop.org spec), so it can be put back. Returns where it went."""
    trash = trash_dir or os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "Trash")
    files, info = os.path.join(trash, "files"), os.path.join(trash, "info")
    os.makedirs(files, exist_ok=True)
    os.makedirs(info, exist_ok=True)
    base = name = os.path.basename(path)
    n = 1
    while os.path.exists(os.path.join(files, name)) or os.path.exists(os.path.join(info, name + ".trashinfo")):
        n += 1
        name = f"{base}.{n}"
    try:
        with open(os.path.join(info, name + ".trashinfo"), "x", encoding="utf-8") as f:
            f.write(f"[Trash Info]\nPath={urllib.parse.quote(os.path.abspath(path))}\n"
                    f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
        shutil.move(path, os.path.join(files, name))
    except OSError:
        return ""
    return os.path.join(files, name)
