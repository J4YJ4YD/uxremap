import os
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import yaml
from PySide6.QtWidgets import QApplication, QDialog

from uxremap import applier as A
from uxremap.generator import generate, import_config
from uxremap.gui import extras as X
from uxremap.gui import main_window as MW
from uxremap.gui import toggles as T
from uxremap.gui.main_window import MainWindow
from uxremap.gui.session import PracticeService, Session
from uxremap.model import Device, Target, shipped_device_path

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "example-config.yml")
APP = QApplication.instance() or QApplication([])
DEV = Device.load(shipped_device_path("g604"))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def fixture():
    return read(FIXTURE)


class ImportKnowsItsOwnBlock(unittest.TestCase):
    def test_the_passthrough_block_comes_back_as_the_setting_not_a_profile(self):
        project, _ = import_config(fixture(), DEV)
        text = generate(project, DEV, include_passthrough=True)
        back, _ = import_config(text, DEV)
        self.assertNotIn("UXremap (editor pass-through)", [p.name for p in back.profiles])
        self.assertTrue(back.settings.get("passthrough"))

    def test_check_import_says_same_meaning_for_a_config_uxremap_wrote(self):
        """A game with a launch (a keymap block) among games with held keys only (modmap blocks), plus
        UXremap's own window block: what UXremap writes must read back as the same profiles in the same order."""
        from uxremap.generator import same_meaning
        from uxremap.model import Action, Profile, Project
        def game(name, title, **assigns):
            return Profile(id=name.lower(), name=name, kind="game", enabled=True, target=Target("title", [title]),
                           assignments=assigns)
        a = game("Alpha", "/^Alpha$/", BTN_SIDE=Action(type="key", keys="KEY_R"))
        b = game("Bravo", "/^Bravo$/", BTN_EXTRA=Action(type="launch", argv=["/bin/true"]))
        c = game("Charlie", "/^Charlie$/", BTN_SIDE=Action(type="key", keys="KEY_C"),
                 BTN_EXTRA=Action(type="launch", argv=["/bin/false"]))
        desktop = Profile(id="desktop", name="Desktop", kind="desktop", assignments={})
        project = Project(device_id=DEV.id, profiles=[a, b, c, desktop], settings={"passthrough": True})
        text = generate(project, DEV, include_passthrough=True)
        back, _ = import_config(text, DEV)
        self.assertEqual([p.name for p in back.profiles], ["Alpha", "Bravo", "Charlie", "Desktop"])
        again = generate(back, DEV, include_passthrough=bool(back.settings.get("passthrough")))
        self.assertTrue(same_meaning(text, again)[0], same_meaning(text, again)[1])
        import contextlib
        import io
        from uxremap import __main__ as M
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as f:
            f.write(text)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):                   # no xremap here: the meaning check alone
                code = M.main(["--program", "/nonexistent/xremap", "check-import", f.name])
        finally:
            os.remove(f.name)
        self.assertIn("round trip: SAME MEANING", out.getvalue())
        self.assertEqual(code, 0)


