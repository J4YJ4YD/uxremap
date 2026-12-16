"""A pretend machine inside one folder, for trying UXremap as someone else would meet it.

systemd is never touched: units and drop-ins are written inside the folder, and a stand-in 'runs'
xremap by checking the configs on its start line with the real xremap's --validate-config.
'Check again' on an install or permission screen pretends the person did that step.

Layout:  FOLDER/uxremap/          UXremap's data and its own config (xremap.yml)
         FOLDER/systemd/user/     the pretend user services
         FOLDER/xremap/config.yml the pretend person's own config (existing-user)
"""
from __future__ import annotations

import os
import subprocess
from typing import Optional

from . import dropin
from .setup_state import Facts, Running, expand

SCENARIOS = ("new-user", "existing-user", "not-installed", "no-access", "other-start")
NEXT_AFTER_CHECK = {"not-installed": "no-access", "no-access": "new-user"}

TYPICAL = """# A typical xremap config someone wrote by hand: CapsLock as Esc, browser shortcuts, one mouse button.
modmap:
  - name: CapsLock to Esc
    remap:
      CapsLock: Esc
keymap:
  - name: Browser shortcuts
    application:
      only: [firefox]
    remap:
      C-b: left
      BTN_EXTRA: C-Tab
  - name: Mouse
    remap:
      BTN_SIDE: C-w
"""


class SandboxSystemd:
    """The service interface (restart, is_active, restarts, main_pid, daemon_reload, enable, disable_and_stop)."""

    def __init__(self, world: "SandboxWorld", unit: str = "xremap.service"):
        self.world, self.unit, self.args, self.up = world, unit, [], False

    def _texts(self):
        out, base = [], os.path.join(self.world.unit_dir, self.unit)
        paths = [base] if os.path.exists(base) else []
        d = base + ".d"
        if os.path.isdir(d):
            paths += [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith(".conf")]
        for p in paths:
            with open(p, encoding="utf-8") as f:
                out.append(f.read())
        return out

    def daemon_reload(self):
        pass

    def enable(self):
        pass

    def disable_and_stop(self):
        self.args, self.up = [], False

    def restart(self):
        lines = dropin.exec_starts(self._texts())
        self.args = [expand(a, self.world.root) for a in dropin.args_of(lines[0])] if len(lines) == 1 else []
        configs = dropin.configs_of(" ".join(dropin.quote(a) for a in self.args)) if self.args else []
        self.up = bool(configs) and self.world.valid(configs)

    def is_active(self):
        return self.up

    def restarts(self):
        return 0

    def main_pid(self):
        return 1 if self.up else 0

    def args_of_pid(self, pid):
        return self.args if pid else []


class SandboxWorld:
    def __init__(self, root: str, scenario: str = "new-user", program: Optional[str] = None):
        if scenario not in SCENARIOS:
            raise ValueError(f"scenario must be one of {', '.join(SCENARIOS)}")
        self.root, self.scenario, self.program = os.path.abspath(os.path.expanduser(root)), scenario, program
        self.data_dir = os.path.join(self.root, "uxremap")
        self.our_config = os.path.join(self.data_dir, "xremap.yml")
        self.unit_dir = os.path.join(self.root, "systemd", "user")
        self.their_config = os.path.join(self.root, "xremap", "config.yml")
        self.service = SandboxSystemd(self)
        os.makedirs(self.data_dir, exist_ok=True)
        if scenario == "existing-user":
            self._seed_existing_user()
        self.service.restart()

    def _seed_existing_user(self):
        if not os.path.exists(self.their_config):
            os.makedirs(os.path.dirname(self.their_config), exist_ok=True)
            with open(self.their_config, "w", encoding="utf-8") as f:
                f.write(TYPICAL)
        unit = os.path.join(self.unit_dir, "xremap.service")
        if not os.path.exists(unit):
            os.makedirs(self.unit_dir, exist_ok=True)
            with open(unit, "w", encoding="utf-8") as f:
                f.write("[Unit]\nDescription=xremap\n\n[Service]\n"
                        f"ExecStart={dropin.quote(self.program or '/usr/bin/xremap')} --watch=device "
                        f"{dropin.quote(self.their_config)}\nRestart=on-failure\n")

    def valid(self, configs: list) -> bool:
        if not self.program:
            return True
        r = subprocess.run([self.program, "--validate-config", *configs], capture_output=True, text=True, timeout=10)
        return r.returncode == 0

    def check_again(self) -> None:
        """'Check again' on an install or permission screen: pretend the person did that step."""
        if self.scenario == "other-start":                      # pretend they added UXremap's file by hand
            open(os.path.join(self.root, "added-by-hand"), "w").close()
        self.scenario = NEXT_AFTER_CHECK.get(self.scenario, self.scenario)

    def facts(self) -> Facts:
        f = Facts(program=None if self.scenario == "not-installed" else (self.program or "/usr/bin/xremap"))
        if self.scenario == "no-access":
            f.access_problem = "this user cannot read the input devices in /dev/input (pretend)"
        if self.scenario == "other-start":
            f.running = [Running(1, [f.program, self.their_config] + self._ours_if_added(), None, False)]
            return f
        unit = os.path.join(self.unit_dir, "xremap.service")
        if os.path.exists(unit):
            f.unit = "xremap.service"
            f.unit_files = [(unit, open_text(unit))]
            d = unit + ".d"
            if os.path.isdir(d):
                f.unit_files += [(os.path.join(d, n), open_text(os.path.join(d, n))) for n in sorted(os.listdir(d))]
            if self.service.up:
                f.running = [Running(1, list(self.service.args), "xremap.service", True)]
            for line in dropin.exec_starts([t for _, t in f.unit_files]):
                for c in dropin.configs_of(line):
                    f.first_lines[expand(c, self.root)] = first_line(expand(c, self.root))
        return f

    def _ours_if_added(self):
        """other-start: the person adds UXremap's file to their own command by hand; a marker file stands in."""
        return [self.our_config] if os.path.exists(os.path.join(self.root, "added-by-hand")) else []


def open_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def first_line(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readline()
    except OSError:
        return ""
