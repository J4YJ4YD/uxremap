import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from uxremap.generator import generate, import_config
from uxremap.gui import learn as L
from uxremap.gui.main_window import MainWindow
from uxremap.gui.session import PracticeService, Session
from uxremap.gui.setup_dialog import SetupDialog
from uxremap import applier as A
from uxremap.model import (Control, Device, apply_device_change, load_device, save_device,
                           shipped_device_path, user_device_path)

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "example-config.yml")
APP = QApplication.instance() or QApplication([])

PROC = '''I: Bus=0003 Vendor=046d Product=4085 Version=0111
N: Name="Logitech G604 "
H: Handlers=sysrq kbd leds event11 mouse1

I: Bus=0003 Vendor=1234 Product=5678 Version=0111
N: Name="xremap"
H: Handlers=sysrq kbd event25 mouse2 rfkill

I: Bus=0003 Vendor=0c45 Product=8006 Version=0111
N: Name="BY Tech Gaming Keyboard"
H: Handlers=sysrq kbd leds event6
'''


def shipped():
    return Device.load(shipped_device_path("g604"))


def profiles():
    with open(FIXTURE, encoding="utf-8") as f:
        project, _ = import_config(f.read(), shipped())
    return project


def ev(etype, code, value):
    return L.EVENT.pack(0, 0, etype, code, value)


class DeviceFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_the_users_copy_wins_and_keeps_its_positions(self):
        self.assertEqual(load_device("g604", self.tmp).folder, os.path.dirname(shipped_device_path("g604")))
        d = shipped()
        d.controls[5].x, d.controls[5].y = 0.2, 0.9
        save_device(d, self.tmp)
        back = load_device("g604", self.tmp)
        self.assertEqual(back.folder, os.path.dirname(user_device_path("g604", self.tmp)))
        self.assertEqual((back.controls[5].x, back.controls[5].y), (0.2, 0.9))
        self.assertEqual(back.usb, ["046d:4085", "046d:b024"])

    def test_a_picture_is_copied_into_the_device_folder(self):
        src = os.path.join(self.tmp, "my mouse.PNG")
        pm = QPixmap(40, 80)
        pm.fill(QColor("gray"))
        self.assertTrue(pm.save(src, "PNG"))
        d = shipped()
        d.folder, d.picture = self.tmp, "my mouse.PNG"
        save_device(d, self.tmp)
        self.assertEqual(d.picture, "picture.png")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "devices", "g604", "picture.png")))
        self.assertEqual(load_device("g604", self.tmp).picture_path(), os.path.join(self.tmp, "devices", "g604", "picture.png"))

    def test_problems(self):
        d = shipped()
        self.assertEqual(d.problems(), [])
        d.controls[6].signal = "KEY_F13"
        self.assertTrue(any("also sends KEY_F13" in p for p in d.problems()))
        d = shipped()
        d.controls = [c for c in d.controls if c.signal != "BTN_LEFT"]
        self.assertTrue(any("BTN_LEFT" in p for p in d.problems()))
        d = shipped()
        d.controls.append(Control("button1", "New button", "", x=0.5, y=0.5))
        self.assertTrue(any("does not know yet" in p for p in d.problems()))


class ProfilesFollowTheButtons(unittest.TestCase):
    def test_a_corrected_signal_takes_its_assignments_along(self):
        project, old = profiles(), shipped()
        new = old.copy()
        next(c for c in new.controls if c.signal == "KEY_F13").signal = "KEY_F19"
        said = apply_device_change(project, old, new)
        self.assertIn("KEY_F19", project.desktop.assignments)
        self.assertNotIn("KEY_F13", project.desktop.assignments)
        self.assertTrue(any("KEY_F13 moved to KEY_F19" in s for s in said))
        self.assertIn("KEY_F19", generate(project, new))

    def test_a_removed_button_takes_its_assignments_away(self):
        project, old = profiles(), shipped()
        new = old.copy()
        new.controls = [c for c in new.controls if c.signal != "KEY_F18"]
        apply_device_change(project, old, new)
        self.assertNotIn("KEY_F18", project.desktop.assignments)
        self.assertEqual(project.problems(new), [])

    def test_moving_buttons_changes_no_profile(self):
        project, old = profiles(), shipped()
        new = old.copy()
        new.controls[5].x, new.controls[6].x = new.controls[6].x, new.controls[5].x
        self.assertEqual(apply_device_change(project, old, new), [])


