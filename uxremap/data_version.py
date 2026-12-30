"""UXremap's own data across versions: never lost, and never written by a UXremap that does not understand it.

profiles.json carries a "version" (model.SCHEMA_VERSION):
- the same as this UXremap: read as it is;
- older: copied aside first (profiles.v<old>.json, never over an existing copy, checked byte for byte), then
  converted one step at a time with MIGRATIONS and written. No copy, no conversion: it is shown read-only;
- newer: shown read-only and never written. If this UXremap cannot even read it, it says so and stops.
A conversion runs in memory first, so one that fails changes nothing.

Only UXremap's own files are ever converted. xremap's config, service and the person's own files are not
touched here.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass

from . import model
from .model import Project, save_project

# version n -> a function taking profiles data of version n and returning version n + 1. Empty while
# there has only been one format. Each step is added with a test that opens a saved file of version n.
MIGRATIONS: dict = {}


class NewerData(ValueError):
    """Data from a newer UXremap: this one must not write it."""

    def __init__(self, version):
        self.version = version
        super().__init__(f"made by a newer UXremap (format {version}; this one reads format {model.SCHEMA_VERSION})")


@dataclass
class Opened:
    project: Project
    read_only: str = ""      # why nothing may be written, or ""
    note: str = ""           # what happened at opening, for the status line


def upgrade_dict(d: dict) -> dict:
    """Profiles data converted to this UXremap's format, in memory. Raises NewerData or ValueError."""
    version = d.get("version")
    if not isinstance(version, int) or version < 1:
        raise ValueError(f"the profiles have no usable format number ({version!r})")
    if version > model.SCHEMA_VERSION:
        raise NewerData(version)
    while version < model.SCHEMA_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            raise ValueError(f"this UXremap has no way to convert profiles from format {version}")
        d = step(json.loads(json.dumps(d)))       # each step gets its own copy
        version += 1
        d["version"] = version
    return d


def aside_path(path: str, version: int) -> str:
    """profiles.json -> profiles.v1.json, or profiles.v1-2.json if that is taken (an earlier copy stays)."""
    stem, ext = os.path.splitext(path)
    candidate, n = f"{stem}.v{version}{ext}", 2
    while os.path.exists(candidate):
        candidate, n = f"{stem}.v{version}-{n}{ext}", n + 1
    return candidate


def copy_aside(path: str, version: int) -> str:
    aside = aside_path(path, version)
    shutil.copy2(path, aside)
    with open(path, "rb") as a, open(aside, "rb") as b:
        if a.read() != b.read():
            raise OSError(f"the copy {os.path.basename(aside)} does not match the original")
    return aside


def open_profiles(path: str) -> Opened:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict):
        raise ValueError(f"{os.path.basename(path)} is not a set of profiles (not a JSON object)")
    version = d.get("version")
    current = model.SCHEMA_VERSION
    if isinstance(version, int) and version > current:
        try:
            project = Project.from_dict({**d, "version": current})
        except (KeyError, TypeError, ValueError, AttributeError):
            raise RuntimeError(f"Your profiles were made by a newer UXremap (format {version}); this one reads "
                               f"format {current} and cannot show them. Nothing was changed. Update UXremap to "
                               "open them.") from None
        project.version = version
        return Opened(project, read_only=f"Your profiles were made by a newer UXremap (format {version}; this one "
                                         f"reads format {current}). They are shown but never written here: update "
                                         "UXremap to change them.")
    try:
        project = Project.from_dict(d if version == current else upgrade_dict(d))   # in memory: nothing written yet
    except (TypeError, AttributeError) as e:            # a field of the wrong kind: the start-up says it cannot read them
        raise ValueError(f"{os.path.basename(path)} is damaged ({e})") from None
    if version == current:
        return Opened(project)
    try:
        aside = copy_aside(path, version)
    except OSError as e:
        return Opened(project, read_only=f"Your profiles are from an older UXremap (format {version}). They could "
                                         f"not be copied aside before converting ({e}), so they were not converted "
                                         "and are shown read-only.")
    save_project(path, project)
    return Opened(project, note=f"Your profiles were converted from an older UXremap's format ({version} to "
                                f"{current}); the old file is kept as {os.path.basename(aside)}.")


def peek_device_id(path: str) -> str:
    """Which mouse the profiles are for, without converting or judging the rest."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict) or not isinstance(d.get("device_id"), str):
        raise ValueError(f"{os.path.basename(path)} does not say which mouse it is for")
    return d["device_id"]
