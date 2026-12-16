"""The one test that uses the real systemd: UXremap's drop-in, reload, restart and undo, end to end.

It never touches the person's own xremap. A temporary user service with its own name is made in systemd's
runtime folder ($XDG_RUNTIME_DIR/systemd/user, emptied at logout), running the real xremap on no device:
`--device UXremap-no-such-device` matches nothing, so nothing is grabbed, and `--watch=device` keeps it
waiting instead of exiting. UXremap's real Sharing code then adds its file to that service (with and without
--mouse), and takes it away again. Before and after, it records the running xremap.service (PID, restarts,
held devices) and fingerprints of ~/.config/systemd/user, ~/.config/xremap and ~/.config/uxremap, and fails
if any of them changed. The temporary service and its files are removed at the end, whatever happened.

Run from the project folder, once per release:
    python3 tools/real_systemd_proof.py --run-on-this-machine
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from uxremap.applier import SystemdUserService, xremap_validator  # noqa: E402
from uxremap.dropin import is_ours  # noqa: E402
from uxremap.sandbox import TYPICAL  # noqa: E402
from uxremap.setup_state import THEIRS, SetupState, dropin_path  # noqa: E402
from uxremap.sharing import OFF, ON, Sharing, read_args  # noqa: E402

UNIT = "uxremap-proof-xremap.service"
NO_DEVICE = "UXremap-no-such-device"
XREMAP = "/usr/bin/xremap"
HOME = os.path.expanduser("~")
WATCHED = [os.path.join(HOME, ".config", d) for d in ("systemd/user", "xremap", "uxremap")]


def systemctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)


def show(unit: str, *props) -> dict:
    out = systemctl("show", unit, *[f"-p{p}" for p in props]).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def their_xremap() -> dict:
    """The person's own running xremap: must be identical before and after."""
    s = show("xremap.service", "MainPID", "NRestarts", "ActiveState")
    pid = s.get("MainPID", "0")
    held = set()
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
            if target.startswith("/dev/input/event"):
                held.add(target)
    except OSError:
        pass
    return {**s, "held": sorted(held)}


def fingerprint() -> dict:
    """Every file and link under the watched folders, with its content hash or link target."""
    out = {}
    for top in WATCHED:
        for root, dirs, files in os.walk(top):
            for name in dirs + files:
                p = os.path.join(root, name)
                if os.path.islink(p):
                    out[p] = "link -> " + os.readlink(p)
                elif os.path.isfile(p):
                    with open(p, "rb") as f:
                        out[p] = hashlib.sha256(f.read()).hexdigest()
                else:
                    out[p] = "dir"
    return out


def wait_active(unit: str, seconds: float = 5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if show(unit, "ActiveState").get("ActiveState") == "active":
            return True
        time.sleep(0.1)
    return False


def main() -> int:
    if "--run-on-this-machine" not in sys.argv:
        print(__doc__)
        return 2
    if UNIT == "xremap.service" or systemctl("cat", UNIT).returncode == 0:
        print(f"refusing: a service named {UNIT} already exists")
        return 2
    runtime = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "systemd", "user")
    made_runtime = not os.path.isdir(runtime)
    unit_file = os.path.join(runtime, UNIT)
    work = tempfile.mkdtemp(prefix="uxremap-proof-")
    theirs, ours = os.path.join(work, "their-config.yml"), os.path.join(work, "uxremap", "xremap.yml")
    with open(theirs, "w", encoding="utf-8") as f:
        f.write(TYPICAL)
    base_line = f"{XREMAP} --watch=device --device {NO_DEVICE} {theirs}"
    failures, steps = [], []

    def check(ok: bool, what: str):
        steps.append(("ok  " if ok else "FAIL") + " " + what)
        if not ok:
            failures.append(what)

    before_xremap, before_files = their_xremap(), fingerprint()
    service = SystemdUserService(UNIT)
    try:
        os.makedirs(runtime, exist_ok=True)
        with open(unit_file, "w", encoding="utf-8") as f:
            f.write(f"[Unit]\nDescription=UXremap proof (temporary, removed by the proof; safe to delete)\n\n"
                    f"[Service]\nExecStart={base_line}\n")
        systemctl("daemon-reload")
        systemctl("start", UNIT)
        check(wait_active(UNIT), "the temporary service runs xremap on no device")
        check(ours not in read_args(service.main_pid()), "before: UXremap's file is not on its command line")
        for add_mouse in (False, True):
            state = SetupState(THEIRS, unit=UNIT, base_line=base_line, configs=[theirs])
            sharing = Sharing(state, ours, service, xremap_validator(XREMAP, before=[theirs]), add_mouse=add_mouse,
                              unit_dir=runtime)
            label = "with --mouse" if add_mouse else "without --mouse"
            r = sharing.turn_on()
            check(r.status == ON, f"turn on {label}: {r.status}, {r.detail}")
            path = dropin_path(UNIT, runtime)
            with open(path, encoding="utf-8") as f:
                check(is_ours(f.read()), f"{label}: the drop-in is UXremap's ({path})")
            check(path in show(UNIT, "DropInPaths").get("DropInPaths", ""), f"{label}: systemd reads the drop-in")
            args = read_args(service.main_pid())
            check(theirs in args and ours in args and args.index(theirs) < args.index(ours),
                  f"{label}: xremap runs their config first, then UXremap's: {' '.join(args)}")
            check(("--mouse" in args) == add_mouse, f"{label}: --mouse is there only when asked")
            check(show(UNIT, "NRestarts").get("NRestarts") == "0", f"{label}: no automatic restarts")
            r = sharing.turn_off()
            check(r.status == OFF, f"turn off {label}: {r.status}, {r.detail}")
            check(not os.path.exists(path) and not os.path.exists(os.path.dirname(path)),
                  f"{label}: the drop-in and its folder are gone")
            check(ours not in read_args(service.main_pid()) and wait_active(UNIT),
                  f"{label}: xremap runs exactly as before, still up")
    finally:
        systemctl("stop", UNIT)
        for p in (dropin_path(UNIT, runtime), unit_file):
            if os.path.exists(p):
                os.remove(p)
        drop_dir = os.path.dirname(dropin_path(UNIT, runtime))
        if os.path.isdir(drop_dir) and not os.listdir(drop_dir):
            os.rmdir(drop_dir)
        if made_runtime and os.path.isdir(runtime) and not os.listdir(runtime):
            os.rmdir(runtime)
        systemctl("daemon-reload")
        systemctl("reset-failed", UNIT)
        for name in ("uxremap/xremap.yml", "their-config.yml"):
            if os.path.exists(os.path.join(work, name)):
                os.remove(os.path.join(work, name))
        for d in (os.path.join(work, "uxremap"), work):
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
    check(systemctl("cat", UNIT).returncode != 0, "the temporary service is gone")
    check(their_xremap() == before_xremap, f"your own xremap untouched: {before_xremap}")
    check(fingerprint() == before_files, f"nothing under {', '.join(WATCHED)} changed ({len(before_files)} entries)")
    print("\n".join(steps))
    print(f"\n{'PROOF PASSED' if not failures else 'PROOF FAILED: ' + '; '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
