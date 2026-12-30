# Changelog

Each version says what changes for a setup that already uses UXremap or xremap, so an update never surprises you.

## 0.1.1 (2026-12-30)

Fixes from a full code review, each with a test.

**What changes for your setup:** nothing on its own. Your profiles and config are read as before.

- Save works when the config was broken by a hand edit, and a Save or Restore that stops with an error (xremap missing or not answering, a disk error) now says so instead of doing nothing.
- A save cut off before you pressed Keep (UXremap closed, or the PC slept) is no longer lost: the next start says so, Backups… offers the config from before it first, and the next Save keeps the last config that worked as backup 1.
- After Stop using UXremap…, Save stays off.
- After a Save, Restore or Stop, the window reconnects to xremap's new device for showing pressed buttons.
- With Pass-through on, a button added on the setup screen lights Save.
- Pick window lists each game that shares Proton's or gamescope's window class by its title, not only the most recent one.
- No crash on a start line with an unclosed quote, or on a damaged profiles file; each is reported instead.
- Choose… accepts only names xremap knows, Stop is offered only when UXremap's own drop-in is there to take away, xremap's log is read only while the window is in front, and the "xremap was not found" message points at `--program`.

## 0.1.0 (2026-12-16)

The first public version.

**What changes for your setup:** nothing on its own. UXremap changes how xremap runs only when you press a button that says so: **Create the service** or **Add UXremap's file** on the first start, **Save**, a backup's **Restore this one**, or **Stop using UXremap…**. If you already use xremap, your own config is read and never written.

- A desktop profile and one profile per game, switched by the game's window.
- Every control on the mouse, including wheel tilt and scroll; in a game profile a single key is held for as long as the button is.
- Lives beside an xremap config you wrote yourself: UXremap's profiles go in a file of their own, loaded after yours, and where yours sets a mouse button, yours wins.
- A first start that installs nothing by itself: it shows the steps for your case, and each screen says how to undo it.
- Safe saving: xremap checks every config first, a failed start puts the previous one back, three backups are kept, and a change to clicks or the wheel reverts unless you press Keep.
- Safe updates: UXremap's own data is copied aside before any change of format, data from a newer UXremap is never written, a saved mouse layout is never replaced, and an xremap that stops accepting the config is reported at start.
- Toggle scripts, a mouse setup screen with Learn, and a picture of your own mouse.
