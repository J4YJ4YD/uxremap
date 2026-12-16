import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from uxremap import applier as A
from uxremap.generator import import_config
from uxremap.gui import windows as W
from uxremap.gui.capture import KeyListener, combination, name_from_scancode, pretty
from uxremap.gui.main_window import KeepDialog, MainWindow
from uxremap.gui.session import PracticeService, Session
from uxremap.model import Action, Device, Target, load_project

HERE = os.path.dirname(os.path.abspath(__file__))
DEV = Device.load(os.path.join(HERE, "..", "uxremap", "devices", "g604", "device.json"))
FIXTURE = os.path.join(HERE, "fixtures", "example-config.yml")
APP = QApplication.instance() or QApplication([])

JOURNAL = """xremap[1]: active window: caption: 'Steam', class: 'steam'
xremap[1]: active window: caption: 'Crysis Remastered', class: 'crysisremastered.exe'
xremap[1]: something else
xremap[1]: active window: caption: 'Halo: Campaign Evolved', class: 'gamescope'
xremap[1]: active window: caption: 'it's a title', class: 'org.kde.kcalc'
"""


class Capture(unittest.TestCase):
    def test_scan_codes(self):
        self.assertEqual(name_from_scancode(41 + 8), "KEY_GRAVE")
        self.assertEqual(name_from_scancode(183 + 8), "KEY_F13")
        self.assertIsNone(name_from_scancode(0))

    def test_plain_key_combination_and_modifier_alone(self):
        self.assertEqual(KeyListener().press("KEY_M"), "KEY_M")
        k = KeyListener()
        self.assertIsNone(k.press("KEY_LEFTSHIFT"))
        self.assertEqual(k.release("KEY_LEFTSHIFT"), "KEY_LEFTSHIFT", "a button can BE shift")
        k = KeyListener()
        k.press("KEY_LEFTMETA")
        self.assertEqual(k.press("KEY_D"), "Super-KEY_D")
        self.assertIsNone(k.release("KEY_LEFTMETA"), "the modifier was part of a combination")
        self.assertEqual(combination(["KEY_RIGHTSHIFT", "KEY_LEFTCTRL"], "KEY_F"), "C-Shift-KEY_F")

    def test_labels(self):
        self.assertEqual(pretty(Action("key", keys="KEY_LEFTCTRL")), "Ctrl")
        self.assertEqual(pretty(Action("launch", argv=["/x/firefox-toggle.sh"])), "firefox")
        self.assertEqual(pretty(None), "")


class Windows(unittest.TestCase):
    def test_journal_lines(self):
        w = W.parse_journal(JOURNAL)
        self.assertEqual(len(w), 4)
        self.assertEqual(w[1], ("Crysis Remastered", "crysisremastered.exe"))
        self.assertEqual(w[3], ("it's a title", "org.kde.kcalc"), "a quote inside the caption")

    def test_matching_is_exact_or_a_slash_regex(self):
        w = W.parse_journal(JOURNAL)
        self.assertTrue(W.was_seen(Target("class", ["crysisremastered.exe"]), w))
        self.assertFalse(W.was_seen(Target("class", ["crysis"]), w), "a plain string must match exactly")
        self.assertTrue(W.was_seen(Target("class", ["/kcalc/"]), w))
        self.assertTrue(W.was_seen(Target("title", ["/Halo/"]), w))
        self.assertFalse(W.was_seen(Target("class", ["/(/"]), w), "a broken regex matches nothing")
        self.assertEqual([c for _, c in W.distinct_recent(w)], ["org.kde.kcalc", "gamescope", "crysisremastered.exe", "steam"])


