"""Everything the window works on: the device, the profiles, and the save pipeline it may use."""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from ..applier import REJECTED, Applier, Result, xremap_validator
from ..generator import PASSTHROUGH_NAME, generate, import_config, touches_core
from .. import model
from ..data_version import open_profiles, upgrade_dict
from ..model import Device, Project, load_device, save_project, sha256_text, write_atomic
from ..input_devices import nodes_for, read_devices
from ..sandbox import SandboxWorld
from ..their_config import EVERYWHERE, Unreadable, read_their_config
from ..setup_state import OUR_CONFIG, OWNED, Live, classify, gather, live_for
from ..sharing import STARTER
from ..xremap_env import NOT_FOUND, XremapEnv, find_program, program_version

DATA_DIR = os.path.expanduser("~/.config/uxremap")


class ReadOnly(RuntimeError):
    """A write was asked of a session that may not write (its data is from a newer UXremap)."""


class PracticeService:
    """Stands in for xremap in practice mode: nothing is restarted, and it is always 'running'."""

    def restart(self):
        pass

    def is_active(self):
        return True

    def restarts(self):
        return 0


@dataclass
class Session:
    device: Device
    project: Project
    applier: Applier
    project_path: str
    practice: bool = False
    notes: list = field(default_factory=list)
    hand_edited: bool = False
    env: object = None
    data_dir: str = DATA_DIR
    sandbox: bool = False
    live: object = None             # the settled case: whose file UXremap writes and what loads before it
    theirs: list = field(default_factory=list)      # TheirConfig per file of the person's, loaded before UXremap's
    theirs_problem: str = ""
    read_only: str = ""             # why nothing may be written (data from a newer UXremap), or ""

    def read_theirs(self) -> list:
        """The person's own configs, read again (never written): which mouse controls their rules claim."""
        self.theirs, self.theirs_problem = [], ""
        nodes = nodes_for(self.device.usb, read_devices())
        for path in (self.live.before if self.live else []):
            try:
                with open(path, encoding="utf-8") as f:
                    self.theirs.append(read_their_config(path, f.read(), self.device.signals(), nodes))
            except (OSError, Unreadable) as e:
                self.theirs_problem = str(e)
        return self.theirs

    def claim(self, signal: str):
        """(their action, everywhere?, where in words, file) for the first rule of theirs on this control,
        an everywhere one preferred; None if their config leaves it to UXremap."""
        found = [(c, t.path) for t in self.theirs for c in t.for_signal(signal)]
        if not found:
            return None
        c, path = next(((c, p) for c, p in found if c.scope == EVERYWHERE), found[0])
        return c.action, c.scope == EVERYWHERE, "; ".join(c.why), path

    def claims(self) -> dict:
        out = {}
        for c in self.device.controls:
            cl = self.claim(c.signal)
            if cl:
                out[c.signal] = cl[:3]
        return out

    @property
    def passthrough(self) -> bool:
        """Buttons act as themselves while a UXremap window is in front. Kept with the profiles."""
        return bool(self.project.settings.get("passthrough", False))

    @passthrough.setter
    def passthrough(self, on: bool):
        self.project.settings["passthrough"] = bool(on)

    def passthrough_live(self) -> bool:
        """Is the editor's pass-through block in the config xremap is really running? Then Learn hears every button."""
        if self.sandbox:
            return False                                          # the sandbox has no live xremap
        path = getattr(self.env, "config_path", "") if self.env else ""
        try:
            with open(path, encoding="utf-8") as f:
                return PASSTHROUGH_NAME in f.read()
        except OSError:
            return False

    def config_text(self) -> str:
        return generate(self.project, self.device, include_passthrough=self.passthrough)

    def _profiles_text(self):
        try:
            with open(self.project_path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def save(self, confirm):
        if self.read_only:
            raise ReadOnly(self.read_only)
        text = self.config_text()
        old = self.applier.current_text() or ""
        result = self.applier.save(text, core_changed=touches_core(old, text, self.device), confirm=confirm,
                                   companion=self._profiles_text())        # the profiles that made the old config
        if result.ok:
            self.project.last_written_sha256 = sha256_text(text)
            self.hand_edited = False                                # the file is UXremap's again
            save_project(self.project_path, self.project)
        return result

    def restore(self, n, confirm):
        """Backup n becomes the live config again, and the profiles that made it come back with it.
        A backup with no profiles beside it (one written by hand) is read like a first start.
        n = 0: the config from before a save that never finished; the profiles on disk made it, because
        an unfinished save never writes its profiles."""
        if self.read_only:
            raise ReadOnly(self.read_only)
        if n == 0:
            text = self.applier.leftover()
            if text is None:
                return Result(REJECTED, "there is no unfinished save to undo")
            kept = self._profiles_text()
        else:
            with open(self.applier.backup_path(n), encoding="utf-8") as f:
                text = f.read()
            kept = self.applier.companion_text(n)
        kept_project = None
        if kept:                                    # read in full before anything is touched; a newer one raises
            try:
                kept_project = Project.from_dict(upgrade_dict(json.loads(kept)))
            except (KeyError, TypeError, AttributeError) as e:
                raise ValueError(f"the profiles file beside it is damaged ({e!r})") from None
        old = self.applier.current_text() or ""
        how = self.applier.restore_leftover if n == 0 else lambda **kw: self.applier.restore_backup(n, **kw)
        result = how(core_changed=touches_core(old, text, self.device), confirm=confirm,
                     companion=self._profiles_text())
        if result.ok:
            if kept_project is not None:
                project = kept_project
                self.notes = []
            else:
                project, self.notes = import_config(text, self.device)
            project.ensure_defaults(self.device)
            project.last_written_sha256 = sha256_text(text)
            self.project = project
            save_project(self.project_path, project)
        return result


def open_session(practice: bool, device_id: str = None, program: str = None, data_dir: str = None,
                 sandbox: str = None, choose=None, live: Live = None) -> Session:
    """Open the profiles, the mouse and the save path.

    live: the case the first start settled on (whose file UXremap writes, what xremap loads before it, how it
    restarts). Without one, the machine is read now and must already be settled.
    sandbox: a folder standing in for a brand-new user (see uxremap.sandbox); the real setup is neither read
    nor written. choose(data_dir): asked which mouse when there are no profiles yet; returns a Device or None.
    """
    if sandbox:
        world = SandboxWorld(sandbox, "new-user", find_program(program))
        data_dir = world.data_dir
        if live is None:                                        # no first start: a new user, nothing running
            if not os.path.exists(world.our_config):
                write_atomic(world.our_config, STARTER)
            live = Live(OWNED, world.program, world.our_config, PracticeService())
    else:
        data_dir = data_dir or DATA_DIR
        if live is None:
            facts = gather(program)
            live = live_for(classify(facts), OUR_CONFIG, facts.program)
            if live is None:
                raise RuntimeError("xremap is not set up for UXremap yet; open UXremap from its menu entry "
                                   "to go through the first start")
    if not live.program:
        raise RuntimeError(NOT_FOUND)
    env = XremapEnv(program=live.program, unit=None if sandbox else live.unit,   # a sandbox never reads the real journal
                    config_paths=[live.config])
    validate = xremap_validator(live.program, before=live.before)
    if practice and not sandbox:
        root = tempfile.mkdtemp(prefix="uxremap-practice-")
        atexit.register(shutil.rmtree, root, ignore_errors=True)    # the scratch copy goes when UXremap closes
        config = os.path.join(root, "config.yml")
        shutil.copy2(live.config, config)                           # a copy; the real file is only read
        applier = Applier(config, PracticeService(), validate, settle_seconds=0)
        project_path = os.path.join(root, "profiles.json")
        real_profiles = os.path.join(data_dir, "profiles.json")
        if os.path.exists(real_profiles):                           # practise on your real profiles, not a re-import
            shutil.copy2(real_profiles, project_path)
    else:
        applier = Applier(live.config, live.service, validate, settle_seconds=0 if sandbox else 3.0)
        project_path = os.path.join(data_dir, "profiles.json")
        practice = practice or bool(sandbox)                        # a sandbox never uses the real save path
    text = applier.current_text() or "keymap: []\n"
    notes, hand_edited, read_only = [], False, ""
    if os.path.exists(project_path):
        opened = open_profiles(project_path)                        # an older format is copied aside, then converted
        project, read_only = opened.project, opened.read_only
        notes += [opened.note] if opened.note else []
        device = load_device(project.device_id, data_dir)           # the user's own layout wins over the shipped one
        hand_edited = bool(project.last_written_sha256) and project.last_written_sha256 != sha256_text(text)
    else:
        device = load_device(device_id, data_dir) if device_id else (choose(data_dir) if choose else None)
        if device is None:
            raise RuntimeError("No mouse was chosen, so there is nothing to set up yet.")
        project, notes = import_config(text, device)                # UXremap's own file; raises UnsupportedConfig
    if device.format > model.DEVICE_FORMAT:
        read_only = read_only or (f"Your layout for the {device.name} was made by a newer UXremap. It is shown but "
                                  "nothing is written here: update UXremap to change it.")
    if device.newer_builtin:
        notes.append(f"UXremap now comes with an updated layout for the {device.name}; yours is kept as it is. To "
                     "try the new one: Set up the mouse…, then \"Start over from UXremap's layout\".")
    if project.ensure_defaults(device) and os.path.exists(project_path) and not read_only:
        save_project(project_path, project)                         # UXremap's own file only; xremap is not touched
    notes += xremap_check(validate, applier.config_path, live.program)
    return Session(device=device, project=project, applier=applier, project_path=project_path,
                   practice=practice, notes=notes, hand_edited=hand_edited, env=env, data_dir=data_dir,
                   sandbox=bool(sandbox), live=live, read_only=read_only)


def xremap_check(validate, config_path: str, program: str) -> list:
    """At each start: does this xremap still accept the config it runs from? Says so if not; changes nothing."""
    if not os.path.exists(config_path):
        return []
    try:
        ok, why = validate(config_path)
    except (OSError, subprocess.SubprocessError) as e:
        return [f"UXremap could not ask xremap to check the config it runs from ({e}). UXremap changed nothing."]
    if ok:
        return []
    version = program_version(program)
    first = (why or "").strip().splitlines()[:1]
    return [f"{version or 'xremap'} does not accept the config it runs from"    # version reads "xremap 0.15.15"
            f"{': ' + first[0] if first else ''}. UXremap changed nothing; a Save writes a fresh one, which xremap "
            "checks first."]
