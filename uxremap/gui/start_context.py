"""What the first start works on: the real machine, or a sandbox world. The screens only talk to this."""
from __future__ import annotations

import os
from typing import Optional

from ..applier import SystemdUserService, xremap_validator
from ..input_devices import read_devices
from ..model import DEFAULT_DATA_DIR
from ..sandbox import SandboxWorld
from ..setup_state import OUR_CONFIG, USER_UNIT_DIR, classify, gather, live_for
from ..sharing import read_args
from ..xremap_env import find_program


class RealMachine:
    sandbox = False

    def __init__(self, program: Optional[str] = None):
        self.program_override = program
        self.our_config, self.data_dir, self.unit_dir = OUR_CONFIG, DEFAULT_DATA_DIR, USER_UNIT_DIR
        self.args_of_pid, self.settle = read_args, 3.0
        self.facts = None

    def state(self):
        self.facts = gather(self.program_override)
        return classify(self.facts, self.our_config)

    @property
    def program(self):
        return self.facts.program if self.facts else find_program(self.program_override)

    def service_for(self, unit: str):
        return SystemdUserService(unit)

    def validator(self, before=()):
        return xremap_validator(self.program, before=before)

    def live(self, state):
        return live_for(state, self.our_config, self.program)

    def devices(self):
        return read_devices()

    def check_again(self):
        pass                                    # the real machine is simply read again


class SandboxMachine:
    sandbox = True

    def __init__(self, folder: str, scenario: str, program: Optional[str] = None):
        self.world = SandboxWorld(folder, scenario, find_program(program))
        self.our_config, self.data_dir, self.unit_dir = self.world.our_config, self.world.data_dir, self.world.unit_dir
        self.args_of_pid, self.settle = self.world.service.args_of_pid, 0.0

    def state(self):
        return classify(self.world.facts(), self.our_config)

    @property
    def program(self):
        return self.world.program or "/usr/bin/xremap"

    def service_for(self, unit: str):
        return self.world.service

    def validator(self, before=()):
        if not self.world.program:
            return lambda path: (True, "no xremap here to check with")
        return xremap_validator(self.world.program, before=before)

    def live(self, state):
        return live_for(state, self.our_config, self.program, service_for=lambda unit: self.world.service,
                        unit_dir=self.unit_dir, trash_dir=os.path.join(self.world.root, "Trash"))

    def devices(self):
        return read_devices()

    def check_again(self):
        self.world.check_again()

    def describe(self) -> str:
        return f"sandbox ({self.world.scenario}) in {self.world.root}"


def profiles_exist(ctx) -> bool:
    return os.path.exists(os.path.join(ctx.data_dir, "profiles.json"))
