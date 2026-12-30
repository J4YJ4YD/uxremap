"""The save pipeline. A new config is tried first; backups rotate only after it is proven to load.

A failed save, or two in a row, never uses up a backup: the three backups only ever hold configs that worked.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Optional

from .model import sha256_text, write_atomic

BACKUP_COUNT = 3
SAVED, UNCHANGED, REJECTED = "saved", "unchanged", "rejected"
REVERTED_START, REVERTED_NOT_KEPT, RESTORE_FAILED = "reverted-failed-start", "reverted-not-kept", "restore-failed"


@dataclass
class Result:
    status: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status in (SAVED, UNCHANGED)


class SystemdUserService:
    """xremap as it runs here: a systemd user unit."""

    def __init__(self, unit: str = "xremap.service"):
        self.unit = unit

    def _run(self, *args) -> str:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True).stdout.strip()

    def restart(self) -> None:
        subprocess.run(["systemctl", "--user", "restart", self.unit], capture_output=True, text=True)

    def is_active(self) -> bool:
        return self._run("is-active", self.unit) == "active"

    def restarts(self) -> int:
        try:
            return int(self._run("show", self.unit, "-p", "NRestarts", "--value") or 0)
        except ValueError:
            return 0

    def daemon_reload(self) -> None:
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)

    def enable(self) -> None:
        subprocess.run(["systemctl", "--user", "enable", self.unit], capture_output=True, text=True)

    def disable_and_stop(self) -> None:
        subprocess.run(["systemctl", "--user", "disable", "--now", self.unit], capture_output=True, text=True)

    def main_pid(self) -> int:
        try:
            return int(self._run("show", self.unit, "-p", "MainPID", "--value") or 0)
        except ValueError:
            return 0


def xremap_validator(xremap_path: str, before=()) -> Callable:
    """Ask xremap itself whether a file is a config it will load. Touches nothing.
    `before`: the person's own config files, which xremap loads first; they are checked together."""

    def check(path: str):
        r = subprocess.run([xremap_path, "--validate-config", *before, path], capture_output=True, text=True,
                           timeout=10)
        return r.returncode == 0, (r.stdout + r.stderr).strip()

    return check


def stays_up(service, restarts_before: int, settle: float) -> bool:
    """Watch the service for `settle` seconds: still active, and systemd has not restarted it."""
    deadline = time.monotonic() + settle
    while True:
        if not service.is_active() or service.restarts() != restarts_before:
            return False
        if time.monotonic() >= deadline:
            return True
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))