class Hearing(unittest.TestCase):
    def test_finding_the_nodes(self):
        found = L.parse_proc_devices(PROC)
        self.assertEqual(found[0]["name"], "Logitech G604")
        self.assertEqual(L.learn_nodes(["046d:4085"], PROC), ["/dev/input/event11", "/dev/input/event25"])

    def test_raw_events(self):
        events = L.decode(ev(1, 0x113, 1) + ev(1, 0x113, 0) + ev(2, 0, 5) + ev(2, 8, -1) + ev(2, 6, 1) + ev(1, 183, 1))
        names = [L.raw_signal(*e) for e in events]
        self.assertEqual(names, ["BTN_SIDE", None, None, "XDOWNSCROLL", "XRIGHTSCROLL", "KEY_F13"])

    def test_what_the_window_sees(self):
        self.assertEqual(L.qt_button_signal(1), "BTN_LEFT")
        self.assertEqual(L.qt_button_signal(int(Qt.BackButton.value)), "BTN_SIDE")
        self.assertEqual(L.qt_button_signal(int(Qt.ForwardButton.value)), "BTN_EXTRA")
        self.assertEqual(L.qt_button_signal(int(Qt.ExtraButton3.value)), "BTN_FORWARD")
        self.assertIsNone(L.qt_button_signal(3))
        self.assertEqual(L.qt_wheel_signal(0, 120), "XUPSCROLL")
        self.assertEqual(L.qt_wheel_signal(0, 120, inverted=True), "XDOWNSCROLL")
        self.assertEqual(L.qt_wheel_signal(120, 0), "XLEFTSCROLL")
        self.assertEqual(L.qt_wheel_signal(-120, 0), "XRIGHTSCROLL")

    def test_the_listener_reads_a_node_without_grabbing_it(self):
        tmp = tempfile.mkdtemp(prefix="uxremap-test-")
        try:
            fifo = os.path.join(tmp, "event99")
            os.mkfifo(fifo)
            heard = []
            raw = L.RawListener([fifo, os.path.join(tmp, "missing")])
            raw.heard.connect(heard.append)
            self.assertEqual(raw.listening, 1, "a node it cannot open is skipped")
            w = os.open(fifo, os.O_WRONLY)
            os.write(w, ev(2, 0, 3) + ev(1, 0x114, 1) + ev(1, 0x114, 0))
            QTest.qWait(50)
            os.close(w)
            raw.close()
            self.assertEqual(heard, ["BTN_EXTRA"])
        finally:
            shutil.rmtree(tmp)

    def test_learning_by_the_window_alone(self):
        dlg = L.LearnDialog(None, "Index button", nodes=[])
        dlg.show()
        QTest.mouseClick(dlg, Qt.BackButton, pos=QPoint(100, 60))
        QTest.qWait(dlg.SETTLE_MS + 100)
        self.assertEqual(dlg.signal, "BTN_SIDE")
        self.assertTrue(dlg.use.isVisible())
        self.assertIn("mouse button 4", dlg.title.text())
        dlg.reject()

    def test_the_device_wins_over_the_window_and_the_difference_is_shown(self):
        dlg = L.LearnDialog(None, "Index button", nodes=[])
        dlg.raw.fds = [-1]                      # pretend a node is open
        dlg.show()
        dlg._raw("BTN_FORWARD")
        dlg._qt("BTN_EXTRA")
        QTest.qWait(dlg.SETTLE_MS + 100)
        self.assertEqual(dlg.signal, "BTN_FORWARD")
        self.assertIn("saw it as BTN_EXTRA", dlg.body.text())
        dlg.raw.fds = []
        dlg.reject()

    def test_escape_stops(self):
        dlg = L.LearnDialog(None, "x", nodes=[])
        dlg.show()
        QTest.keyClick(dlg, Qt.Key_Escape)
        self.assertIsNone(dlg.signal)
        self.assertFalse(dlg.isVisible())


