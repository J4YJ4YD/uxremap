"""Command line: the engine's checks, and the window. The checks only read the live setup."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile

from .applier import xremap_validator
from .generator import UnsupportedConfig, generate, import_config, same_meaning
from .model import Device, load_device
from .sandbox import SCENARIOS
from .xremap_env import detect


def _device(dev_id: str) -> Device:
    return load_device(dev_id)          # the user's own layout from the setup screen, else the shipped one


def cmd_env(args) -> int:
    env = detect(args.program)
    print(f"program : {env.program or 'NOT FOUND'}")
    print(f"version : {env.version or '-'}")
    print(f"service : {env.unit or 'NOT FOUND'}")
    print(f"config  : {', '.join(env.config_paths) or '-'}")
    print(f"flags   : {' '.join(env.flags) or '-'}")
    for p in env.problems:
        print(f"problem : {p}")
    return 0 if env.found and env.unit and not env.problems else 1


def cmd_check_import(args) -> int:
    env = detect(args.program)
    path = args.config or env.config_path
    if not path:
        print("no config file to read")
        return 1
    with open(path, encoding="utf-8") as f:
        text = f.read()
    dev = _device(args.device)
    try:
        project, notes = import_config(text, dev)
    except UnsupportedConfig as e:
        print("UXremap would NOT take this file over:")
        for r in e.reasons:
            print("  -", r)
        return 2
    print(f"read {path}")
    for p in project.profiles:
        state = "on " if p.enabled else "off"
        where = f" -> {p.target.match} {p.target.values}" if p.target else ""
        print(f"  [{state}] {p.kind:7} {p.name}{where}")
        for sig, act in p.assignments.items():
            what = act.keys or act.sequence or act.argv
            print(f"           {sig:12} {act.type:8} {what}" + (f"   # {act.note}" if act.note else ""))
    for n in notes:
        print("note:", n)
    out = generate(project, dev, include_passthrough=bool(project.settings.get("passthrough")))
    same, why = same_meaning(text, out)
    print("round trip:", "SAME MEANING" if same else "DIFFERENT")
    if not same:
        print(why)
    if env.found:
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False, encoding="utf-8") as f:
            f.write(out)
        try:
            ok, msg = xremap_validator(env.program)(f.name)
        finally:
            os.remove(f.name)
        print("xremap says of the regenerated file:", msg or ("valid" if ok else "invalid"))
        same = same and ok
    if args.show:
        print("--- what UXremap would write ---")
        print(out, end="")
    return 0 if same else 3


def cmd_check_setup(args) -> int:
    """Which first-start case this machine is in, and what the person's own config claims. Reads only."""
    from .input_devices import mouse_plan, nodes_for, read_devices
    from .setup_state import OUR_CONFIG, THEIRS, SHARED, SHARED_STALE, classify, gather
    from .their_config import Unreadable, read_their_config
    st = classify(gather(args.program, args.unit))
    print(f"case    : {st.case}")
    print(f"service : {st.unit or '-'}" + ("" if st.running or not st.unit else " (not running)"))
    print(f"start   : {st.base_line or '-'}")
    print(f"configs : {', '.join(st.configs) or '-'}")
    if st.dropin_path:
        print(f"drop-in : {st.dropin_path}")
    for w in st.why:
        print(f"why     : {w}")
    dev = _device(args.device)
    nodes = nodes_for(dev.usb, read_devices())
    if st.base_line:
        from .dropin import CannotShare, args_of
        try:
            plan, why = mouse_plan(nodes, args_of(st.base_line))
            print(f"mouse   : {plan}: {why}")
        except CannotShare as e:
            print(f"mouse   : unknown: {e}")
    if st.case in (THEIRS, SHARED, SHARED_STALE):
        print(f"UXremap's own file would be: {OUR_CONFIG}")
        for path in st.configs:
            if path == OUR_CONFIG:
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    theirs = read_their_config(path, f.read(), dev.signals(), nodes)
            except (OSError, Unreadable) as e:
                print(f"could not read {path}: {e}")
                return 1
            print(f"{path}: {theirs.rule_count} rules, untouched")
            for c in theirs.claims:
                print(f"  {c.signal:12} {c.scope:12} {c.where}: {c.action}" + (f" ({'; '.join(c.why)})" if c.why else ""))
            for n in theirs.notes:
                print(f"  note: {n}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="uxremap", description="UXremap: per-game mouse button profiles for xremap. "
                                 "env, check-import and check-setup only read; gui opens the editor.")
    ap.add_argument("--program", help="path to xremap, if it is not on the PATH")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("env", help="find xremap and how it is run").set_defaults(fn=cmd_env)
    ci = sub.add_parser("check-import", help="read a config, regenerate it, and compare meanings (writes nothing)")
    ci.add_argument("config", nargs="?", help="default: the config the xremap service uses")
    ci.add_argument("--device", default="g604")
    ci.add_argument("--show", action="store_true", help="print the regenerated file")
    ci.set_defaults(fn=cmd_check_import)
    cs = sub.add_parser("check-setup", help="how xremap is set up here, and what your own config claims (writes nothing)")
    cs.add_argument("--device", default="g604")
    cs.add_argument("--unit", default="xremap.service", help="the user service to look at if no xremap is running")
    cs.set_defaults(fn=cmd_check_setup)
    g = sub.add_parser("gui", help="open the window")
    g.add_argument("--practice", action="store_true", help="work on a scratch copy; the real config is not changed")
    g.add_argument("--sandbox", metavar="FOLDER",
                   help="act as someone else on a pretend machine kept in FOLDER (its own data, services and "
                        "config); the real setup is neither read nor written, and systemd is never touched")
    g.add_argument("--scenario", default="new-user", choices=SCENARIOS,
                   help="with --sandbox: who to act as (default new-user; existing-user has a config of their own)")
    g.set_defaults(fn=lambda a: __import__("uxremap.gui.app", fromlist=["run"]).run(a.practice, a.program, a.sandbox,
                                                                                      a.scenario))
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
