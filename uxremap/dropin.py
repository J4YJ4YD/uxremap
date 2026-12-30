"""The systemd drop-in that adds UXremap's own file after the person's config. Text only: nothing here
touches the disk. The person's start line is kept exactly as typed; UXremap only appends to it.
"""
from __future__ import annotations

import os
import re
from typing import Optional

DROPIN_NAME = "uxremap.conf"
MARK = "# Made by UXremap."
BUILT_FROM = "# uxremap-built-from: "
PREFIX_CHARS = "@-:+!|"
_SPECIAL = re.compile(r"""[\s"'\\;]""")


class CannotShare(Exception):
    """The start line is one UXremap will not rewrite by itself; the person is shown what to add instead."""


def tokens(line: str) -> list:
    """Split a systemd command line into (start, end, value) words: quotes group, a backslash escapes."""
    out, i, n = [], 0, len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        start, value, quote = i, [], None
        while i < n and (quote or not line[i].isspace()):
            c = line[i]
            if c == "\\" and i + 1 < n:
                value.append(line[i + 1])
                i += 2
                continue
            if quote and c == quote:
                quote = None
            elif not quote and c in "\"'":
                quote = c
            else:
                value.append(c)
            i += 1
        if quote:
            raise CannotShare("the start line has a quote that is never closed")
        out.append((start, i, "".join(value)))
    return out


def args_of(line: str) -> list:
    """The words of the line as xremap receives them; the first loses systemd's prefix characters."""
    words = [t[2] for t in tokens(line)]
    if words:
        words[0] = words[0].lstrip(PREFIX_CHARS)
    return words


def quote(path: str) -> str:
    """One word for a systemd line: % and $ doubled (specifiers and variables), quoted if needed."""
    s = path.replace("%", "%%").replace("$", "$$")
    if _SPECIAL.search(s):
        s = '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def xremap_word(line: str) -> int:
    """Index of the word that runs xremap (the line may start with env or a wrapper)."""
    for i, word in enumerate(args_of(line)):
        if os.path.basename(word) == "xremap":
            return i
    raise CannotShare("the start line does not run a program named xremap directly")


def build_line(base: str, our_path: str, add_mouse: bool) -> str:
    """The person's line, exactly, with --mouse after the xremap word if needed and UXremap's file at the end."""
    words = tokens(base)
    if any(w[2] == our_path for w in words):
        raise CannotShare("the start line already names UXremap's file")
    at = xremap_word(base)
    line = base.rstrip()
    if add_mouse and "--mouse" not in args_of(base):
        cut = words[at][1]
        line = line[:cut] + " --mouse" + line[cut:]
    return f"{line} {quote(our_path)}"


def build_dropin(base: str, our_path: str, add_mouse: bool) -> str:
    return (f"{MARK} It adds UXremap's own config after yours; your own files are untouched.\n"
            "# To undo: delete this file, then run systemctl --user daemon-reload and restart the service.\n"
            f"{BUILT_FROM}{base}\n"
            "[Service]\n"
            "ExecStart=\n"
            f"ExecStart={build_line(base, our_path, add_mouse)}\n")


def is_ours(text: str) -> bool:
    return text.startswith(MARK)


def built_from(text: str) -> Optional[str]:
    """The start line a drop-in of ours was made from; None if the file is not one of ours."""
    if not is_ours(text):
        return None
    for line in text.splitlines():
        if line.startswith(BUILT_FROM):
            return line[len(BUILT_FROM):]
    return None


def exec_starts(unit_texts: list) -> list:
    """The ExecStart lines in force after the unit file and its drop-ins, in systemd's order.
    An empty 'ExecStart=' clears the list, as systemd does; a trailing backslash joins lines."""
    lines = []
    for text in unit_texts:
        section, pending = None, ""
        for raw in text.splitlines():
            if pending:
                raw, pending = pending + " " + raw.strip(), ""
            if raw.rstrip().endswith("\\"):
                pending = raw.rstrip()[:-1].rstrip()
                continue
            s = raw.strip()
            if not s or s[0] in "#;":
                continue
            if s.startswith("[") and s.endswith("]"):
                section = s[1:-1]
                continue
            if section != "Service" or "=" not in s:
                continue
            key, value = (p.strip() for p in s.split("=", 1))
            if key == "ExecStart":
                lines = [] if not value else lines + [value]
    return lines


def configs_of(line: str) -> list:
    """The config files on a start line: words after the xremap word that are not flags or flag values.
    [] for a line UXremap cannot read (no xremap word, a quote never closed)."""
    try:
        words = args_of(line)
        at = xremap_word(line)
    except CannotShare:
        return []
    out, skip = [], False
    for w in words[at + 1:]:
        if skip:
            skip = False
            continue
        if w.startswith("-"):
            skip = w in VALUE_FLAGS
            continue
        out.append(w)
    return out


# xremap 0.15.15 flags that take a separate value word ('--device NAME'); --watch requires '='.
VALUE_FLAGS = {"--device", "--ignore", "--output-device-name", "--vendor", "--product", "--desktop", "--completions"}
