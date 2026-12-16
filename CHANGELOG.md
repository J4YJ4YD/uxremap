# Changelog

Each version says what changes for a setup that already uses UXremap or xremap, so an update never surprises you.

## 0.1.0 (not released yet)

The first public version.

**What changes for your setup:** nothing on its own. UXremap changes how xremap runs only when you press a button that says so: **Create the service** or **Add UXremap's file** on the first start, **Save**, a backup's **Restore this one**, or **Stop using UXremap…**. If you already use xremap, your own config is read and never written.

- A desktop profile and one profile per game, switched by the game's window.
- Every control on the mouse, including wheel tilt and scroll; in a game profile a single key is held for as long as the button is.
- Lives beside an xremap config you wrote yourself: UXremap's profiles go in a file of their own, loaded after yours, and where yours sets a mouse button, yours wins.
- A first start that installs nothing by itself: it shows the steps for your case, and each screen says how to undo it.
- Safe saving: xremap checks every config first, a failed start puts the previous one back, three backups are kept, and a change to clicks or the wheel reverts unless you press Keep.
- Safe updates: UXremap's own data is copied aside before any change of format, data from a newer UXremap is never written, a saved mouse layout is never replaced, and an xremap that stops accepting the config is reported at start.
- Toggle scripts, a mouse setup screen with Learn, and a picture of your own mouse.
