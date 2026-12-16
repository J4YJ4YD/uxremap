"""Step 3: the window. Wrapped tooltips, the pulsing Save, the live highlight, the person's own config on
the picture, and Stop using UXremap, on a sandbox."""
import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QToolTip, QWidget  # noqa: E402

from uxremap import setup_state as S  # noqa: E402
from uxremap.applier import Result  # noqa: E402
from uxremap.gui import main_window as MW  # noqa: E402
from uxremap.gui.first_start import FirstStart  # noqa: E402
from uxremap.gui.polish import WIDTH, Pulse, animations_off, install_tooltip_wrapping, wrap  # noqa: E402
from uxremap.gui.session import open_session  # noqa: E402
from uxremap.gui.start_context import SandboxMachine  # noqa: E402
from uxremap.input_devices import parse_devices  # noqa: E402
from uxremap.model import load_device  # noqa: E402
from uxremap.sandbox import TYPICAL  # noqa: E402

APP = QApplication.instance() or QApplication([])
install_tooltip_wrapping(APP)
G604 = parse_devices('I: Bus=0003 Vendor=046d Product=4085 Version=1\nN: Name="Logitech G604 "\n'
                     f'H: Handlers=event11\nB: KEY={((1 << 30) | (1 << 44) | (1 << 57)):x}\n')


def raw(path):
    with open(path, "rb") as f:
        return f.read()


def shown_tooltip(widget, pos=QPoint(3, 3)):
    QToolTip.hideText()
    APP.sendEvent(widget, QHelpEvent(QEvent.ToolTip, pos, widget.mapToGlobal(pos)))
    return QToolTip.text()


class Wrapping(unittest.TestCase):
    def test_wrap(self):
        long = "While a UXremap window is in front, the mouse buttons send themselves instead of their desktop actions."
        self.assertTrue(all(len(l) <= WIDTH for l in wrap(long).splitlines()))
        self.assertEqual(wrap("one\ntwo"), "one\ntwo")                    # its own lines are kept
        self.assertEqual(wrap("<b>rich</b> " * 30), "<b>rich</b> " * 30)    # rich text wraps itself


class Sandboxed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-step3-test-")
        self.patched = []

    def tearDown(self):
        for obj, name, old in reversed(self.patched):
            setattr(obj, name, old)
        if getattr(self, "win", None):
            self.win.dirty = False
            self.win.timer.stop()
            self.win.close()
        shutil.rmtree(self.tmp)

    def patch(self, obj, name, new):
        self.patched.append((obj, name, getattr(obj, name)))
        setattr(obj, name, new)

    def open(self, scenario):
        self.ctx = c = SandboxMachine(self.tmp, scenario)
        c.devices = lambda: G604
        d = FirstStart(c, load_device("g604"))
        if d.result() != QDialog.Accepted:
            d.go.click()
        self.assertEqual(d.result(), QDialog.Accepted, d.status.text())
        s = open_session(practice=False, device_id="g604", data_dir=c.data_dir, sandbox=self.tmp, live=d.live)
        self.patch(MW, "default_nodes", lambda usb: [])               # no real device in tests
        self.win = MW.MainWindow(s)
        self.win.timer.stop()
        return self.win


