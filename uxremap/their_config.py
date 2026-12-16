"""The person's own xremap config, read and never written: which mouse controls their rules already claim.

Their file is loaded before UXremap's, so for the same control their rule wins wherever it applies
(xremap: modmap acts before keymap; in each, the first rule that matches wins). UXremap shows that
on the picture instead of fighting it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from .input_devices import matches
from .model import canonical_signal

EVERYWHERE, SOMETIMES, OTHER_DEVICE = "everywhere", "sometimes", "other-device"
UNREAD_RULES = ("experimental_map",)     # rules UXremap does not read; the other top-level keys are settings


class Unreadable(Exception):
    """Their file is not YAML UXremap can read. Nothing is written; the person is told why."""


@dataclass
class Claim:
    signal: str
    scope: str                      # EVERYWHERE, SOMETIMES or OTHER_DEVICE
    where: str                      # 'modmap "Caps"' / 'keymap "Firefox"': the block, for the person to find it
    action: str                     # what their rule does, as written
    why: list = field(default_factory=list)     # the conditions, in words: "in Firefox", "with C held"


@dataclass
class TheirConfig:
    path: str
    claims: list = field(default_factory=list)
    rule_count: int = 0
    notes: list = field(default_factory=list)

    def for_signal(self, signal: str) -> list:
        return [c for c in self.claims if c.signal == signal and c.scope != OTHER_DEVICE]

    def owns(self, signal: str) -> bool:
        """Their rule fires for this control in every window: UXremap cannot manage it."""
        return any(c.scope == EVERYWHERE for c in self.for_signal(signal))


def _as_list(v) -> list:
    return v if isinstance(v, list) else [v]


def _gate_words(block: dict, key: str, label: str) -> list:
    g = block.get(key)
    if not isinstance(g, dict):
        return []
    out = []
    if "only" in g:
        out.append(f"{label} {', '.join(map(str, _as_list(g['only'])))}")
    if "not" in g:
        out.append(f"{label} anything but {', '.join(map(str, _as_list(g['not'])))}")
    return out


def _device_scope(block: dict, mouse_nodes: list):
    """(applies, words): does the block's device gate take this mouse? Unknown nodes count as 'maybe'."""
    g = block.get("device")
    if not isinstance(g, dict):
        return True, []
    only, deny = [str(x) for x in _as_list(g.get("only", []))], [str(x) for x in _as_list(g.get("not", []))]
    if not mouse_nodes:
        return True, [f"on device {', '.join(only)}" if only else f"on devices but {', '.join(deny)}"]
    hit = lambda filters: any(matches(n, f) for n in mouse_nodes for f in filters)
    if (only and not hit(only)) or (deny and hit(deny)):
        return False, []
    return True, []


def _resolve(trigger: str, aliases: dict):
    """'C-M-BTN_SIDE' -> ('BTN_SIDE', ['C', 'M']). The last word is the key; xremap key names have no '-'."""
    words = str(trigger).split("-")
    key, mods = words[-1], words[:-1]
    key = aliases.get(key, aliases.get(key.lower(), key))
    return canonical_signal(key), mods


def read_their_config(path: str, text: str, signals: list, mouse_nodes: list = ()) -> TheirConfig:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise Unreadable(f"{path} is not valid YAML: {e}") from None
    data = data or {}
    if not isinstance(data, dict):
        raise Unreadable(f"{path} is not a mapping at the top level")
    out = TheirConfig(path=path)
    wanted = set(signals)
    raw_aliases = data.get("key_aliases")      # newer xremap versions only
    aliases = {str(k): str(v) for k, v in raw_aliases.items()} if isinstance(raw_aliases, dict) else {}
    unread = [k for k in UNREAD_RULES if data.get(k)]
    if unread:
        out.notes.append(f"rules UXremap does not read, so they are not shown on the picture (they still work): "
                         f"{', '.join(unread)}")
    for vm in _as_list(data.get("virtual_modifiers") or []):
        sig, _ = _resolve(vm, aliases)
        if sig in wanted:
            out.claims.append(Claim(sig, EVERYWHERE, "virtual_modifiers", "a modifier",
                                    ["your config uses it as a modifier key"]))
    for section in ("modmap", "keymap"):
        for i, block in enumerate(_as_list(data.get(section) or [])):
            if not isinstance(block, dict):
                continue
            remap = block.get("remap") if isinstance(block.get("remap"), dict) else {}
            out.rule_count += len(remap)
            where = f'{section} "{block["name"]}"' if block.get("name") else f"{section} block {i + 1}"
            applies, dev_words = _device_scope(block, mouse_nodes)
            conditions = (_gate_words(block, "application", "in") + _gate_words(block, "window", "in windows")
                          + dev_words)
            if block.get("mode") is not None:
                conditions.append(f"in mode {', '.join(map(str, _as_list(block['mode'])))}")
            for trigger, action in remap.items():
                sig, mods = _resolve(trigger, aliases)
                if sig not in wanted:
                    continue
                why = conditions + ([f"with {'-'.join(mods)} held"] if mods and section == "keymap" else [])
                scope = OTHER_DEVICE if not applies else (SOMETIMES if why else EVERYWHERE)
                out.claims.append(Claim(sig, scope, where, _say(action), why))
    return out


def _say(action) -> str:
    if isinstance(action, dict):
        if "launch" in action:
            return "runs " + " ".join(map(str, _as_list(action["launch"])))
        if "remap" in action:
            return "starts a key sequence"
        return ", ".join(f"{k}: {v}" for k, v in action.items())
    if isinstance(action, list):
        return " then ".join(map(str, action)) if action else "nothing (disabled)"
    return "nothing (disabled)" if action is None else str(action)
