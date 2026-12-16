import hashlib
import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from uxremap import mice as M
from uxremap.gui.first_run import FirstRunDialog
from uxremap.gui.main_window import MainWindow
from uxremap.gui.session import open_session
from uxremap.model import load_device, user_device_path

APP = QApplication.instance() or QApplication([])

# Read off a real PC: the G604, the spare mouse's receiver (a keyboard part and a mouse part),
# the keyboard's own mouse interface, and xremap's output device.
PROC = '''I: Bus=0003 Vendor=046d Product=4085 Version=0111
N: Name="Logitech G604 "
H: Handlers=sysrq kbd leds event11 mouse1
B: KEY=3f00733fff 0 0 483ffff17aff32d bfd4444600000000 ffff0001 130ff38b17d007 ffff7bfad9415fff ffbeffdfffefffff fffffffffffffffe
B: REL=1943

I: Bus=0003 Vendor=25a7 Product=fa61 Version=0110
N: Name="Compx 2.4G Receiver"
H: Handlers=sysrq kbd leds event26
B: KEY=1000000000007 ff800000000007ff febeffdff3cfffff fffffffffffffffe

I: Bus=0003 Vendor=25a7 Product=fa61 Version=0110
N: Name="Compx 2.4G Receiver Mouse"
H: Handlers=event27 mouse3
B: KEY=1f0000 0 0 0 0
B: REL=1943

I: Bus=0003 Vendor=1234 Product=5678 Version=0111
N: Name="xremap"
H: Handlers=sysrq kbd event25 mouse2 rfkill
B: KEY=7fffffffff 0 7ffffff000301ff 1000f7fffffff 7fe001fffff000f 67ffffffffffffff ffffffff0003fdff 7fff8fff00ff03ff 1ffffffffffff07 ffffffffffffffff ffffffffffefffff fffffffffffffffe
B: REL=343
'''


def tree_hash(folder):
    h = hashlib.sha256()
    for root, _dirs, files in sorted(os.walk(folder)):
        for f in sorted(files):
            p = os.path.join(root, f)
            h.update(p.encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


class Detect(unittest.TestCase):
    def test_capability_bits(self):
        self.assertEqual(M.bits("1f0000 0 0 0 0"), {272, 273, 274, 275, 276})
        self.assertEqual(M.bits("1943"), {0, 1, 6, 8, 11, 12})

    def test_the_mice_on_this_pc(self):
        found = {m.name: m for m in M.find_mice(PROC)}
        self.assertEqual(sorted(found), ["Compx 2.4G Receiver Mouse", "Logitech G604"],
                         "the receiver's keyboard part and xremap's own device are not mice")
        spare = found["Compx 2.4G Receiver Mouse"]
        self.assertEqual(spare.buttons, ["BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE", "BTN_SIDE", "BTN_EXTRA"])
        self.assertTrue(spare.wheel)
        self.assertEqual(spare.usb, "25a7:fa61")
        self.assertEqual(M.known_device(found["Logitech G604"]), "g604")
        self.assertIsNone(M.known_device(spare))

    def test_a_new_mouse_gets_every_button_it_reports(self):
        spare = next(m for m in M.find_mice(PROC) if m.usb == "25a7:fa61")
        d = M.new_device(spare)
        self.assertEqual(d.id, "compx-2-4g-receiver-mouse")
        self.assertEqual([c.signal for c in d.controls],
                         ["BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE", "BTN_SIDE", "BTN_EXTRA", "XUPSCROLL", "XDOWNSCROLL"])
        self.assertEqual({c.name for c in d.controls if not c.core}, {"Back", "Forward"})
        self.assertEqual(d.problems(), [])
        self.assertEqual(d.usb, ["25a7:fa61"], "Learn can then read this mouse directly")


class FirstRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_known_mice_first_and_a_new_one_is_saved_as_the_users_own(self):
        dlg = FirstRunDialog(None, self.tmp, read=lambda: M.find_mice(PROC))
        self.assertIn("Logitech G604", dlg.list.item(0).text())
        self.assertIn("layout ready", dlg.list.item(0).text())
        dlg.list.setCurrentRow(1)
        dlg.use()
        self.assertEqual(dlg.device.name, "Compx 2.4G Receiver Mouse")
        self.assertTrue(os.path.exists(user_device_path("compx-2-4g-receiver-mouse", self.tmp)))
        self.assertEqual(len(load_device("compx-2-4g-receiver-mouse", self.tmp).controls), 7)

    def test_the_g604_comes_with_its_layout(self):
        dlg = FirstRunDialog(None, self.tmp, read=lambda: M.find_mice(PROC))
        dlg.list.setCurrentRow(0)
        dlg.use()
        self.assertEqual((dlg.device.id, len(dlg.device.controls)), ("g604", 15))

    def test_no_mouse(self):
        dlg = FirstRunDialog(None, self.tmp, read=lambda: [])
        self.assertFalse(dlg.use_btn.isEnabled())
        self.assertIn("No mouse found", dlg.note.text())


class Sandbox(unittest.TestCase):
    """A brand-new user in a folder of their own. The real ~/.config/uxremap must not change at all."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-sandbox-test-")
        self.real = os.path.expanduser("~/.config/uxremap")
        self.real_before = tree_hash(self.real) if os.path.isdir(self.real) else None
        self.asked = 0

    def tearDown(self):
        shutil.rmtree(self.tmp)
        if self.real_before is not None:
            self.assertEqual(tree_hash(self.real), self.real_before, "the real setup was touched")

    def choose(self, data_dir):
        self.asked += 1
        dlg = FirstRunDialog(None, data_dir, read=lambda: M.find_mice(PROC))
        dlg.list.setCurrentRow(1)                              # the spare mouse
        dlg.use()
        return dlg.device

    def test_a_new_user_with_the_spare_mouse(self):
        try:
            s = open_session(practice=False, sandbox=self.tmp, choose=self.choose)
        except RuntimeError as e:
            self.skipTest(f"no xremap here: {e}")
        self.assertTrue(s.sandbox and s.practice, "a sandbox never uses the real save path")
        self.assertEqual(self.asked, 1)
        self.assertEqual(s.device.name, "Compx 2.4G Receiver Mouse")
        self.assertEqual(s.project.device_id, "compx-2-4g-receiver-mouse")
        self.assertEqual(s.applier.config_path, os.path.join(self.tmp, "uxremap", "xremap.yml"))
        win = MainWindow(s)
        win.timer.stop()
        self.assertIn("sandbox", win.windowTitle())
        g = win.add_profile("Test game")
        self.assertEqual(g.assignments, {}, "a new mouse has no defaults yet")
        win.select_control("back")
        self.assertEqual(win.ctl_name.text(), "Back · B4")
        self.assertEqual(win.save().status, "saved")
        win.dirty = False
        win.close()
        again = open_session(practice=False, sandbox=self.tmp, choose=self.choose)
        self.assertEqual(self.asked, 1, "the second start remembers the mouse")
        self.assertEqual(again.device.name, "Compx 2.4G Receiver Mouse")


if __name__ == "__main__":
    unittest.main()