class Applier:
    def __init__(self, config_path: str, service, validate: Callable, settle_seconds: float = 3.0):
        self.config_path = config_path
        self.dir = os.path.dirname(config_path) or "."
        self.service = service
        self.validate = validate
        self.settle = settle_seconds

    # ---- paths
    def backup_path(self, n: int) -> str:
        return os.path.join(self.dir, f"uxremap-backup-{n}.yml")

    @property
    def previous_path(self) -> str:
        return os.path.join(self.dir, ".uxremap-previous.yml")

    @property
    def candidate_path(self) -> str:
        return os.path.join(self.dir, ".uxremap-candidate.yml")

    def backups(self) -> list:
        return [(n, self.backup_path(n)) for n in range(1, BACKUP_COUNT + 1) if os.path.exists(self.backup_path(n))]

    def current_text(self) -> Optional[str]:
        if not os.path.exists(self.config_path):
            return None
        with open(self.config_path, encoding="utf-8") as f:
            return f.read()

    def interrupted(self) -> bool:
        """A leftover 'previous' file means an earlier save never finished: the UI offers to put it back."""
        return os.path.exists(self.previous_path)

    def leftover(self) -> Optional[str]:
        """The config from before a save that never finished (UXremap closed during the Keep countdown, or
        xremap would not come back), when it differs from the config in place now; else None."""
        if not self.interrupted():
            return None
        with open(self.previous_path, encoding="utf-8") as f:
            text = f.read()
        return None if text == self.current_text() else text

    # ---- steps
    def _healthy(self, restarts_before: int) -> bool:
        return stays_up(self.service, restarts_before, self.settle)

    def _restart_and_check(self) -> bool:
        before = self.service.restarts()
        self.service.restart()
        return self._healthy(before)

    def companion_path(self, n: int) -> str:
        """Beside each backup UXremap keeps the profiles that made it (notes, switched-off games)."""
        return os.path.join(self.dir, f"uxremap-backup-{n}.profiles.json")

    def companion_text(self, n: int):
        try:
            with open(self.companion_path(n), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def _rotate(self, companion=None) -> None:
        """The config just replaced becomes backup 1. Backups are the last three *different* configs:
        one that matches the config now in use, or an earlier backup, is dropped rather than kept twice
        (undoing a change and saving again must not push a real older config out)."""
        def read(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
        entries = [(read(self.previous_path), companion, os.path.getmtime(self.previous_path))]
        for n in range(1, BACKUP_COUNT + 1):
            if os.path.exists(self.backup_path(n)):
                entries.append((read(self.backup_path(n)), self.companion_text(n), os.path.getmtime(self.backup_path(n))))
        kept, seen = [], {self.current_text()}
        for text, comp, mtime in entries:
            if text not in seen:
                seen.add(text)
                kept.append((text, comp, mtime))
        kept = kept[:BACKUP_COUNT]
        for n in range(1, BACKUP_COUNT + 1):
            if n <= len(kept):
                text, comp, mtime = kept[n - 1]
                write_atomic(self.backup_path(n), text)
                os.utime(self.backup_path(n), (mtime, mtime))          # the list shows when each was written
                if comp is not None:
                    write_atomic(self.companion_path(n), comp)
                elif os.path.exists(self.companion_path(n)):
                    os.remove(self.companion_path(n))
            else:
                for path in (self.backup_path(n), self.companion_path(n)):
                    if os.path.exists(path):
                        os.remove(path)
        os.remove(self.previous_path)

    def _put_back(self, had_previous: bool) -> bool:
        if had_previous:
            shutil.copy2(self.previous_path, self.config_path)
        elif os.path.exists(self.config_path):
            os.remove(self.config_path)
        ok = self._restart_and_check() if had_previous else True
        if ok and had_previous:
            os.remove(self.previous_path)
        return ok

    def save(self, new_text: str, core_changed: bool = False, confirm: Optional[Callable] = None,
             companion: Optional[str] = None) -> Result:
        # 1. is it a config xremap will load? Checked on a scratch copy; the live file is not touched.
        write_atomic(self.candidate_path, new_text)
        try:
            valid, msg = self.validate(self.candidate_path)
        finally:
            if os.path.exists(self.candidate_path):
                os.remove(self.candidate_path)
        if not valid:
            return Result(REJECTED, msg or "xremap would not load this config")
        # 2. nothing to do?
        current = self.current_text()
        interrupted = self.interrupted()
        if current == new_text:
            if interrupted and self.leftover() is None:          # an earlier unfinished save already put this back
                os.remove(self.previous_path)
            return Result(UNCHANGED, "the config already says this")
        # 3. keep the working config aside. No backup is rotated yet. A leftover from a save that never
        #    finished is the last config proven to work, so it stays the one to go back to (and becomes
        #    backup 1); the unproven config in place now is not copied over it.
        had_previous = interrupted or current is not None
        if current is not None and not interrupted:
            shutil.copy2(self.config_path, self.previous_path)
        # 4. write the new one and restart
        write_atomic(self.config_path, new_text)
        if not self._restart_and_check():                        # 5. did xremap come back?
            restored = self._put_back(had_previous)
            return Result(REVERTED_START if restored else RESTORE_FAILED,
                          "xremap did not start with the new config; the previous one is back"
                          if restored else "xremap did not start, and it did not start with the previous config either; "
                                           f"the previous config is kept at {self.previous_path}")
        # 6. a change to clicks or the wheel must be kept on purpose
        if core_changed and not (confirm and confirm()):
            restored = self._put_back(had_previous)
            return Result(REVERTED_NOT_KEPT if restored else RESTORE_FAILED,
                          "the change to a click or the wheel was not kept; the previous config is back"
                          if restored else f"could not put the previous config back; it is kept at {self.previous_path}")
        # 7. proven: only now does the previous config become backup 1
        if had_previous:
            self._rotate(companion)
        return Result(SAVED, sha256_text(new_text))

    def restore_backup(self, n: int, core_changed: bool = False, confirm: Optional[Callable] = None,
                       companion: Optional[str] = None) -> Result:
        """Put backup n back through the same proven path as a save. The config it replaces becomes backup 1."""
        path = self.backup_path(n)
        if not os.path.exists(path):
            return Result(REJECTED, f"there is no backup {n}")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        return self.save(text, core_changed=core_changed, confirm=confirm, companion=companion)

    def restore_leftover(self, core_changed: bool = False, confirm: Optional[Callable] = None,
                         companion: Optional[str] = None) -> Result:
        """Put back the config from before a save that never finished, through the same proven path."""
        text = self.leftover()
        if text is None:
            return Result(REJECTED, "there is no unfinished save to undo")
        return self.save(text, core_changed=core_changed, confirm=confirm, companion=companion)
