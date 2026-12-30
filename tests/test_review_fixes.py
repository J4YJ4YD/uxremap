"""The fixes from the 2026-12-23 code review. Each test names the finding it covers (items 2 to 15; item 1,
a game button set to itself arriving as a tap, waits for a design decision)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from uxremap import applier as A  # noqa: E402
from uxremap import data_version as DV  # noqa: E402
from uxremap import dropin as D  # noqa: E402
from uxremap import setup_state as S  # noqa: E402
from uxremap.generator import effective_rules, touches_core  # noqa: E402
from uxremap.gui import main_window as MW  # noqa: E402
from uxremap.gui import windows as W  # noqa: E402
from uxremap.gui.extras import BackupsDialog  # noqa: E402
from uxremap.gui.first_start import FirstStart  # noqa: E402
from uxremap.gui.session import open_session, xremap_check  # noqa: E402
from uxremap.gui.setup_dialog import SetupDialog  # noqa: E402
from uxremap.gui.start_context import SandboxMachine  # noqa: E402
from uxremap.input_devices import parse_devices  # noqa: E402
from uxremap.model import SCHEMA_VERSION, canonical_signal, load_device  # noqa: E402
from uxremap.xremap_env import NOT_FOUND  # noqa: E402
from tests.test_applier import FakeService, validate  # noqa: E402

APP = QApplication.instance() or QApplication([])
G604 = parse_devices('I: Bus=0003 Vendor=046d Product=4085 Version=1\nN: Name="Logitech G604 "\n'
                     f'H: Handlers=event11\nB: KEY={((1 << 30) | (1 << 44) | (1 << 57)):x}\n')


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class UnfinishedSave(unittest.TestCase):
    """Item 3: a save cut off during the Keep countdown is never undone, and the next save loses the last good config."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, "config.yml")
        write(self.cfg, "v0\n")
        self.ap = A.Applier(self.cfg, FakeService(self.cfg), validate, settle_seconds=0)
        self.assertEqual(self.ap.save("v1\n").status, A.SAVED)
        shutil.copy2(self.cfg, self.ap.previous_path)        # what a save of v2 leaves when UXremap dies mid-countdown
        write(self.cfg, "v2 never kept\n")

    def tearDown(self):
        self.tmp.cleanup()

    def backups(self):
        return {n: read(p) for n, p in self.ap.backups()}

    def test_the_leftover_is_the_config_from_before(self):
        self.assertEqual(self.ap.leftover(), "v1\n")

    def test_the_next_save_keeps_the_proven_config_not_the_unkept_one(self):
        self.assertEqual(self.ap.save("v3\n").status, A.SAVED)
        self.assertEqual(self.backups(), {1: "v1\n", 2: "v0\n"}, "the change that was never kept is not a backup")
        self.assertFalse(self.ap.interrupted())

    def test_a_failed_save_after_it_goes_back_to_the_proven_config(self):
        self.assertEqual(self.ap.save("v3 BROKEN\n").status, A.REVERTED_START)
        self.assertEqual(read(self.cfg), "v1\n")
        self.assertFalse(self.ap.interrupted())

    def test_putting_the_leftover_back(self):
        self.assertEqual(self.ap.restore_leftover().status, A.SAVED)
        self.assertEqual(read(self.cfg), "v1\n")
        self.assertEqual(self.backups(), {1: "v0\n"}, "the unkept change is dropped, not kept as a backup")
        self.assertIsNone(self.ap.leftover())
        self.assertEqual(self.ap.restore_leftover().status, A.REJECTED, "nothing left to undo")

    def test_a_leftover_that_matches_the_config_is_cleared(self):
        write(self.cfg, "v1\n")                               # put back by hand
        self.assertIsNone(self.ap.leftover())
        self.assertEqual(self.ap.save("v1\n").status, A.UNCHANGED)
        self.assertFalse(self.ap.interrupted())

    def test_the_backups_list_offers_it_first(self):
        dlg = BackupsDialog(None, self.ap)
        self.assertEqual(dlg.list.item(0).data(0x0100)[0], 0)  # Qt.UserRole
        self.assertIn("unfinished save", dlg.list.item(0).text())
        dlg.list.setCurrentRow(0)
        dlg._restore()
        self.assertEqual(dlg.chosen, 0)


