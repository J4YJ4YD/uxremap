"""Step 4: safe updates. UXremap's own data keeps every detail across versions, an older format is copied
aside before it is converted, data from a newer UXremap is never written, a saved mouse layout is never
replaced, and an xremap that rejects the running config is reported, not fixed behind anyone's back."""
import glob
import json
import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

from uxremap import data_version as DV  # noqa: E402
from uxremap import model  # noqa: E402
from uxremap.gui import main_window as MW  # noqa: E402
from uxremap.gui.session import ReadOnly, open_session, xremap_check  # noqa: E402
from uxremap.sandbox import SandboxWorld  # noqa: E402
from uxremap.xremap_env import find_program  # noqa: E402

APP = QApplication.instance() or QApplication([])
HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "upgrade")
XREMAP = find_program(None)


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return json.load(f)


def raw(path):
    with open(path, "rb") as f:
        return f.read()


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-updates-test-")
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

    def profiles_file(self, data):
        path = os.path.join(self.tmp, "profiles.json")
        write_json(path, data)
        return path

    def world(self, profiles=None, layout=None):
        """A sandbox new user whose UXremap data is already there."""
        w = SandboxWorld(self.tmp, "new-user", XREMAP)
        if profiles is not None:
            write_json(os.path.join(w.data_dir, "profiles.json"), profiles)
        if layout is not None:
            write_json(model.user_device_path("g604", w.data_dir), layout)
        return w

    def session(self):
        return open_session(practice=False, device_id="g604", sandbox=self.tmp)


class EarlierFormats(Base):
    def test_every_saved_earlier_format_opens_with_nothing_lost(self):
        names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(FIXTURES, "*.json")))
        self.assertGreaterEqual(len(names), 2)
        for name in names:
            original = fixture(name)
            path = self.profiles_file(original)
            before = raw(path)
            opened = DV.open_profiles(path)
            self.assertEqual(opened.project.to_dict(), original, name)
            self.assertEqual((opened.read_only, opened.note), ("", ""), name)
            self.assertEqual(raw(path), before, f"{name}: opening the current format writes nothing")
            self.assertEqual(glob.glob(os.path.join(self.tmp, "profiles.v*")), [], name)

    @unittest.skipUnless(XREMAP, "xremap is not installed")
    def test_data_from_before_defaults_gains_only_the_defaults_profile(self):
        original = fixture("profiles-format1-before-defaults.json")
        w = self.world(profiles=original)
        s = self.session()
        self.assertIsNotNone(s.project.defaults)
        saved = json.loads(raw(os.path.join(w.data_dir, "profiles.json")))
        self.assertEqual([p for p in saved["profiles"] if p["kind"] != "defaults"], original["profiles"])
        self.assertEqual({k: v for k, v in saved.items() if k != "profiles"},
                         {k: v for k, v in original.items() if k != "profiles"})


class Converting(Base):
    def with_format_2(self, step=None):
        self.patch(model, "SCHEMA_VERSION", 2)
        self.patch(DV, "MIGRATIONS", {1: step or (lambda d: {**d, "settings": {**d["settings"], "step1": True}})})

    def test_an_older_format_is_copied_aside_then_converted(self):
        self.with_format_2()
        path = self.profiles_file(fixture("profiles-format1.json"))
        before = raw(path)
        opened = DV.open_profiles(path)
        aside = os.path.join(self.tmp, "profiles.v1.json")
        self.assertEqual(raw(aside), before, "the copy is the old file, byte for byte")
        now = json.loads(raw(path))
        self.assertEqual((now["version"], now["settings"]["step1"]), (2, True))
        self.assertIn("profiles.v1.json", opened.note)
        self.assertEqual(opened.read_only, "")
        DV.open_profiles(path)                                      # the second start: nothing to convert
        self.assertEqual(sorted(os.listdir(self.tmp)), ["profiles.json", "profiles.v1.json"])

    def test_an_earlier_copy_is_never_overwritten(self):
        self.with_format_2()
        path = self.profiles_file(fixture("profiles-format1.json"))
        earlier = os.path.join(self.tmp, "profiles.v1.json")
        with open(earlier, "w") as f:
            f.write("an earlier copy\n")
        DV.open_profiles(path)
        self.assertEqual(raw(earlier), b"an earlier copy\n")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "profiles.v1-2.json")))

    def test_no_copy_means_no_conversion(self):
        self.with_format_2()
        path = self.profiles_file(fixture("profiles-format1.json"))
        before = raw(path)

        def refuse(*a, **k):
            raise OSError("disk full")
        self.patch(DV.shutil, "copy2", refuse)
        opened = DV.open_profiles(path)
        self.assertIn("could not be copied aside", opened.read_only)
        self.assertEqual(raw(path), before)

    def test_a_failed_conversion_changes_nothing(self):
        def broken(d):
            raise ValueError("this step is broken")
        self.with_format_2(broken)
        path = self.profiles_file(fixture("profiles-format1.json"))
        before = raw(path)
        with self.assertRaises(ValueError):
            DV.open_profiles(path)
        self.assertEqual(raw(path), before)
        self.assertEqual(os.listdir(self.tmp), ["profiles.json"])

    def test_a_missing_step_changes_nothing(self):
        self.with_format_2()
        self.patch(model, "SCHEMA_VERSION", 3)                      # 1 -> 2 exists, 2 -> 3 does not
        path = self.profiles_file(fixture("profiles-format1.json"))
        before = raw(path)
        with self.assertRaises(ValueError):
            DV.open_profiles(path)
        self.assertEqual(raw(path), before)


