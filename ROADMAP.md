# Roadmap

UXremap is built for my own use first and shared because others may want it too. It is maintained, not abandoned: fixes and features land when they are ready, with no dates. Each release says in [CHANGELOG.md](CHANGELOG.md) what changes for a setup that already uses it. Bug reports and ideas are welcome through the issue forms.

## Now: 0.1.1

One mouse layout ships (the Logitech G604), and UXremap has been tried on one setup (see *Tested on* in the README). Any other mouse works through the setup screen: add its buttons, drag them into place and press each one.

## On the way to 1.0

Each step is its own 0.x release. The order may change.

### 0.2: buttons held the way you expect

- A game button set to send itself is held, not tapped, even when the Desktop profile also uses that button. Today it reaches the game as a quick tap in that case.
- A hold-toggle made inside UXremap: press once to hold, press again to let go, with no script.

### 0.3: more than one mouse

- Several mice, each with its own profiles.

### 0.4: a picture of your real mouse

- A cleaner window that shows your actual mouse and its buttons, closer to what mouse makers' own apps show, keeping UXremap's safety checks.
- Built-in layouts for about 20 popular mice, recognised when plugged in, including a mouse behind a wireless receiver. The drawings are made for UXremap; no manufacturer's photo is shipped.

### 0.5: layouts you can share

- Export a layout from the setup screen, and import one someone else made.
- Imports are checked strictly. A layout is data only (button names, signals and positions) and can never carry a command. Its text is shown as plain text. Its picture must be a PNG, is size-capped and is saved again on import. A set of deliberately broken files is tested against every build.
- Good shared layouts can join the built-in list.

## 1.0

- The formats of UXremap's own files (profiles and mouse layouts) are settled. Any later change is converted for you, as it is today.
- Everything above is in and tested, including with more than one mouse.
- A full review for bugs, edge cases and security before the release.

## Maybe later

Not promised: editing key sequences, a mouse sensitivity (DPI) per game, desktops other than KDE Plasma, and the mouse's own onboard profiles.