class SetupScreen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")
        self.project = profiles()
        self.dlg = SetupDialog(shipped(), self.project.profiles, data_dir=self.tmp)
        self.dlg.show()
        self.dlg.ask_yes = lambda *_a: True
        self.view = self.dlg.view

    def tearDown(self):
        self.dlg.close()
        shutil.rmtree(self.tmp)

    def c(self, signal):
        return next(c for c in self.dlg.device.controls if c.signal == signal)

    def at(self, fx, fy):
        a = self.view._area()
        return QPoint(int(a.x() + fx * a.width()), int(a.y() + fy * a.height()))

    def test_chips_say_what_each_button_does_on_the_desktop(self):
        self.assertEqual(self.dlg.chip_text(self.c("KEY_F13")), ("Rear bottom", "F13 · konsole"))
        self.assertEqual(self.dlg.chip_text(self.c("BTN_LEFT")), ("Left click", "L"))

    def test_drag_a_button_and_save(self):
        f13 = self.c("KEY_F13")
        start = self.view._anchor(f13).toPoint()                  # the dot is what moves
        QTest.mousePress(self.view, Qt.LeftButton, pos=start)
        QTest.mouseMove(self.view, self.at(0.25, 0.85))
        QTest.mouseRelease(self.view, Qt.LeftButton, pos=self.at(0.25, 0.85))
        self.assertAlmostEqual(f13.x, 0.25, delta=0.01)
        self.assertAlmostEqual(f13.y, 0.85, delta=0.01)
        self.assertNotEqual(shipped().controls[5].y, f13.y, "the original is untouched until Save")
        self.dlg.save()
        back = load_device("g604", self.tmp)
        self.assertAlmostEqual(next(c for c in back.controls if c.id == "f13").y, 0.85, delta=0.01)
        self.assertFalse(back.provisional)

    def test_add_an_index_button_by_pressing_it(self):
        self.dlg.ask_learn = lambda c, w: "BTN_TASK"
        self.dlg.start_add()
        QTest.mouseClick(self.view, Qt.LeftButton, pos=self.at(0.40, 0.18))
        new = self.c("BTN_TASK")
        self.assertEqual(new.name, "Mouse button 8")
        self.assertAlmostEqual(new.x, 0.40, delta=0.01)
        self.assertFalse(self.view.placing)
        self.dlg.name.setText("Index front")
        self.dlg._renamed()
        self.assertEqual(new.name, "Index front")

    def test_adding_a_button_that_is_already_there_moves_it(self):
        self.dlg.ask_learn = lambda c, w: "KEY_F15"
        n = len(self.dlg.device.controls)
        self.dlg.start_add()
        QTest.mouseClick(self.view, Qt.LeftButton, pos=self.at(0.10, 0.90))
        self.assertEqual(len(self.dlg.device.controls), n)
        self.assertAlmostEqual(self.c("KEY_F15").y, 0.90, delta=0.01)

    def test_a_click_is_never_added_twice_and_nothing_learned_adds_nothing(self):
        self.dlg.ask_learn = lambda c, w: "BTN_LEFT"
        self.dlg.ask_yes = lambda *_a: False
        from uxremap.gui import setup_dialog
        orig = setup_dialog.QMessageBox.information
        setup_dialog.QMessageBox.information = staticmethod(lambda *a: None)
        try:
            n = len(self.dlg.device.controls)
            self.dlg.start_add()
            QTest.mouseClick(self.view, Qt.LeftButton, pos=self.at(0.40, 0.18))
            self.assertEqual(len(self.dlg.device.controls), n)
        finally:
            setup_dialog.QMessageBox.information = orig

    def test_learning_another_thumb_buttons_signal_swaps_their_places(self):
        fwd, back = self.c("BTN_EXTRA"), self.c("BTN_SIDE")
        self.assertEqual((fwd.name, fwd.group, back.name, back.group),
                         ("Front bottom", "thumb_front", "Middle bottom", "thumb_middle"))
        self.dlg.ask_learn = lambda c, w: "BTN_SIDE"          # the guess was the wrong way round
        self.assertTrue(self.dlg.learn(fwd))
        self.assertEqual((back.name, back.group, fwd.name, fwd.group),
                         ("Front bottom", "thumb_front", "Middle bottom", "thumb_middle"))
        self.assertEqual((fwd.signal, back.signal), ("BTN_EXTRA", "BTN_SIDE"), "signals stay with their profiles")
        front = [c.signal for c in self.dlg.device.controls if c.group == "thumb_front"]
        self.assertEqual(front, ["KEY_F16", "BTN_SIDE"], "the top button stays on top")

    def test_a_stacked_pair_is_one_dot_with_its_labels_together(self):
        top, bottom = self.c("KEY_F14"), self.c("KEY_F13")
        self.assertEqual(self.view._anchor(top), self.view._anchor(bottom))
        r = self.view._layout()
        self.assertLess(r[top.id].center().y(), r[bottom.id].center().y(), "the top button's label on top")
        self.assertLess(r[bottom.id].top() - r[top.id].bottom(), 8, "the two labels sit together")
        self.assertIs(self.view._dot_at(self.view._anchor(top)), top)
        QTest.mousePress(self.view, Qt.LeftButton, pos=self.view._anchor(top).toPoint())
        QTest.mouseMove(self.view, self.at(0.30, 0.90))
        QTest.mouseRelease(self.view, Qt.LeftButton, pos=self.at(0.30, 0.90))
        self.assertEqual((round(top.y, 2), round(bottom.y, 2)), (0.90, 0.90), "the pair moves together")

    def test_clicks_cannot_be_removed_or_relearned(self):
        self.dlg.select("left")
        self.assertFalse(self.dlg.btn_remove.isEnabled())
        self.assertFalse(self.dlg.btn_learn.isEnabled())
        self.assertFalse(self.dlg.learn(self.c("BTN_LEFT")))

    def test_a_desktop_button_warns_that_learn_cannot_hear_it(self):
        self.dlg.select("f13")
        self.assertIn("Learn cannot hear this one yet", self.dlg.sends.text())
        seen = []
        self.dlg.ask_learn = lambda c, w: seen.append(w)
        self.dlg.learn(self.c("KEY_F13"))
        self.assertIn("runs a desktop action", seen[0])

    def test_a_picture_and_back_to_the_drawing(self):
        src = os.path.join(self.tmp, "g604.png")
        pm = QPixmap(100, 200)
        pm.fill(QColor("gray"))
        pm.save(src, "PNG")
        self.dlg.set_picture(src)
        a = self.view._area()
        self.assertAlmostEqual(a.width() / a.height(), 0.5, delta=0.02, msg="the picture is not stretched")
        self.dlg.save()
        self.assertEqual(load_device("g604", self.tmp).picture, "picture.png")
        self.dlg.use_drawing()
        self.assertEqual(self.dlg.device.picture, "")