@unittest.skipUnless(XREMAP, "xremap is not installed")
class NewerData(Base):
    def newer(self):
        d = fixture("profiles-format1-before-defaults.json")       # no defaults: opening must not add them
        d["version"] = 99
        d["settings"]["from_the_future"] = {"kept": True}
        return d

    def test_newer_profiles_are_shown_but_never_written(self):
        w = self.world(profiles=self.newer())
        path = os.path.join(w.data_dir, "profiles.json")
        before = raw(path)
        s = self.session()
        self.assertIn("newer UXremap", s.read_only)
        self.assertEqual(raw(path), before, "no defaults added, nothing converted")
        self.patch(MW, "default_nodes", lambda usb: [])
        self.win = win = MW.MainWindow(s)
        win.timer.stop()
        self.assertIn("newer UXremap", win.status.text())
        win.add_profile("Halo")                                     # an edit is possible, a save is not
        self.assertFalse(win.btn_save.isEnabled())
        self.assertFalse(win.pulse.running)
        self.assertFalse(win.btn_backups.isEnabled() or win.btn_setup.isEnabled())
        with self.assertRaises(ReadOnly):
            s.save(lambda: True)
        self.patch(win, "_ask_save_on_close", lambda: self.fail("nothing can be saved, so nothing is asked"))
        self.assertTrue(win.close())
        self.win = None
        self.assertEqual(raw(path), before)

    def test_newer_profiles_this_version_cannot_read_stop_it_without_writing(self):
        d = self.newer()
        d["profiles"] = [{"id": "x", "shape": "unknown to format 1"}]
        w = self.world(profiles=d)
        path = os.path.join(w.data_dir, "profiles.json")
        before = raw(path)
        with self.assertRaisesRegex(RuntimeError, "cannot show them"):
            self.session()
        self.assertEqual(raw(path), before)

    def test_a_backup_from_a_newer_uxremap_is_not_restored(self):
        self.world(profiles=fixture("profiles-format1.json"))
        self.patch(MW, "default_nodes", lambda usb: [])
        self.win = win = MW.MainWindow(self.session())
        win.timer.stop()
        keep = lambda: True                                         # noqa: E731  the fixture swaps a click: "Keep"
        self.assertTrue(win.save(keep).ok)
        win.add_profile("Halo", target=MW.Target("class", ["halo"]), enabled=True)
        self.assertTrue(win.save(keep).ok)                          # backup 1 now holds the first save
        companion = win.s.applier.companion_path(1)
        data = json.loads(raw(companion))
        data["version"] = 99
        write_json(companion, data)
        config, profiles = raw(win.s.applier.config_path), raw(win.s.project_path)

        class PickBackup1:                                          # the Backups list, with backup 1 picked
            chosen = 1

            def __init__(self, *a):
                pass

            def exec(self):
                return MW.QDialog.Accepted
        self.patch(MW, "BackupsDialog", PickBackup1)
        self.patch(MW.QMessageBox, "question", staticmethod(lambda *a: MW.QMessageBox.Yes))
        win.show_backups()                                          # the real Backups path, "Yes, put it back"
        self.assertIn("Backup 1 was not restored: its profiles were made by a newer UXremap", win.status.text())
        self.assertEqual((raw(win.s.applier.config_path), raw(win.s.project_path)), (config, profiles))


