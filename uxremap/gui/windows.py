"""What windows xremap has seen, which one is live, and what is open right now."""
from __future__ import annotations

import re
import subprocess

_LINE = re.compile(r"active window: caption: '(.*)', class: '(.*)'\s*$")

# Window classes that many games share, so the class alone cannot tell one game from another:
# every game inside gamescope reports 'gamescope', and Proton names the window of every game it runs
# without a Steam app id (Heroic, Lutris, a launcher's own entry) 'steam_app_default'.
SHARED_CLASSES = {"gamescope", "steam_app_default"}


def parse_journal(text: str) -> list:
    """[(caption, class)] in the order xremap reported them."""
    out = []
    for line in text.splitlines():
        m = _LINE.search(line)
        if m:
            out.append((m.group(1), m.group(2)))
    return out


def seen_windows(unit: str = "xremap.service", lines: int = 4000) -> list:
    try:
        r = subprocess.run(["journalctl", "--user", "-u", unit, "-b", "-o", "cat", "--no-pager", "-n", str(lines)],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_journal(r.stdout)


def classes_seen(unit: str = "xremap.service", since: str = "-30d") -> list:
    """Every window class xremap has reported in the last month, for naming an app's windows."""
    try:
        r = subprocess.run(["journalctl", "--user", "-u", unit, "--since", since, "-o", "cat", "--no-pager"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted({cls for _cap, cls in parse_journal(r.stdout)})


def value_matches(value: str, text: str) -> bool:
    """xremap's rule: a plain string must equal the name; /.../ is a regular expression."""
    if len(value) >= 2 and value.startswith("/") and value.endswith("/"):
        try:
            return re.search(value[1:-1], text) is not None
        except re.error:
            return False
    return value == text


def target_matches(target, caption: str, wm_class: str) -> bool:
    if target is None:
        return False
    text = wm_class if target.match == "class" else caption
    return any(value_matches(v, text) for v in target.values)


def was_seen(target, windows: list) -> bool:
    return any(target_matches(target, cap, cls) for cap, cls in windows)


def live_profile(project, windows: list):
    """The profile xremap is applying now: the first enabled game whose window has focus, else Desktop."""
    if windows:
        cap, cls = windows[-1]
        for p in project.games:
            if p.enabled and p.assignments and target_matches(p.target, cap, cls):
                return p
    return project.desktop


def distinct_recent(windows: list, limit: int = 12, by_title=SHARED_CLASSES) -> list:
    """Most recently focused first, each window once: the list offered by 'Pick window'. One entry per class,
    except for classes many games share (by_title), where each title is its own entry: every Heroic game
    reports steam_app_default, and an earlier one must still be pickable."""
    out, have = [], set()
    for cap, cls in reversed(windows):
        key = (cls, cap) if cls in by_title else cls
        if cls and key not in have:
            have.add(key)
            out.append((cap, cls))
        if len(out) >= limit:
            break
    return out