class ReadingConfigs(unittest.TestCase):
    """Item 2 (the parts below the window), item 8, item 12, item 14, item 15."""

    def test_a_broken_old_config_does_not_stop_a_save(self):
        """Item 2: touches_core read the old config and raised on YAML broken by hand, so Save did nothing."""
        dev = load_device("g604")
        middle = "keymap:\n  - name: D\n    remap:\n      BTN_MIDDLE: KEY_A\n"
        side = "keymap:\n  - name: D\n    remap:\n      KEY_F13: KEY_A\n"
        self.assertTrue(touches_core("keymap: [\n  - oops", middle, dev), "any click or wheel rule counts as a change")
        self.assertFalse(touches_core("keymap: [\n  - oops", side, dev))

    def test_yaml_that_is_not_a_config_has_no_rules(self):
        self.assertEqual(effective_rules("- a\n- b\n"), {})
        self.assertEqual(effective_rules("keymap: 5\n"), {})
        self.assertEqual(effective_rules("keymap:\n  - remap: 5\n  - 7\n"), {})

    def test_a_validator_that_hangs_or_is_missing_is_reported(self):
        for err in (subprocess.TimeoutExpired("xremap", 20), FileNotFoundError("xremap")):
            def validator(path, err=err):
                raise err
            with tempfile.NamedTemporaryFile("w", suffix=".yml") as f:
                said = xremap_check(validator, f.name, None)
            self.assertEqual(len(said), 1)
            self.assertIn("UXremap changed nothing", said[0])

    def test_an_unclosed_quote_on_the_start_line(self):
        self.assertEqual(D.configs_of('/usr/bin/xremap "a.yml'), [])
        unit = '[Service]\nExecStart=/usr/bin/xremap "a.yml\n'
        f = S.Facts(program="/usr/bin/xremap", unit="xremap.service",
                    unit_files=[("/home/u/.config/systemd/user/xremap.service", unit)],
                    running=[S.Running(10, ["/usr/bin/xremap"], "xremap.service", True)])
        st = S.classify(f, "/home/u/.config/uxremap/xremap.yml")
        self.assertEqual(st.case, S.OTHER_START)
        self.assertIn("cannot be read", " ".join(st.why))

    def test_the_not_found_text_points_at_a_real_option(self):
        self.assertIn("--program", NOT_FOUND)
        self.assertNotIn("Settings", NOT_FOUND)

    def test_profiles_that_are_not_an_object(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "profiles.json")
            for text in ("[]", "5", '"x"', "null"):
                write(path, text)
                with self.assertRaises(ValueError):
                    DV.open_profiles(path)
                with self.assertRaises(ValueError):
                    DV.peek_device_id(path)
            write(path, json.dumps({"version": SCHEMA_VERSION, "device_id": "g604", "profiles": 5}))
            with self.assertRaises(ValueError):
                DV.open_profiles(path)
            self.assertEqual(read(path), json.dumps({"version": SCHEMA_VERSION, "device_id": "g604", "profiles": 5}),
                             "nothing was written")

    def test_an_empty_signal_stays_empty(self):
        self.assertEqual(canonical_signal(""), "")
        self.assertEqual(canonical_signal("   "), "")
        self.assertEqual(canonical_signal("f13"), "KEY_F13")


class PickWindow(unittest.TestCase):
    def test_each_heroic_game_can_be_picked(self):
        """Item 7: every game Proton runs without a Steam id reports steam_app_default."""
        seen = [("Game A", "steam_app_default"), ("Kate", "org.kde.kate"), ("Game B", "steam_app_default"),
                ("Game A", "steam_app_default"), ("Other file", "org.kde.kate")]
        self.assertEqual(W.distinct_recent(seen), [("Other file", "org.kde.kate"), ("Game A", "steam_app_default"),
                                                    ("Game B", "steam_app_default")])


class ChooseASignal(unittest.TestCase):
    def test_a_typed_name_xremap_does_not_know_is_refused(self):
        """Item 11: the Choose… list is editable."""
        with tempfile.TemporaryDirectory() as d:
            dev = load_device("g604")
            dlg = SetupDialog(dev, [], data_dir=d)
            c = next(c for c in dlg.device.controls if not c.core)
            before = c.signal
            dlg.ask_choose = lambda c: "KEY_NOPE"
            self.assertFalse(dlg.choose(c))
            self.assertEqual(c.signal, before)
            self.assertIn("not a signal xremap knows", dlg.hint.text())
            dlg.ask_choose = lambda c: "key_f24"              # any spelling of a real one is fine
            self.assertTrue(dlg.choose(c))
            self.assertEqual(c.signal, "KEY_F24")