class Toggles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def desktop(self, name, body):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\nType=Application\n" + body)
        return path

    def test_a_class_with_a_quote_cannot_break_the_script(self):
        app = T.App(id="odd", name="Odd", argv=["odd"])
        for mode in T.MODES:
            text = T.script_text(app, "it's", mode, "typed in", "2026-12-14", os.path.join(self.tmp, "odd-toggle.sh"))
            r = subprocess.run(["bash", "-n", "-c", text], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{mode}: {r.stderr}")

    def test_reading_the_menu(self):
        self.desktop("org.kde.dolphin.desktop", "Name=Dolphin\nExec=dolphin %u\nStartupWMClass=dolphin\n")
        self.desktop("hidden.desktop", "Name=Hidden\nExec=x\nNoDisplay=true\n")
        self.desktop("viewer.desktop", 'Name=Viewer\nExec="/opt/my app/view" --file %F 100%%\n')
        apps = T.installed_apps([self.tmp])
        self.assertEqual([a.name for a in apps], ["Dolphin", "Viewer"])
        self.assertEqual(apps[0].argv, ["dolphin"])
        self.assertEqual(apps[1].argv, ["/opt/my app/view", "--file", "100%"])

    def test_the_class_xremap_has_seen_wins_over_the_desktop_file(self):
        app = T.App(id="org.kde.dolphin", name="Dolphin", argv=["dolphin"], wm_class="dolphin")
        self.assertEqual(T.guess_class(app, ["firefox", "org.kde.dolphin"]), ("org.kde.dolphin", "seen"))
        self.assertEqual(T.guess_class(app, ["firefox"]), ("dolphin", "desktop file"))
        self.assertEqual(T.class_pattern("org.kde.dolphin"), r"^org\.kde\.dolphin$")

    def test_each_kind_of_script_is_valid_bash_and_nothing_is_replaced(self):
        app = T.App(id="org.kde.dolphin", name="Dolphin", argv=["dolphin"])
        for mode in T.MODES:
            path = os.path.join(self.tmp, f"{mode}.sh")
            T.write_script(path, T.script_text(app, "org.kde.dolphin", mode, "seen", "2026-10-14", path))
            self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0, mode)
            self.assertTrue(os.access(path, os.X_OK))
        text = read(os.path.join(self.tmp, "another.sh"))
        self.assertIn("kdotool search --class '^org\\.kde\\.dolphin$'", text)
        self.assertEqual(text.count("dolphin &"), 2, "open it, and open another when it is in front")
        with self.assertRaises(FileExistsError):
            T.write_script(os.path.join(self.tmp, "focus.sh"), "x")

    def test_a_script_uxremap_made_is_updated_to_the_new_choice(self):
        apps = [T.App(id="org.fooyin.fooyin", name="fooyin", argv=["fooyin"])]
        path = os.path.join(self.tmp, "fooyin-toggle.sh")
        first = X.ToggleDialog(None, ["org.fooyin.fooyin"], apps=apps, bin_dir=self.tmp, today="2026-10-14")
        first.list.setCurrentRow(0)
        if not shutil.which("kdotool"):
            self.skipTest("kdotool is not installed here")
        first.make()                                                     # bring to front only
        self.assertNotIn("windowminimize", read(path))
        again = X.ToggleDialog(None, ["org.fooyin.fooyin"], apps=apps, bin_dir=self.tmp, today="2026-10-15")
        again.list.setCurrentRow(0)
        self.assertIn("made by UXremap earlier", again.where.text())
        next(b for b in again.modes.buttons() if b.property("mode") == "minimize").setChecked(True)
        again.make()                                                     # minimise when already in front
        self.assertIn('kdotool windowminimize "$ACTIVE"', read(path))
        self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0)
        self.assertTrue(os.access(path, os.X_OK))
        self.assertFalse(os.path.exists(path + ".uxremap-tmp"))

    def test_a_held_button_runs_the_script_once(self):
        """Held, the tilt repeats every 33 ms, and each run toggled again."""
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        log = os.path.join(self.tmp, "kdotool.log")
        with open(os.path.join(bin_dir, "kdotool"), "w") as f:      # a stand-in: the app is open, not in front
            f.write(f'#!/bin/sh\necho "$1" >>{log}\ncase "$1" in search) echo 7;; getactivewindow) echo 3;; esac\n')
        os.chmod(os.path.join(bin_dir, "kdotool"), 0o755)
        app = T.App(id="google-messages", name="Google Messages", argv=["true"])
        path = os.path.join(self.tmp, "google-messages-toggle.sh")
        T.write_script(path, T.script_text(app, "FFPWA-01", "minimize", "seen", "2026-10-15", path))
        env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"], XDG_RUNTIME_DIR=self.tmp)

        def press():
            subprocess.run([path], env=env, check=True)

        def acted():
            with open(log) as f:
                return [line for line in f.read().split() if line in ("windowactivate", "windowminimize")]

        press()
        for _ in range(12):                                           # held for about 0.6 s past the first press
            time.sleep(0.05)
            press()
        self.assertEqual(acted(), ["windowactivate"], "the repeats are ignored")
        time.sleep(T.PAUSE_MS / 1000 + 0.1)                           # let go, then press again
        press()
        self.assertEqual(len(acted()), 2, "a new press after the pause works")

    def test_the_dialog_makes_the_script_and_reuses_an_existing_one(self):
        apps = [T.App(id="org.kde.kate", name="Kate", argv=["kate", "-b"], wm_class="kate")]
        dlg = X.ToggleDialog(None, ["org.kde.kate"], apps=apps, bin_dir=self.tmp, today="2026-10-14")
        dlg.list.setCurrentRow(0)
        self.assertEqual(dlg.cls.text(), "org.kde.kate")
        self.assertIn("✔", dlg.cls_note.text())
        if not shutil.which("kdotool"):
            self.skipTest("kdotool is not installed here")
        dlg.make()
        path = os.path.join(self.tmp, "kate-toggle.sh")
        self.assertEqual(dlg.result_path, path)
        self.assertIn("kate -b &", read(path))
        with open(path, "w") as f:
            f.write("# a hand edit\n")
        dlg2 = X.ToggleDialog(None, [], apps=apps, bin_dir=self.tmp)
        dlg2.list.setCurrentRow(0)
        self.assertIn("your own script", dlg2.where.text())
        dlg2.make()
        self.assertEqual(read(path), "# a hand edit\n", "an existing script is used, never replaced")


class BackupsKeepTheirProfiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")
        self.cfg = os.path.join(self.tmp, "config.yml")
        shutil.copy(FIXTURE, self.cfg)
        project, _ = import_config(fixture(), DEV)
        self.s = Session(device=DEV, project=project,
                         applier=A.Applier(self.cfg, PracticeService(), lambda p: (True, ""), settle_seconds=0),
                         project_path=os.path.join(self.tmp, "profiles.json"), practice=True, data_dir=self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_restore_brings_back_the_config_and_the_profiles_that_made_it(self):
        self.assertEqual(self.s.save(None).status, A.SAVED)        # 1: the hand-written file becomes backup 1
        self.assertIsNone(self.s.applier.companion_text(1), "no profiles made the hand-written file")
        self.s.project.games[0].name = "Crysis renamed"            # still switched off: not in the file at all
        self.s.project.desktop.assignments.pop("KEY_F18")
        self.assertEqual(self.s.save(None).status, A.SAVED)        # 2: save 1's config becomes backup 1
        self.assertIsNotNone(self.s.applier.companion_text(1))
        self.assertEqual(len(self.s.applier.backups()), 2)
        r = self.s.restore(2, None)                               # the original
        self.assertEqual(r.status, A.SAVED)
        self.assertEqual(read(self.cfg), fixture())
        self.assertIn("KEY_F18", self.s.project.desktop.assignments)
        self.assertEqual(self.s.project.games[0].name, "Crysis Remastered", "re-read from the original file")
        r = self.s.restore(1, None)                               # the second save, profiles and all
        self.assertEqual(r.status, A.SAVED)
        self.assertNotIn("KEY_F18", self.s.project.desktop.assignments)
        self.assertEqual(self.s.project.games[0].name, "Crysis renamed", "a switched-off profile comes back too")
        live = read(self.cfg)
        kept = [read(path) for _n, path in self.s.applier.backups()]
        self.assertEqual(len(kept), 2, "three different configs in all; the live one is not kept twice")
        self.assertNotIn(live, kept)

    def test_a_save_clears_the_hand_edited_warning(self):
        self.s.hand_edited = True
        self.assertEqual(self.s.save(None).status, A.SAVED)
        self.assertFalse(self.s.hand_edited, "after a save, the file is UXremap's again")

    def test_the_list_says_what_each_backup_holds(self):
        self.s.project.settings["passthrough"] = True
        self.s.save(None)
        self.s.save(None)
        self.assertEqual(X.summary(read(self.cfg)), "Default Desktop Profile (Fallback), pass-through on")
        dlg = X.BackupsDialog(None, self.s.applier)
        self.assertEqual(dlg.list.count(), 1)
        self.assertIn("written before UXremap", dlg.list.item(0).text())
        dlg._restore()
        self.assertEqual(dlg.chosen, 1)


class WindowExtras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-test-")
        cfg = os.path.join(self.tmp, "config.yml")
        shutil.copy(FIXTURE, cfg)
        project, _ = import_config(fixture(), DEV)
        self.s = Session(device=DEV, project=project,
                         applier=A.Applier(cfg, PracticeService(), lambda p: (True, ""), settle_seconds=0),
                         project_path=os.path.join(self.tmp, "profiles.json"), practice=True, data_dir=self.tmp)
        self.win = MainWindow(self.s)
        self.win.timer.stop()
        self.saved = {}

    def tearDown(self):
        for (obj, name), orig in self.saved.items():
            setattr(obj, name, orig)
        self.win.dirty = False
        self.win.close()
        shutil.rmtree(self.tmp)

    def patch(self, obj, name, value):
        self.saved.setdefault((obj, name), getattr(obj, name))
        setattr(obj, name, value)

    def test_a_picked_title_with_a_comma_survives_the_field(self):
        p = self.win.add_profile("Halo Reach")
        p.target = Target("title", [MW.title_pattern("Halo: Reach, Remastered")])
        self.win._fill_profiles(select_id=p.id)
        self.win._target_edited()                              # what Enter, or leaving the field, does
        self.assertEqual(self.win.profile.target.values, ["/^Halo: Reach, Remastered$/"])

    def test_several_classes_are_still_split_on_commas(self):
        self.win.add_profile("Two windows")
        self.win.match.setCurrentIndex(0)
        self.win.target.setText("game.exe, game-launcher.exe")
        self.win._target_edited()
        self.assertEqual(self.win.profile.target.values, ["game.exe", "game-launcher.exe"])

    def test_browse_names_the_game_by_its_exe(self):
        self.win.add_profile("Deus Ex")
        self.patch(MW.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("/g/DXHR/DXHR.exe", "")))
        self.win.browse_exe()
        self.assertEqual(self.win.profile.target.values, ["dxhr.exe"])
        self.assertEqual(self.win.profile.target.match, "class")

    def test_choose_a_key_from_the_list(self):
        self.win.select_control("f15")
        self.patch(MW.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("KEY_PLAYPAUSE", True)))
        self.win.choose_key()
        self.assertEqual(self.s.project.desktop.assignments["KEY_F15"].keys, "KEY_PLAYPAUSE")
        self.patch(MW.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("C-KEY_S", True)))
        self.win.choose_key()
        self.assertEqual(self.s.project.desktop.assignments["KEY_F15"].keys, "C-KEY_S")
        self.patch(MW.QMessageBox, "warning", staticmethod(lambda *a, **k: None))
        self.patch(MW.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("KEY_NOSUCH", True)))
        self.win.choose_key()
        self.assertEqual(self.s.project.desktop.assignments["KEY_F15"].keys, "C-KEY_S", "a wrong name changes nothing")

    def test_bring_an_app_forward_assigns_the_script(self):
        class Fake:
            def __init__(self, *a, **k):
                self.result_path = "/home/x/.local/bin/kate-toggle.sh"

            def exec(self):
                return QDialog.Accepted
        self.patch(MW, "ToggleDialog", Fake)
        self.win.select_control("thumb_front_bottom")
        self.win.make_toggle()
        act = self.s.project.desktop.assignments["BTN_EXTRA"]
        self.assertEqual((act.type, act.argv), ("launch", ["/home/x/.local/bin/kate-toggle.sh"]))

    def test_save_is_only_offered_when_something_would_change(self):
        self.assertTrue(self.win.btn_save.isEnabled(), "nothing saved by UXremap yet")
        self.assertEqual(self.win.save().status, A.SAVED)
        self.assertFalse(self.win.btn_save.isEnabled())
        self.win.chk_pass.setChecked(True)
        self.assertTrue(self.win.btn_save.isEnabled())
        self.assertEqual(self.win.btn_save.text(), "Save *")
        self.win.chk_pass.setChecked(False)                   # changed back by hand: nothing to save
        self.assertFalse(self.win.btn_save.isEnabled())
        self.assertFalse(self.win.dirty)

    def test_picking_a_gamescope_window_matches_its_exact_title_and_switches_the_profile_on(self):
        from uxremap.gui import windows as W
        p = self.win.add_profile("Halo Campaign Evolved")
        self.assertFalse(p.enabled, "a new profile starts off")
        self.win.windows = W.parse_journal(
            "xremap[1]: active window: caption: 'Halo: Campaign Evolved controls — Mozilla Firefox', class: 'firefox'\n"
            "xremap[1]: active window: caption: 'Halo: Campaign Evolved', class: 'gamescope'\n")
        class Menu:                                            # stands in for the pop-up: choose the gamescope window
            def __init__(self, *a): self.acts = []
            def addAction(self, label):
                from PySide6.QtGui import QAction
                act = QAction(label); self.acts.append(act); return act
            def exec(self, *a): return next(x for x in self.acts if "gamescope" in x.text())
        self.patch(MW, "QMenu", Menu)
        self.win.pick_window()
        self.assertEqual((p.target.match, p.target.values), ("title", ["/^Halo: Campaign Evolved$/"]))
        self.assertTrue(p.enabled, "a profile that has a window to match is switched on")
        self.assertIn("switched on", self.win.status.text())
        self.assertFalse(W.value_matches(p.target.values[0], "Halo: Campaign Evolved controls"),
                         "a browser tab about the game is not the game")

    def test_picking_a_proton_window_without_a_steam_id_matches_its_title(self):
        from uxremap.gui import windows as W
        p = self.win.add_profile("SC Blacklist")
        self.win.windows = W.parse_journal(
            "xremap[1]: active window: caption: 'Shadows of Doubt', class: 'steam_app_default'\n"
            "xremap[1]: active window: caption: 'Blacklist', class: 'steam_app_default'\n")
        class Menu:                                            # stands in for the pop-up: choose the Blacklist window
            def __init__(self, *a): self.acts = []
            def addAction(self, label):
                from PySide6.QtGui import QAction
                act = QAction(label); self.acts.append(act); return act
            def exec(self, *a): return next(x for x in self.acts if x.text().endswith("Blacklist"))
        self.patch(MW, "QMenu", Menu)
        self.win.pick_window()
        self.assertEqual((p.target.match, p.target.values), ("title", ["/^Blacklist$/"]))
        self.assertFalse(W.value_matches(p.target.values[0], "Shadows of Doubt"),
                         "another Proton game with the same class is not this game")

    def test_save_says_which_profiles_are_off(self):
        self.s.project.games[0].enabled = False                # Crysis: has buttons, switched off
        self.win._changed()
        self.win.save()
        self.assertIn("Crysis Remastered is off: tick it to use it.", self.win.status.text())

    def test_the_defaults_never_reach_xremap_and_nothing_becomes_an_empty_list(self):
        g = self.win.add_profile("Halo")
        g.target, g.enabled = Target("title", ["/^Halo$/"]), True
        text = generate(self.s.project, DEV)
        self.assertNotIn("Defaults for new games", text)
        block = next(e for e in yaml.safe_load(text)["keymap"] if e["name"] == "Halo")
        self.assertEqual(block["remap"]["KEY_F17"], [], "nothing = an empty list, which xremap accepts")
        back, _ = import_config(text, DEV)
        self.assertEqual(next(p for p in back.games if p.name == "Halo").assignments["KEY_F17"].type, "none")
        self.assertEqual(self.s.project.problems(DEV), [])

    def test_the_defaults_can_be_edited_but_not_their_clicks(self):
        d = self.s.project.defaults
        self.win._fill_profiles(select_id="defaults")
        self.assertEqual(self.win.profile.kind, "defaults")
        self.assertFalse(self.win.target_box.isVisible())
        self.assertFalse(self.win.btn_delete.isEnabled())
        self.win.select_control("left")
        self.assertFalse(self.win.btn_assign.isEnabled(), "clicks stay as they are in a new game")
        self.win.select_control("f17")
        self.patch(MW.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("KEY_G", True)))
        self.win.choose_key()
        self.assertEqual(d.assignments["KEY_F17"].keys, "KEY_G")
        self.assertEqual(self.win.add_profile("New game").assignments["KEY_F17"].keys, "KEY_G")

    def test_choose_nothing(self):
        self.win.add_profile("G")
        self.win.select_control("f16")
        self.patch(MW.QInputDialog, "getItem", staticmethod(lambda *a, **k: ("(nothing: the button does nothing)", True)))
        self.win.choose_key()
        self.assertEqual(self.win.profile.assignments["KEY_F16"].type, "none")
        self.assertEqual(self.win.mouse.label_for(self.win.control("f16")), ("nothing", False))

    def test_a_pressed_button_lights_up_but_not_clicks_or_the_wheel(self):
        self.win._heard("KEY_F13")
        self.assertEqual(self.win.control_id, "f13")
        self.assertEqual(self.win.mouse.glow, "f13")
        self.assertIn("konsole", self.win.status.text())
        for used_on_the_window in ("BTN_LEFT", "XUPSCROLL", "XDOWNSCROLL"):
            self.win._heard(used_on_the_window)
            self.assertEqual(self.win.control_id, "f13", used_on_the_window)
        self.win._heard("BTN_FORWARD")                       # a wheel tilt is shown
        self.assertEqual(self.win.mouse.glow, "tilt_left")


if __name__ == "__main__":
    unittest.main()