class Layouts(Base):
    def builtin(self, revision):
        """UXremap's own layouts, as a later release would ship them."""
        folder = os.path.join(self.tmp, "shipped")
        shutil.copytree(model.SHIPPED_DEVICES, folder)
        path = os.path.join(folder, "g604", "device.json")
        d = json.loads(raw(path))
        d["revision"] = revision
        write_json(path, d)
        self.patch(model, "SHIPPED_DEVICES", folder)

    def saved_layout(self, **extra):
        d = model.Device.load(model.shipped_device_path("g604")).to_dict()
        d.pop("based_on", None)
        d["controls"][0]["name"] = "My own name for it"
        d.update(extra)
        return d

    def test_a_saved_layout_is_kept_and_a_newer_builtin_is_only_offered(self):
        data_dir = os.path.join(self.tmp, "data")
        path = model.user_device_path("g604", data_dir)
        write_json(path, self.saved_layout(based_on=1))
        before = raw(path)
        self.builtin(2)
        device = model.load_device("g604", data_dir)
        self.assertEqual(device.controls[0].name, "My own name for it")
        self.assertEqual(device.newer_builtin, 2)
        self.assertEqual(raw(path), before)

    def test_a_layout_saved_before_revisions_existed_is_not_nagged(self):
        data_dir = os.path.join(self.tmp, "data")
        write_json(model.user_device_path("g604", data_dir), self.saved_layout())
        self.builtin(5)
        self.assertEqual(model.load_device("g604", data_dir).newer_builtin, 0)

    def test_saving_a_layout_records_its_format_and_the_builtin_seen(self):
        data_dir = os.path.join(self.tmp, "data")
        self.builtin(3)
        model.save_device(model.load_device("g604", data_dir), data_dir)
        saved = json.loads(raw(model.user_device_path("g604", data_dir)))
        self.assertEqual((saved["format"], saved["based_on"]), (model.DEVICE_FORMAT, 3))
        self.assertNotIn("revision", saved, "a saved copy is the person's, not a built-in revision")
        self.assertEqual(model.load_device("g604", data_dir).newer_builtin, 0)

    def test_a_layout_from_a_newer_uxremap_is_never_overwritten(self):
        data_dir = os.path.join(self.tmp, "data")
        path = model.user_device_path("g604", data_dir)
        write_json(path, self.saved_layout(format=99))
        before = raw(path)
        with self.assertRaises(ValueError):
            model.save_device(model.load_device("g604", data_dir), data_dir)
        self.assertEqual(raw(path), before)

    @unittest.skipUnless(XREMAP, "xremap is not installed")
    def test_the_session_offers_and_protects(self):
        w = self.world(profiles=fixture("profiles-format1.json"), layout=self.saved_layout(based_on=1))
        self.builtin(2)
        s = self.session()
        self.assertTrue(any("updated layout" in n for n in s.notes), s.notes)
        self.assertEqual(s.read_only, "")
        write_json(model.user_device_path("g604", w.data_dir), self.saved_layout(format=99))
        self.assertIn("layout", self.session().read_only)


class XremapAtStart(Base):
    def test_a_rejected_config_is_reported(self):
        path = os.path.join(self.tmp, "config.yml")
        with open(path, "w") as f:
            f.write("keymap: []\n")
        said = xremap_check(lambda p: (False, "Error: unknown key KEY_NOPE\nmore detail"), path, None)
        self.assertEqual(len(said), 1)
        self.assertIn("does not accept the config it runs from: Error: unknown key KEY_NOPE", said[0])
        self.assertIn("changed nothing", said[0])
        self.assertEqual(xremap_check(lambda p: (True, ""), path, None), [])

    @unittest.skipUnless(XREMAP, "xremap is not installed")
    def test_with_the_real_xremap_nothing_is_changed(self):
        w = self.world(profiles=fixture("profiles-format1.json"))
        with open(w.our_config, "w") as f:
            f.write("keymap:\n  - remap:\n      NOT_A_REAL_KEY: KEY_A\n")
        before = raw(w.our_config)
        s = self.session()
        said = [n for n in s.notes if "does not accept" in n]
        self.assertEqual(len(said), 1, s.notes)
        self.assertRegex(said[0], r"^xremap \d[^ ]* does not accept .*Unknown key 'NOT_A_REAL_KEY'")
        self.assertEqual(raw(w.our_config), before)


if __name__ == "__main__":
    unittest.main()