class MainWindowTakesTheLayout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")
        config = os.path.join(self.tmp, "config.yml")
        shutil.copy(FIXTURE, config)
        dev = shipped()
        with open(config, encoding="utf-8") as f:
            project, _ = import_config(f.read(), dev)
        applier = A.Applier(config, PracticeService(), lambda p: (True, ""), settle_seconds=0)
        self.s = Session(device=dev, project=project, applier=applier,
                         project_path=os.path.join(self.tmp, "profiles.json"), practice=True, data_dir=self.tmp)
        self.win = MainWindow(self.s)
        self.win.timer.stop()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        shutil.rmtree(self.tmp)

    def test_a_corrected_button_keeps_its_desktop_action(self):
        from uxremap.gui import main_window
        orig = main_window.QMessageBox.information
        main_window.QMessageBox.information = staticmethod(lambda *a: None)
        try:
            new = self.s.device.copy()
            next(c for c in new.controls if c.signal == "KEY_F13").signal = "KEY_F19"
            said = self.win.take_device(new)
        finally:
            main_window.QMessageBox.information = orig
        self.assertTrue(said)
        self.assertTrue(self.win.dirty)
        self.assertIs(self.win.mouse.device, new)
        self.assertEqual(self.s.project.desktop.assignments["KEY_F19"].type, "launch")
        self.assertEqual(self.win.save().status, A.SAVED)
        with open(self.s.applier.config_path, encoding="utf-8") as f:
            self.assertIn("KEY_F19", f.read())

    def test_the_passthrough_box_writes_the_editor_block_first(self):
        self.assertFalse(self.win.chk_pass.isChecked())
        self.win.chk_pass.setChecked(True)
        self.assertTrue(self.win.dirty)
        self.assertEqual(self.win.save().status, A.SAVED)
        import yaml
        with open(self.s.applier.config_path, encoding="utf-8") as f:
            first = yaml.safe_load(f)["keymap"][0]
        self.assertEqual(first["application"], {"only": ["uxremap"]})
        self.assertEqual(first["remap"]["KEY_F13"], "KEY_F13")
        self.assertNotIn("BTN_LEFT", first["remap"])
        self.assertTrue(self.s.project.settings["passthrough"], "kept with the profiles")

    def test_moving_only_changes_nothing_to_save(self):
        new = self.s.device.copy()
        new.controls[5].x = 0.33
        before = self.win.dirty                               # a first session has everything to save
        self.assertEqual(self.win.take_device(new), [])
        self.assertEqual(self.win.dirty, before, "moving a button adds nothing to save")

    def test_screenshot_for_the_eyes(self):
        out = os.environ.get("UXREMAP_SHOTS")
        if not out:
            self.skipTest("set UXREMAP_SHOTS to a folder to get pictures")
        dlg = SetupDialog(self.s.device, self.s.project.profiles, data_dir=self.tmp)
        dlg.show()
        dlg.select("f13")
        QTest.qWait(50)
        dlg.grab().save(os.path.join(out, "setup.png"))
        ld = L.LearnDialog(None, "Index button", nodes=[])
        ld.show()
        QTest.qWait(50)
        ld.grab().save(os.path.join(out, "learn.png"))
        ld.reject()
        dlg.close()


if __name__ == "__main__":
    unittest.main()