class TheWindow(Sandboxed):
    def test_every_tooltip_is_shown_in_short_lines(self):
        win = self.open("existing-user")
        win.show()
        APP.processEvents()
        checked = 0
        for w in [win] + win.findChildren(QWidget):
            if w.toolTip() and w.isVisible():
                text = shown_tooltip(w)
                self.assertTrue(all(len(l) <= WIDTH for l in text.splitlines()), (w, text))
                checked += 1
        self.assertGreaterEqual(checked, 8)
        item = win.list.item(0)                                     # list items too
        text = shown_tooltip(win.list.viewport(), win.list.visualItemRect(item).center())
        self.assertTrue(text and all(len(l) <= WIDTH for l in text.splitlines()), text)

    def test_save_pulses_while_there_is_something_to_save(self):
        win = self.open("existing-user")
        self.assertTrue(win.pulse.running, "a new setup has never been saved")
        self.assertEqual(win.save().status, "saved")
        self.assertFalse(win.pulse.running)
        win.add_profile("Halo")
        self.assertTrue(win.pulse.running)
        self.assertEqual(win.btn_save.text(), "Save *")
        self.assertIn(win.save().status, ("saved", "unchanged"))     # an off profile adds nothing to xremap's file
        self.assertFalse(win.pulse.running)
        self.assertNotIn("background-color", win.btn_save.styleSheet())   # no glow left behind

    def test_save_says_saved_until_the_next_change(self):
        win = self.open("existing-user")
        self.assertEqual(win.btn_save.text(), "Save *")         # a new setup has never been saved
        self.assertTrue(win.save().ok)
        self.assertEqual(win.btn_save.text(), "Saved!")
        self.assertFalse(win.btn_save.isEnabled())
        width = win.btn_save.minimumWidth()
        win.add_profile("Halo")
        self.assertEqual(win.btn_save.text(), "Save *")
        self.assertEqual(win.btn_save.minimumWidth(), width)
        self.patch(MW.QMessageBox, "warning", staticmethod(lambda *a: None))
        real_save = win.s.save
        win.s.save = lambda confirm: Result("rejected", "no")
        win.save()
        self.assertEqual(win.btn_save.text(), "Save *", "a refused save never says Saved!")
        win.s.save = real_save
        self.assertTrue(win.save().ok)
        self.assertEqual(win.btn_save.text(), "Saved!")
        win.add_profile("Halo 2")
        self.assertEqual(win.btn_save.text(), "Save *")
        win.s.project.profiles = [p for p in win.s.project.profiles if p.name != "Halo 2"]
        win._show_dirty()                                       # back to what was saved: plain Save
        self.assertEqual(win.btn_save.text(), "Save")

    def test_saved_is_readable_and_the_rest_is_not_restyled(self):
        win = self.open("existing-user")
        normal = APP.palette(win.btn_save).buttonText().color().name()
        self.assertTrue(win.save().ok)
        self.assertEqual(win.btn_save.text(), "Saved!")
        self.assertEqual(win.btn_save.styleSheet(), f"QPushButton:disabled {{ color: {normal}; }}")
        win.add_profile("Halo")                                 # something to save: the pulse's look
        self.assertTrue(win.pulse.running)
        self.assertNotIn(":disabled", win.btn_save.styleSheet())
        self.assertTrue(win.save().ok)
        self.assertIn(normal, win.btn_save.styleSheet())
        win.add_profile("Halo 2")                               # changed, then back to what was saved
        win.s.project.profiles = [p for p in win.s.project.profiles if p.name != "Halo 2"]
        win._show_dirty()
        self.assertEqual(win.btn_save.text(), "Save")
        self.assertEqual(win.btn_save.styleSheet(), "", "plain greyed Save when nothing was just saved")

    def test_no_animation_means_a_steady_highlight(self):
        kde = os.path.join(self.tmp, "kdeglobals")
        with open(kde, "w") as f:
            f.write("[KDE]\nAnimationDurationFactor=0\n")
        self.assertTrue(animations_off(kde))
        with open(kde, "w") as f:
            f.write("[KDE]\nAnimationDurationFactor=0.75\n")
        self.assertFalse(animations_off(kde))
        win = self.open("existing-user")
        p = Pulse(win.btn_new, steady=True)
        p.on()
        self.assertTrue(win.btn_new.styleSheet())
        self.assertNotEqual(p.anim.state(), p.anim.State.Running)
        p.off()
        self.assertEqual(win.btn_new.styleSheet(), "")

    def test_the_pulse_fades_back_to_the_buttons_own_colour(self):
        win = self.open("existing-user")
        win.show()
        APP.processEvents()
        own = APP.palette(win.btn_new).button().color().name()
        hi = APP.palette(win.btn_new).highlight().color().name()
        p = Pulse(win.btn_new, steady=False)
        p.on()
        p.anim.stop()                                   # drive it by hand: full glow, then back to nothing
        for t in (0.5, 1.0, 0.5):                       # a few frames first, as on screen
            p._paint(t)
            APP.processEvents()
        p._paint(1.0)
        APP.processEvents()
        self.assertIn(hi, win.btn_new.styleSheet())
        p._paint(0.0)
        APP.processEvents()
        self.assertIn(own, win.btn_new.styleSheet(), "a painted colour must not become the new 'own' colour")
        p.off()

    def test_closing_with_changes_asks_to_save_first(self):
        win = self.open("existing-user")
        self.assertEqual(win.save().status, "saved")
        saved = raw(self.ctx.our_config)
        win.add_profile("Halo", target=MW.Target("class", ["halo"]), enabled=True)
        asked = []
        self.patch(win, "_ask_save_on_close", lambda: asked.append(1) or answer)
        answer = "cancel"
        self.assertFalse(win.close())                          # Cancel: stays open, changes kept
        self.assertTrue(win.dirty)
        self.patch(win, "save", lambda: None)                  # a save that could not happen: stays open
        answer = "save"
        self.assertFalse(win.close())
        self.patched.pop()[0].__dict__.pop("save")              # the real save again
        self.assertTrue(win.close())                           # Save: saved, then closed
        self.assertNotEqual(raw(self.ctx.our_config), saved)
        self.assertIn("halo", raw(self.ctx.our_config).decode())
        self.assertEqual(len(asked), 3)

    def test_closing_without_saving_leaves_the_file_alone(self):
        win = self.open("existing-user")
        self.assertEqual(win.save().status, "saved")
        saved = raw(self.ctx.our_config)
        win.add_profile("Halo", target=MW.Target("class", ["halo"]), enabled=True)
        self.patch(win, "_ask_save_on_close", lambda: "discard")
        self.assertTrue(win.close())
        self.assertEqual(raw(self.ctx.our_config), saved)

    def test_closing_with_nothing_to_save_does_not_ask(self):
        win = self.open("existing-user")
        self.assertEqual(win.save().status, "saved")
        self.patch(win, "_ask_save_on_close", lambda: self.fail("asked with nothing to save"))
        self.assertTrue(win.close())

    def test_no_access_is_a_quiet_hint(self):
        win = self.open("existing-user")
        win._listen(True)
        self.assertIsNone(win.tester)
        self.assertIn("cannot read the mouse", win.status.text())

    def test_their_own_rules_on_the_picture(self):
        win = self.open("existing-user")
        self.assertIn("Your own config is loaded first: 4 rules, untouched.", win.status.text())
        side = next(c for c in win.s.device.controls if c.signal == "BTN_SIDE")
        extra = next(c for c in win.s.device.controls if c.signal == "BTN_EXTRA")
        self.assertEqual(win.mouse.label_for(side), ("C-w", False))     # theirs wins in every window
        win.select_control(side.id)
        self.assertIn("Set in your own config", win.ctl_sends.text())
        self.assertFalse(win.btn_assign.isEnabled())
        win.start_assign(side.id)
        self.assertIsNone(win.listener)                              # Assign refuses
        win.select_control(extra.id)
        self.assertTrue(win.btn_assign.isEnabled())
        self.assertIn("In firefox, your own config sets this: C-Tab.", win.ctl_note.text())
        win.set_assignment(MW.Action("key", keys="C-t"))
        self.assertEqual(win.save().status, "saved")
        self.assertIn(f"{extra.name} is set in your own config in firefox, so yours is used there.",
                      win.status.text())
        with open(self.ctx.world.their_config) as f:
            self.assertEqual(f.read(), TYPICAL)

    def test_stop_using_takes_the_dropin_away_and_keeps_profiles(self):
        win = self.open("existing-user")
        their, unit = self.ctx.world.their_config, os.path.join(self.ctx.unit_dir, "xremap.service")
        before = {p: raw(p) for p in (their, unit)}
        win.add_profile("Halo")
        self.assertEqual(win.save().status, "saved")
        self.assertTrue(win.btn_stop.isEnabled())
        r = win.stop_using(confirm=lambda: True)
        self.assertTrue(r.ok, r.detail)
        self.assertFalse(os.path.exists(unit + ".d"))
        self.assertEqual({p: raw(p) for p in (their, unit)}, before)
        self.assertTrue(os.path.exists(os.path.join(self.ctx.data_dir, "profiles.json")))   # profiles kept
        self.assertEqual(S.classify(self.ctx.world.facts(), self.ctx.our_config).case, S.THEIRS)
        self.assertFalse(win.btn_stop.isEnabled() or win.btn_save.isEnabled())
        self.assertTrue(win.status.text().startswith("Stopped."))

    def test_stop_using_a_service_uxremap_made_uses_the_sandbox_trash(self):
        win = self.open("new-user")
        self.assertEqual(win.s.live.case, S.OWNED)
        self.assertTrue(win.btn_stop.isEnabled())
        self.assertTrue(win.stop_using(confirm=lambda: True).ok)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "Trash", "files", "xremap.service")))
        self.assertTrue(os.path.exists(self.ctx.our_config))

    def test_nothing_to_undo_when_the_service_is_the_persons_own(self):
        win = self.open("existing-user")
        unit_dir = os.path.join(self.tmp, "own")
        os.makedirs(unit_dir)
        with open(os.path.join(unit_dir, "xremap.service"), "w") as f:
            f.write("[Service]\nExecStart=/usr/bin/xremap c.yml\n")
        win.s.live = S.Live(S.OWNED, "/usr/bin/xremap", "c.yml", None, [], "xremap.service", unit_dir)
        win._stop_state()
        self.assertFalse(win.btn_stop.isEnabled())
        self.assertIn("Nothing to undo", win.btn_stop.toolTip())

    def test_an_off_profile_says_so_where_it_sits(self):
        win = self.open("existing-user")
        win.show()
        g = win.add_profile("Halo")
        win._fill_profiles(select_id=g.id)
        self.assertTrue(win.off_hint.isVisible())
        g.enabled = True
        win._fill_profiles(select_id=g.id)
        self.assertFalse(win.off_hint.isVisible())

    def test_a_newer_wording_is_explained_not_written(self):
        from uxremap import generator as G
        win = self.open("existing-user")
        self.patch(G, "HEADER", "# written by an older UXremap\n")
        self.assertEqual(win.save().status, "saved")               # the file now has the old wording
        written = raw(self.ctx.our_config)
        win.dirty = False
        G.HEADER = self.patched[-1][2]                              # this version's wording again
        again = MW.MainWindow(open_session(practice=False, device_id="g604", data_dir=self.ctx.data_dir,
                                           sandbox=self.tmp, live=win.s.live))
        again.timer.stop()
        self.assertTrue(again.pulse.running)
        self.assertIn("writes your config a little differently", again.status.text())
        self.assertEqual(raw(self.ctx.our_config), written)        # nothing written until Save
        again.dirty = False
        again.close()


if __name__ == "__main__":
    unittest.main()
