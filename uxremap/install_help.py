"""What to run to install xremap, and to let it run without sudo. UXremap shows these; the person runs them.

Sources, checked 2026-12-15: the AUR package list, the community Copr (blakegardner/xremap), the
community apt repository (BlakeGardner/xremap-debian, README) and xremap's doc/running_without_sudo.md.
"""
from __future__ import annotations

import os
import shutil

RELEASES = "https://github.com/xremap/xremap/releases"
WITHOUT_SUDO = "https://github.com/xremap/xremap/blob/master/doc/running_without_sudo.md"

AUR_BY_DESKTOP = (("kde", "xremap-kde-bin"), ("plasma", "xremap-kde-bin"), ("gnome", "xremap-gnome-bin"),
                  ("hyprland", "xremap-hypr-bin"), ("niri", "xremap-niri-bin"), ("cosmic", "xremap-cosmic-bin"),
                  ("sway", "xremap-wlroots-bin"), ("wlroots", "xremap-wlroots-bin"))


def os_release(path: str = "/etc/os-release") -> dict:
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, v = line.rstrip("\n").split("=", 1)
                    out[k] = v.strip().strip('"')
    except OSError:
        pass
    return out


def family(release: dict) -> str:
    ids = {release.get("ID", "").lower(), *release.get("ID_LIKE", "").lower().split()}
    for fam in ("arch", "fedora", "debian", "ubuntu"):
        if fam in ids:
            return "debian" if fam == "ubuntu" else fam
    return "other"


def aur_package(desktop: str, session_type: str) -> str:
    d = desktop.lower()
    for key, pkg in AUR_BY_DESKTOP:
        if key in d:
            return pkg
    return "xremap-x11-bin" if session_type.lower() == "x11" else "xremap-kde-bin"


def install_steps(release: dict, desktop: str = None, session_type: str = None, which=shutil.which) -> tuple:
    """(intro, [commands], link). Commands are shown to copy; UXremap never runs them."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") if desktop is None else desktop
    session_type = os.environ.get("XDG_SESSION_TYPE", "") if session_type is None else session_type
    fam = family(release)
    if fam == "arch":
        pkg = aur_package(desktop, session_type)
        helper = next((h for h in ("paru", "yay") if which(h)), None)
        if helper:
            return (f"xremap is in the AUR. For your desktop the package is {pkg}.", [f"{helper} -S {pkg}"],
                    "https://aur.archlinux.org/packages?K=xremap")
        return (f"xremap is in the AUR as {pkg}. Without an AUR helper, build it with makepkg:",
                [f"git clone https://aur.archlinux.org/{pkg}.git", f"cd {pkg} && makepkg -si"],
                "https://aur.archlinux.org/packages?K=xremap")
    if fam == "fedora":
        return ("xremap is in a community Copr repository.",
                ["sudo dnf copr enable blakegardner/xremap", "sudo dnf install xremap"],
                "https://copr.fedorainfracloud.org/coprs/blakegardner/xremap/")
    if fam == "debian":
        return ("xremap is in a community apt repository. It also installs the input permissions for you.",
                ["sudo install -d -m 0755 /etc/apt/keyrings",
                 "curl -fsSL https://blakegardner.github.io/xremap-debian/xremap-archive-keyring.gpg | "
                 "sudo tee /etc/apt/keyrings/xremap-archive-keyring.gpg > /dev/null",
                 'echo "deb [signed-by=/etc/apt/keyrings/xremap-archive-keyring.gpg] '
                 'https://blakegardner.github.io/xremap-debian stable main" | '
                 "sudo tee /etc/apt/sources.list.d/xremap.list",
                 "sudo apt update", "sudo apt install xremap-full"],
                "https://github.com/BlakeGardner/xremap-debian")
    return ("Download xremap from its release page: one program file, no other requirements. "
            "Pick the build for your desktop (or the full build), then put it in a folder on your PATH, "
            "such as ~/.local/bin.", [], RELEASES)


def access_steps() -> tuple:
    """(intro, [commands], caution, link), from xremap's running_without_sudo.md."""
    return ("xremap needs to read your input devices and make a virtual one, without sudo. "
            "These one-time steps from xremap's own guide allow that:",
            ["sudo gpasswd -a $USER input",
             "echo 'KERNEL==\"uinput\", GROUP=\"input\", TAG+=\"uaccess\", MODE:=\"0660\", "
             "OPTIONS+=\"static_node=uinput\"' | sudo tee /etc/udev/rules.d/99-input.rules",
             "echo uinput | sudo tee /etc/modules-load.d/uinput.conf"],
            "Then restart the computer; xremap's guide says that is usually the only way the change takes "
            "effect. Know what this allows: programs running as you can read every key you type (a keylogging "
            "risk), and the remapping stays on while the screen is locked.",
            WITHOUT_SUDO)
