# UXremap

A window for editing [xremap](https://github.com/xremap/xremap)'s mouse buttons, so you never open the config file by hand. You get a desktop profile, plus one profile per game that takes over while that game's window is in front.

UXremap edits xremap's configuration. It does not replace xremap: xremap still does the remapping.

A hobby project, maintained as time permits. Bug reports and feature requests are welcome; replies may take a while. What's planned: [ROADMAP.md](ROADMAP.md).

![A game profile: UXremap's drawing of a G604-style mouse with each button's key beside it, the profile list on the left, the selected button's choices on the right](screenshots/game-profile.png)

| If you already use xremap | Setting up the mouse |
|---|---|
| ![The first start for someone with their own xremap config: it shows the one small file UXremap adds, and how to undo it](screenshots/first-start.png) | ![The mouse setup screen: drag each dot onto its button; Learn listens for a real press](screenshots/setup-mouse.png) |

*The mouse in these pictures is not a photo. It is a plain drawing that UXremap draws itself, laid out like a Logitech G604, the one mouse UXremap ships a layout for. For any other mouse, the setup screen lets you add its buttons, drag each one into place and choose a picture of your own mouse. Pictures taken in UXremap's sandbox, with made-up profiles.*

## Getting started

1. **Get UXremap and what it needs.** Download or clone this folder, then install Python's PySide6 and PyYAML: `pip install -r requirements.txt`, or your distribution's packages (on Arch: `pyside6`, `python-yaml`).
2. **Start it** from this folder with `python3 -m uxremap gui`. To look around first, `python3 -m uxremap gui --sandbox ~/ux-test` acts as a brand-new user on a pretend machine and changes nothing real.
3. **Let the first start get xremap ready.** UXremap looks at how xremap is set up on your computer and shows one screen for what it finds: how to install xremap if it is missing, the one-time permission steps from xremap's guide if it cannot see your mouse, or the small file it would add to start xremap. Nothing is changed until you press the button on that screen, and each screen says how to undo it.
4. **Pick your mouse.** A mouse UXremap knows (so far, the Logitech G604) comes with its layout ready. Any other mouse starts with the buttons it reports; arrange them in **Set up the mouse…**.
5. **Make a game profile.** Press **New** under the profile list and type the game's name. Start the game, click into it, then come back, press **Pick window** and choose the game's window.
6. **Make sure the profile is ticked.** Only a ticked profile is used. Picking a window ticks it for you; an unticked profile says "Off: tick it in the list to use it".
7. **Assign the buttons.** Double-click a button in the picture, then press the key or combination it should send. Buttons you leave alone keep what they do on the desktop.
8. **Press Save.** xremap checks the new config before anything changes, and the status line says what will not take effect and why (for example, a profile that is not ticked).

## If you already use xremap

Your own config stays exactly as it is: UXremap only reads it. UXremap writes its mouse profiles to a file of its own, `~/.config/uxremap/xremap.yml`, and adds it to your xremap service after your config, with a small systemd drop-in file next to your service file. Your keyboard remaps and other settings keep working. Where your config already sets a mouse button, yours wins, and UXremap marks that button so you can see why.

**Stop using UXremap…** in the main window undoes this: the drop-in is removed and xremap runs exactly as you set it up. UXremap's profiles stay in `~/.config/uxremap/` in case you come back.

If xremap is started some other way (a system service, sudo or a script), UXremap does not change how it starts. The first start shows the path of UXremap's file, for you to add at the end of your own xremap command.

## Undoing by hand

For when UXremap itself will not start.

If you already used xremap, UXremap added one file. Delete it, then reload and restart (if your service has another name, use it in place of `xremap.service`):

```sh
rm ~/.config/systemd/user/xremap.service.d/uxremap.conf
systemctl --user daemon-reload
systemctl --user restart xremap.service
```

If UXremap made the xremap service for you, that file says "Made by UXremap" at the top. Stop the service, then move `~/.config/systemd/user/xremap.service` to the Trash:

```sh
systemctl --user disable --now xremap.service
```

UXremap's own data is all in `~/.config/uxremap/`. Removing that folder removes UXremap's profiles, backups and mouse layouts.

## What it does

- **Profiles.** A Desktop profile is the fallback. Game profiles switch on with their game's window: pick the window live, or browse for the game's exe.
- **The mouse picture.** Each control shows its assignment. Double-click a control, then press the key or combination you want. While UXremap's window is in front, a pressed button lights up in the picture.
- **Every control on the mouse:** side buttons, index buttons, wheel click, wheel tilt and scroll. In a game profile, a single key is *held* for as long as the button is held, which xremap's `keymap` alone does not do (UXremap writes those to a `modmap` block).
- **Safe saving.** Each save writes the whole file, which `xremap --validate-config` checks first, together with your own config if you have one. xremap is then restarted and watched to make sure it stays up. Three backups of earlier configs are kept beside it. The oldest is only dropped after a new config has proven it loads, so a failed save never costs you a backup.
- **Guards against locking yourself out.** Left click, right click and the wheel can only be changed in game profiles. Such a save reverts on its own unless you press Keep.
- **Toggle scripts.** "Bring an app forward…" makes a small script for a button: it focuses the app if it is open and opens it if not. Optionally, it opens another window or minimises the app when it is already in front.
- **Your own mouse.** The setup screen lets you add a button, drag it into place and press the real button so UXremap learns its signal. You can also choose a picture of your mouse.

If UXremap's own file is edited by hand, UXremap notices and warns you before a Save replaces it.

## Updates

- **Your profiles are never lost.** If a newer UXremap stores its data differently, it first copies the old file aside (for example `profiles.v1.json`, never over an earlier copy), and only then converts it.
- **An older UXremap never writes newer data.** Profiles saved by a newer version open read-only, and a backup made by a newer version is not restored.
- **Your mouse layout is kept.** A layout you saved on the setup screen always wins. When UXremap ships an updated layout for your mouse, the status line says so, and **Set up the mouse… → Start over from UXremap's layout** tries it.
- **An xremap update is reported, never patched over.** At each start, UXremap asks xremap whether it still accepts the config it runs from. If not, the status line shows xremap's own message, and nothing is changed until you Save.
- **An update never changes how xremap runs by itself.** Nothing is written to xremap until you press Save.

## Tested on

One setup: CachyOS (Arch) with KDE Plasma on Wayland, xremap 0.15.15 (the `xremap-kde-bin` build), Python 3.14, PySide6 6.12, PyYAML 6.0, and a Logitech G604. Other desktops, distributions, mice and xremap versions have not been tried.

## Requirements

- **xremap.** The first start helps you install it and give it permission to see your mouse. Only 0.15.15 has been tried.
- **A systemd user session**, for UXremap to start xremap, add its file to your xremap service, and restart it after each save. Without one, you add UXremap's file to your own xremap command yourself.
- **Python 3 with PySide6 and PyYAML.**
- **xremap's log in the user journal.** Pick window, the "seen" light and "Live now" read the window changes xremap logs, through `journalctl --user`.
- **kdotool** for the toggle scripts (KDE Plasma).
- **Read access to `/dev/input`** (on most distributions, membership of the `input` group) for Learn to hear a button press directly, and for the pressed-button light. Without it, Learn falls back to what the window itself receives, which misses buttons xremap has already turned into something else.

## Run

From this folder:

```sh
python3 -m uxremap gui                      # open UXremap on your real setup
python3 -m uxremap gui --practice           # work on a scratch copy; the real config is not changed
python3 -m uxremap gui --sandbox ~/ux-test  # act as a brand-new user on a pretend machine
python3 -m uxremap gui --sandbox ~/ux-test2 --scenario existing-user   # …or as someone with a config of their own
python3 -m uxremap env                      # where xremap is and how it is run (read only)
python3 -m uxremap check-setup              # how xremap is set up, and what your own config claims (read only)
python3 -m uxremap check-import             # read a config, regenerate it and compare (read only)
```

The sandbox scenarios are `new-user`, `existing-user`, `not-installed`, `no-access` and `other-start`. A sandbox never reads or writes your real setup, and never touches systemd.

To put UXremap in the app menu, a `.desktop` file can run `python3 -m uxremap gui` with `PYTHONPATH` set to this folder, and `StartupWMClass=uxremap`.

UXremap keeps its own data in `~/.config/uxremap/`. A mouse layout you change on the setup screen is saved there, and it wins over the one shipped in `uxremap/devices/`.

## Mouse pictures

No photo of a mouse is shipped. UXremap draws a plain placeholder. A picture you choose on the setup screen is copied into `~/.config/uxremap/devices/<mouse>/` and stays there. Do not commit a manufacturer's product photo to this repository: `.gitignore` blocks image files under `uxremap/devices/` for that reason.

## Tests

```sh
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -t .
```

The tests never touch a real xremap config or service.

One check does use the real systemd, once per release: `python3 tools/real_systemd_proof.py --run-on-this-machine`. It makes a temporary user service with its own name in systemd's runtime folder, running xremap on no device, and proves that adding UXremap's file, restarting and undoing work end to end. It removes that service afterwards, and fails if your own xremap service or any file under `~/.config/systemd/user`, `~/.config/xremap` or `~/.config/uxremap` changed.

## Bugs and ideas

Use the issue forms: **Bug report** or **Feature request**. Before posting text from a terminal, check it for your home folder's name and other personal details.

## Licence

MIT. See [LICENSE](LICENSE).