class TheWindow(unittest.TestCase):
    """Items 2, 4, 5, 6, 9, 10 and 13, on a sandbox."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-review-test-")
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

    def open(self, scenario="existing-user"):
        self.ctx = c = SandboxMachine(self.tmp, scenario)
        c.devices = lambda: G604
        d = FirstStart(c, load_device("g604"))
        if d.result() != QDialog.Accepted:
            d.go.click()
        self.assertEqual(d.result(), QDialog.Accepted, d.status.text())
        s = open_session(practice=False, device_id="g604", data_dir=c.data_dir, sandbox=self.tmp, live=d.live)
        self.patch(MW, "default_nodes", lambda usb: [])
        self.warned = []
        self.patch(MW.QMessageBox, "warning", staticmethod(lambda *a: self.warned.append(a[1:]) or None))
        self.win = MW.MainWindow(s)
        self.win.timer.stop()
        return self.win

    def test_a_save_that_raises_is_reported_and_the_window_stays(self):
        win = self.open()
        win.add_profile("Halo")
        self.patch(win.s, "save", lambda confirm: (_ for _ in ()).throw(subprocess.TimeoutExpired("xremap", 20)))
        self.assertIsNone(win.save())
        self.assertEqual(self.warned[0][0], "Not saved")
        self.assertTrue(win.dirty, "the change is still there to save")

    def test_a_config_broken_by_hand_is_replaced_by_save(self):
        win = self.open()
        write(win.s.applier.config_path, "keymap: [\n  - oops")
        win.add_profile("Halo")
        r = win.save(confirm=lambda: True)
        self.assertEqual(r.status, A.SAVED, r.detail)
        self.assertEqual(self.warned, [])

    def test_save_stays_off_after_stop(self):
        """Item 4."""
        win = self.open()
        self.assertTrue(win.stop_using(confirm=lambda: True).ok)
        win.add_profile("Halo")                             # an edit after stopping
        self.assertFalse(win.btn_save.isEnabled())
        self.assertIn("stopped", win.btn_save.toolTip())
        self.assertIsNone(win.save(confirm=lambda: True))
        self.assertFalse(os.path.exists(os.path.join(self.ctx.unit_dir, "xremap.service.d", D.DROPIN_NAME)))

    def test_the_listener_is_rebuilt_after_a_save(self):
        """Item 5: xremap's output device is a new one after a restart."""
        win = self.open()
        calls = []
        self.patch(win, "_listen", lambda on: calls.append(on))
        win.add_profile("Halo")
        win.save(confirm=lambda: True)
        self.assertEqual(calls[:1], [False], "the old listener is closed first")

    def test_an_edit_does_not_read_the_journal(self):
        """Item 10: journalctl runs on the timer, not on every edit, and only while the window is in front."""
        win = self.open()
        reads = []
        self.patch(MW.W, "seen_windows", lambda unit: reads.append(unit) or [])
        win.add_profile("Halo")
        win._changed()
        self.assertEqual(reads, [])
        win.timer.start(2000)
        APP.sendEvent(win, QEvent(QEvent.ActivationChange))  # offscreen: never the active window
        self.assertFalse(win.timer.isActive())

    def test_a_new_button_with_passthrough_on_is_something_to_save(self):
        """Item 6: the pass-through block lists every button, so a new one changes the config."""
        win = self.open()
        win.chk_pass.setChecked(True)
        self.assertEqual(win.save(confirm=lambda: True).status, A.SAVED)
        self.assertFalse(win.dirty)
        new = win.s.device.copy()
        spare = next(c for c in new.controls if not c.core)
        added = type(spare)(id="extra1", name="New button", signal="KEY_F24", x=0.5, y=0.5)
        new.controls.append(added)
        self.assertEqual(win.take_device(new), [])
        self.assertTrue(win.dirty)
        self.assertIn("Save writes it", win.status.text())

    def test_a_damaged_backup_companion_changes_nothing(self):
        """Item 9: the profiles beside a backup are read in full before the config is swapped."""
        win = self.open()
        win.add_profile("Halo")
        self.assertEqual(win.save(confirm=lambda: True).status, A.SAVED)
        win.chk_pass.setChecked(True)                       # a second save that changes the config
        self.assertEqual(win.save(confirm=lambda: True).status, A.SAVED)
        ap = win.s.applier
        self.assertTrue(os.path.exists(ap.companion_path(1)))
        write(ap.companion_path(1), json.dumps({"version": SCHEMA_VERSION, "device_id": "g604", "profiles": 5}))
        before = read(ap.config_path)
        with self.assertRaises(ValueError):
            win.s.restore(1, lambda: True)
        self.assertEqual(read(ap.config_path), before)

    def test_stop_is_off_when_the_person_put_our_file_on_their_own_line(self):
        """Item 13: no drop-in of ours to take away, so Stop must not claim it worked."""
        win = self.open()
        self.assertTrue(win.btn_stop.isEnabled())
        path = S.dropin_path(win.s.live.unit, win.s.live.unit_dir)
        write(path, "[Service]\n# the person's own\n")
        win._stop_state()
        self.assertFalse(win.btn_stop.isEnabled())
        self.assertIn("own xremap start line", win.btn_stop.toolTip())


if __name__ == "__main__":
    unittest.main()