class Window(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "config.yml")
        shutil.copy2(FIXTURE, self.cfg)
        with open(self.cfg) as f:
            project, _ = import_config(f.read(), DEV)
        validate = lambda p: (True, "Config is valid")
        self.session = Session(device=DEV, project=project,
                               applier=A.Applier(self.cfg, PracticeService(), validate, settle_seconds=0),
                               project_path=os.path.join(self.tmp, "profiles.json"), practice=True)
        self.win = MainWindow(self.session)
        self.win.timer.stop()
        self.win.show()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        shutil.rmtree(self.tmp)

    def pick(self, profile_id):
        for i in range(self.win.list.count()):
            if self.win.list.item(i).data(Qt.UserRole) == profile_id:
                self.win.list.setCurrentRow(i)
                return
        self.fail(profile_id)

    def keymap(self):
        with open(self.cfg) as f:
            return yaml.safe_load(f)["keymap"]

    def test_the_list_shows_desktop_first_and_crysis_switched_off(self):
        names = [self.win.list.item(i).text() for i in range(self.win.list.count())]
        self.assertEqual(names, ["Default Desktop Profile (Fallback)", "Defaults for new games", "Crysis Remastered"])
        self.assertEqual(self.win.list.item(2).checkState(), Qt.Unchecked)
        self.assertFalse(self.win.btn_delete.isEnabled(), "the Desktop profile cannot be deleted")
        self.assertFalse(self.win.target_box.isVisible())

    def test_clicks_and_wheel_are_locked_on_the_desktop(self):
        self.win.start_assign("left")
        self.assertIsNone(self.win.listener)
        self.win.select_control("left")
        self.assertFalse(self.win.btn_assign.isEnabled())
        self.pick("crysis-remastered")
        self.win.select_control("left")
        self.assertTrue(self.win.btn_assign.isEnabled(), "in a game profile they can be changed")

    def test_assign_by_pressing_a_key_and_escape_cancels(self):
        self.pick("crysis-remastered")
        self.win.start_assign("f13")
        self.assertIsNotNone(self.win.listener)
        QTest.keyClick(self.win, Qt.Key_Escape)
        self.assertIsNone(self.win.listener)
        self.assertEqual(self.win.profile.assignments["KEY_F13"].keys, "KEY_M", "unchanged")
        self.win.start_assign("f13")
        QTest.keyClick(self.win, Qt.Key_G)
        self.assertIsNone(self.win.listener)
        self.assertEqual(self.win.profile.assignments["KEY_F13"].keys, "KEY_G")
        self.assertIn("Map", self.win.profile.assignments["KEY_F13"].note, "the note stays with the button")
        self.assertTrue(self.win.dirty)

    def test_use_default_key_puts_back_the_buttons_default(self):
        self.pick("crysis-remastered")
        self.win.select_control("f14")                       # Crysis had F14 -> 3, which is also the default
        self.assertEqual(self.win.btn_clear.text(), "Use default key")
        self.assertFalse(self.win.btn_clear.isEnabled(), "already the default")
        self.win.profile.assignments["KEY_F14"] = Action("key", keys="KEY_Q")
        self.win.select_control("f14")
        self.assertTrue(self.win.btn_clear.isEnabled())
        self.win.clear_assignment()
        self.assertEqual(self.win.profile.assignments["KEY_F14"].keys, "KEY_3")
        self.win.select_control("thumb_front_bottom")        # Forward: no Crysis setting, default is itself
        self.win.clear_assignment()
        self.assertEqual(self.win.profile.assignments["BTN_EXTRA"].keys, "BTN_EXTRA")

    def test_save_writes_the_game_above_the_desktop_and_keeps_a_backup(self):
        self.pick("crysis-remastered")
        self.win.target.setText("crysisremastered.exe")
        self.win._target_edited()
        self.win.list.currentItem().setCheckState(Qt.Checked)
        r = self.win.save()
        self.assertEqual(r.status, A.SAVED)
        km = self.keymap()
        self.assertEqual([k["name"] for k in km], ["Default Desktop Profile (Fallback)"],
                         "every Crysis button is one key, so all of them are held keys")
        with open(self.cfg) as f:
            mm = yaml.safe_load(f)["modmap"]
        self.assertEqual([m["name"] for m in mm], ["Crysis Remastered"])
        self.assertEqual(mm[0]["application"], {"only": ["crysisremastered.exe"]})
        self.assertEqual(mm[0]["remap"]["KEY_F17"], "KEY_LEFTSHIFT", "sprint is held as long as the button")
        self.assertEqual(len(self.session.applier.backups()), 1)
        self.assertEqual(load_project(self.session.project_path).games[0].enabled, True)
        self.assertFalse(self.win.dirty)

    def test_an_enabled_game_with_no_window_is_caught_before_saving(self):
        self.pick("crysis-remastered")
        self.win.profile.target = None
        self.win.profile.enabled = True
        self.assertTrue(any("needs a window" in p for p in self.win.problems()))

    def test_a_wheel_change_needs_keep(self):
        self.pick("crysis-remastered")
        self.win.target.setText("crysisremastered.exe")
        self.win._target_edited()
        self.win.list.currentItem().setCheckState(Qt.Checked)
        self.win.select_control("wheel_up")
        self.win.set_assignment(Action("key", keys="KEY_1"))
        import unittest.mock as mock
        with mock.patch("uxremap.gui.main_window.QMessageBox.information"):
            r = self.win.save(confirm=lambda: False)
        self.assertEqual(r.status, A.REVERTED_NOT_KEPT)
        self.assertEqual([k["name"] for k in self.keymap()], ["Default Desktop Profile (Fallback)", "Crysis Remastered"],
                         "the original file is back")
        self.assertEqual(self.win.save(confirm=lambda: True).status, A.SAVED)

    def test_new_profile_starts_switched_off_and_duplicate_copies_buttons(self):
        p = self.win.add_profile("Deus Ex: HR")
        self.assertEqual((p.id, p.enabled), ("deus-ex-hr", False))
        got = {s: (a.keys if a.type == "key" else a.type) for s, a in p.assignments.items()}
        self.assertEqual(got, {"KEY_F16": "KEY_1", "KEY_F15": "KEY_2", "KEY_F14": "KEY_3",
                               "BTN_EXTRA": "BTN_EXTRA", "BTN_SIDE": "BTN_SIDE", "KEY_F13": "KEY_4",
                               "KEY_F18": "Super-d", "KEY_F17": "none",
                               "BTN_FORWARD": "BTN_FORWARD", "BTN_BACK": "BTN_BACK"},
                         "the G604 defaults: 1 2 3 / Forward Back 4, Show Desktop / nothing, the tilt as itself")
        self.assertIsNotNone(self.session.project.defaults, "adding a game never drops the defaults")
        self.pick("crysis-remastered")
        self.win.duplicate_profile()
        self.assertEqual(self.win.profile.name, "Crysis Remastered copy")
        self.assertEqual(len(self.win.profile.assignments), 6)

    def test_the_seen_light_and_the_live_profile(self):
        self.pick("crysis-remastered")
        self.win.target.setText("crysisremastered.exe")
        self.win._target_edited()
        self.win.windows = W.parse_journal(JOURNAL)
        self.win._update_seen()
        self.assertIn("seen", self.win.seen.text())
        self.assertNotIn("not", self.win.seen.text())
        self.win.windows = W.parse_journal(JOURNAL)[:1]
        self.win._update_seen()
        self.assertIn("not seen yet", self.win.seen.text())

    def test_the_keep_dialog_reverts_by_itself(self):
        d = KeepDialog(self.win, seconds=1)
        d.timer.setInterval(20)
        self.assertEqual(d.exec(), QDialog.Rejected)

    def test_screenshot_for_the_eyes(self):
        self.pick("crysis-remastered")
        self.win.select_control("f15")
        out = os.environ.get("UXREMAP_SHOT")
        if out:
            APP.processEvents()
            self.assertTrue(self.win.grab().save(out))


if __name__ == "__main__":
    unittest.main()
