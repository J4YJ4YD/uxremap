"""Turn sharing on and off: UXremap's own file added after the person's config, through a systemd drop-in.

The only file this writes or removes is UXremap's drop-in (and, if missing, UXremap's own starter
config). The person's config and unit file are only read. Turning on is proven like a Save: both
files checked together, then the restart must hold for a few seconds with UXremap's file really on
xremap's command line; otherwise everything is put back as it was.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

from . import dropin
from .applier import stays_up
from .generator import HEADER
from .model import write_atomic
from .setup_state import SHARED_STALE, THEIRS, USER_UNIT_DIR, SetupState, dropin_path

ON, OFF, NOTHING, REFUSED, REVERTED, STUCK = "on", "off", "nothing-to-do", "refused", "reverted", "stuck"
STARTER = HEADER + "keymap: []\n"
MADE_DIR = "# uxremap-made-dir: yes"


@dataclass
class Result:
    status: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status in (ON, OFF, NOTHING)


def read_args(pid: int) -> list:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


class Sharing:
    def __init__(self, state: SetupState, our_config: str, service, validate: Callable, add_mouse: bool = False,
                 args_of_pid: Callable = read_args, settle: float = 3.0, unit_dir: str = USER_UNIT_DIR):
        self.state, self.our_config, self.service = state, our_config, service
        self.validate, self.add_mouse, self.args_of_pid, self.settle = validate, add_mouse, args_of_pid, settle
        self.path = dropin_path(state.unit, unit_dir) if state.unit else None

    def preview(self) -> str:
        """The drop-in exactly as it would be written: what the consent screen shows."""
        return dropin.build_dropin(self.state.base_line, self.our_config, self.add_mouse)

    def _existing(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def _log(self) -> str:
        return f"journalctl --user -u {self.state.unit}"

    def _restart_ok(self) -> bool:
        before = self.service.restarts()
        self.service.restart()
        return stays_up(self.service, before, self.settle)

    def turn_on(self) -> Result:
        if self.state.case not in (THEIRS, SHARED_STALE) or not self.state.base_line or not self.path:
            return Result(REFUSED, "there is no xremap service of your own to add UXremap's file to")
        try:
            text = self.preview()
        except dropin.CannotShare as e:
            return Result(REFUSED, str(e))
        old = self._existing()
        if old is not None and not dropin.is_ours(old):
            return Result(REFUSED, f"{self.path} exists and was not made by UXremap; it is left alone")
        if not os.path.exists(self.our_config):                 # UXremap's own file only; never theirs
            os.makedirs(os.path.dirname(self.our_config), exist_ok=True)
            write_atomic(self.our_config, STARTER)
        ok, msg = self.validate(self.our_config)
        if not ok:
            return Result(REFUSED, "xremap would not load your config and UXremap's together: " + (msg or "invalid"))
        folder = os.path.dirname(self.path)
        made_dir = not os.path.isdir(folder) or (old is not None and MADE_DIR in old)
        os.makedirs(folder, exist_ok=True)
        write_atomic(self.path, text + (MADE_DIR + "\n" if made_dir else ""))
        self.service.daemon_reload()
        if self._restart_ok() and self.our_config in self.args_of_pid(self.service.main_pid()):
            return Result(ON, "xremap now loads your config first, then UXremap's")
        if old is None:
            self._remove(made_dir)
        else:
            write_atomic(self.path, old)
        self.service.daemon_reload()
        back = self._restart_ok()
        return Result(REVERTED if back else STUCK,
                      "xremap did not run with UXremap's file added, so everything was put back as it was"
                      if back else "xremap did not run with UXremap's file added, and did not come back after the "
                                   f"change was undone; your config and service are untouched. Its log: {self._log()}")

    def _remove(self, made_dir: bool) -> None:
        os.remove(self.path)
        folder = os.path.dirname(self.path)
        if made_dir and not os.listdir(folder):
            os.rmdir(folder)

    def turn_off(self) -> Result:
        """'Stop using UXremap': remove the drop-in, so xremap runs exactly as the person set it up.
        UXremap's own files and profiles stay where they are (design decision, 2026-12-15)."""
        old = self._existing() if self.path else None
        if old is None:
            return Result(NOTHING, "UXremap's file is not added to the service; there is nothing to undo")
        if not dropin.is_ours(old):
            return Result(REFUSED, f"{self.path} was not made by UXremap; it is left alone")
        self._remove(MADE_DIR in old)
        self.service.daemon_reload()
        if self._restart_ok():
            return Result(OFF, "xremap runs exactly as you set it up; UXremap's profiles are kept")
        return Result(STUCK, f"UXremap's file is taken off the service, but xremap did not stay up afterwards. "
                                   f"Its log: {self._log()}")
