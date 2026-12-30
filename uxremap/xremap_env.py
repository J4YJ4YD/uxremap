"""Find xremap: where the program is, which version, and how it is run on this machine."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Optional

USUAL_PLACES = ("/usr/bin/xremap", "/usr/local/bin/xremap", "~/.cargo/bin/xremap", "~/.local/bin/xremap")
NOT_FOUND = ("xremap was not found. UXremap edits xremap's configuration; it does not replace xremap.\n"
             "Install the xremap build for your desktop (on Arch or CachyOS with KDE Plasma: the "
             "AUR package xremap-kde-bin). If it is installed somewhere unusual, start UXremap with "
             "--program /path/to/xremap.")


@dataclass
class XremapEnv:
    program: Optional[str] = None
    version: str = ""
    unit: Optional[str] = None
    config_paths: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    @property
    def found(self) -> bool:
        return self.program is not None

    @property
    def config_path(self) -> Optional[str]:
        return self.config_paths[0] if self.config_paths else None


def find_program(override: Optional[str] = None) -> Optional[str]:
    for cand in ([override] if override else []) + [shutil.which("xremap")] + [os.path.expanduser(p) for p in USUAL_PLACES]:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def parse_exec_start(line: str):
    """'ExecStart=/usr/bin/xremap --watch=device /path/config.yml' -> (program, flags, config paths)."""
    line = line.strip()
    if line.startswith("ExecStart="):
        line = line[len("ExecStart="):]
    parts = shlex.split(line.lstrip("-@+!"))
    if not parts:
        return None, [], []
    flags = [p for p in parts[1:] if p.startswith("-")]
    configs = [p for p in parts[1:] if not p.startswith("-") and p.endswith((".yml", ".yaml", ".toml", ".json"))]
    return parts[0], flags, configs


def program_version(program: Optional[str]) -> str:
    """'xremap 0.15.15', or "" if it cannot be run."""
    if not program:
        return ""
    try:
        return subprocess.run([program, "--version"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def detect(program_override: Optional[str] = None, unit: str = "xremap.service") -> XremapEnv:
    env = XremapEnv(program=find_program(program_override))
    if not env.found:
        env.problems.append(NOT_FOUND)
    else:
        try:
            env.version = subprocess.run([env.program, "--version"], capture_output=True, text=True,
                                         timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError) as e:
            env.problems.append(f"could not run {env.program}: {e}")
    try:
        cat = subprocess.run(["systemctl", "--user", "cat", unit], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        cat = None
    if cat is None or cat.returncode != 0:
        env.problems.append(f"no user service named {unit} was found; UXremap needs to know how xremap is started")
        return env
    env.unit = unit
    for line in cat.stdout.splitlines():
        if line.strip().startswith("ExecStart="):
            prog, env.flags, env.config_paths = parse_exec_start(line)
            if env.program is None and prog and os.path.isfile(prog):
                env.program = prog
    if not env.config_paths:
        env.problems.append(f"{unit} does not name a config file")
    if "--watch=device" not in env.flags and "--watch" not in env.flags:
        env.problems.append("the service does not watch for devices (--watch=device); a re-plugged mouse would stop working")
    return env
