import os
import unittest

import yaml

from uxremap.generator import (UnsupportedConfig, effective_rules, generate, import_config, same_meaning,
                               touches_core)
from uxremap.model import Action, Device, Profile, Project, Target, load_project, save_project

HERE = os.path.dirname(os.path.abspath(__file__))
DEV = Device.load(os.path.join(HERE, "..", "uxremap", "devices", "g604", "device.json"))
with open(os.path.join(HERE, "fixtures", "example-config.yml"), encoding="utf-8") as _f:
    EXAMPLE = _f.read()


def project(**game_kw):
    desk = Profile("desktop", "Desktop", "desktop", assignments={
        "KEY_F13": Action("launch", argv=["/bin/a script.sh", "x"]), "KEY_F18": Action("key", keys="Super-d")})
    game = Profile("g", 'My "Game": 2', "game", target=Target("class", ["steam_app_1"]),
                   assignments={"KEY_F13": Action("key", keys="KEY_M"), "BTN_MIDDLE": Action("sequence", sequence=["KEY_G", "KEY_G"])},
                   **game_kw)
    return Project("g604", [game, desk])


class Generate(unittest.TestCase):
    def test_games_come_before_desktop_and_text_is_yaml(self):
        d = yaml.safe_load(generate(project(), DEV))
        self.assertEqual([k["name"] for k in d["keymap"]], ['My "Game": 2', "Desktop"])
        self.assertEqual(d["keymap"][0]["application"], {"only": ["steam_app_1"]})
        self.assertEqual(d["keymap"][0]["remap"]["BTN_MIDDLE"], ["KEY_G", "KEY_G"])
        self.assertEqual(d["keymap"][1]["remap"]["KEY_F13"], {"launch": ["/bin/a script.sh", "x"]})
        self.assertNotIn("application", d["keymap"][1])

    def test_disabled_profile_is_not_written(self):
        d = yaml.safe_load(generate(project(enabled=False), DEV))
        self.assertEqual([k["name"] for k in d["keymap"]], ["Desktop"])

    def test_title_match_uses_window_gate(self):
        p = project()
        p.games[0].target = Target("title", ["/Deus Ex/"])
        d = yaml.safe_load(generate(p, DEV))
        self.assertEqual(d["keymap"][0]["window"], {"only": ["/Deus Ex/"]})

    def test_passthrough_block_is_first_and_maps_each_signal_to_itself(self):
        d = yaml.safe_load(generate(project(), DEV, include_passthrough=True))
        first = d["keymap"][0]
        self.assertEqual(first["application"], {"only": ["uxremap"]})
        self.assertEqual(first["remap"]["KEY_F13"], "KEY_F13")
        self.assertEqual(set(first["remap"]), set(DEV.signals()) - DEV.core_signals())
        self.assertNotIn("BTN_LEFT", first["remap"], "clicks and the wheel are left alone")

    def test_switching_the_passthrough_on_does_not_touch_clicks_or_the_wheel(self):
        p = project()
        self.assertFalse(touches_core(generate(p, DEV), generate(p, DEV, include_passthrough=True), DEV))

    def test_single_game_keys_are_held_combinations_and_scripts_are_tapped(self):
        p = project()
        g = p.games[0]
        g.enabled, g.target = True, Target("title", ["/^Halo: Campaign Evolved$/"])
        g.assignments = {"KEY_F16": Action("key", keys="KEY_4"),            # flashlight: held
                         "KEY_F17": Action("key", keys="KEY_LEFTSHIFT"),    # sprint: held
                         "KEY_F18": Action("key", keys="Super-d"),          # a combination: tapped
                         "KEY_F15": Action("none"),                         # nothing: keymap []
                         "BTN_EXTRA": Action("key", keys="BTN_EXTRA"),      # itself, desktop leaves it alone: not written
                         "KEY_F13": Action("key", keys="KEY_F13")}          # itself, desktop launches Konsole: blocked
        d = yaml.safe_load(generate(p, DEV))
        hold = d["modmap"][0]
        self.assertEqual(hold["window"], {"only": ["/^Halo: Campaign Evolved$/"]})
        self.assertEqual(hold["remap"], {"KEY_F16": "KEY_4", "KEY_F17": "KEY_LEFTSHIFT"})
        tap = next(b for b in d["keymap"] if b["name"] == g.name)
        self.assertEqual(tap["remap"], {"KEY_F18": "Super-d", "KEY_F15": [], "KEY_F13": "KEY_F13"})
        back, _ = import_config(generate(p, DEV), DEV)
        got = next(x for x in back.games if x.name == g.name)
        self.assertEqual(got.assignments["KEY_F16"].keys, "KEY_4", "held keys come back into the same profile")
        self.assertEqual(len(back.games), len(p.games), "one profile, not one per section")

    def test_a_held_key_is_the_same_meaning_but_not_the_same_timing(self):
        tapped = 'keymap:\n  - name: g\n    window:\n      only: ["/^G$/"]\n    remap:\n      KEY_F16: KEY_4\n  - name: d\n    remap:\n      KEY_F13: KEY_A\n'
        held = 'modmap:\n  - name: g\n    window:\n      only: ["/^G$/"]\n    remap:\n      KEY_F16: KEY_4\nkeymap:\n  - name: d\n    remap:\n      KEY_F13: KEY_A\n'
        self.assertTrue(same_meaning(tapped, held)[0])
        self.assertFalse(same_meaning(tapped, held, strict_hold=True)[0])

    def test_core_control_on_the_desktop_is_refused(self):
        p = project()
        p.desktop.assignments["BTN_LEFT"] = Action("key", keys="KEY_A")
        with self.assertRaises(ValueError) as e:
            generate(p, DEV)
        self.assertIn("core control", str(e.exception))

    def test_enabled_game_without_a_window_is_refused(self):
        p = project()
        p.games[0].target = None
        with self.assertRaises(ValueError):
            generate(p, DEV)

    def test_unknown_control_is_refused(self):
        p = project()
        p.games[0].assignments["KEY_CAPSLOCK"] = Action("key", keys="KEY_A")
        with self.assertRaises(ValueError):
            generate(p, DEV)

    def test_project_file_round_trip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "sub", "profiles.json")
            save_project(path, project())
            again = load_project(path)
        self.assertEqual(again.to_dict(), project().to_dict())


class Import(unittest.TestCase):
    def test_his_real_config(self):
        proj, notes = import_config(EXAMPLE, DEV)
        self.assertEqual(len(proj.desktop.assignments), 6)
        self.assertEqual(proj.desktop.assignments["KEY_F13"].argv, ["/home/user/.local/bin/konsole-toggle.sh"])
        self.assertEqual(proj.desktop.assignments["KEY_F18"].keys, "Super-d")
        crysis = proj.games[0]
        self.assertFalse(crysis.enabled, "it sat below the desktop block, so it never fired")
        self.assertEqual(len(crysis.assignments), 6)
        self.assertTrue(any("could never fire" in n for n in notes))

    def test_his_button_notes_survive(self):
        proj, _ = import_config(EXAMPLE, DEV)
        self.assertIn("Kate", proj.desktop.assignments["KEY_F14"].note)
        self.assertIn("Show Desktop", proj.desktop.assignments["KEY_F18"].note)
        self.assertIn("Map", proj.games[0].assignments["KEY_F13"].note)

    def test_round_trip_of_his_config_means_the_same(self):
        proj, _ = import_config(EXAMPLE, DEV)
        same, why = same_meaning(EXAMPLE, generate(proj, DEV))
        self.assertTrue(same, why)

    def test_game_above_desktop_stays_live(self):
        text = ("keymap:\n  - name: G\n    application:\n      only: [ 'x' ]\n    remap:\n      f13: KEY_M\n"
                "  - name: D\n    remap:\n      KEY_F13: KEY_A\n")
        proj, notes = import_config(text, DEV)
        self.assertTrue(proj.games[0].enabled)
        self.assertEqual(notes, [])
        self.assertTrue(same_meaning(text, generate(proj, DEV))[0])

    def test_partly_dead_block_keeps_only_its_live_buttons(self):
        text = ("keymap:\n  - name: D\n    remap:\n      KEY_F13: KEY_A\n"
                "  - name: G\n    application:\n      only: x\n    remap:\n      KEY_F13: KEY_M\n      KEY_F14: KEY_N\n")
        proj, notes = import_config(text, DEV)
        self.assertEqual(list(proj.games[0].assignments), ["KEY_F14"])
        self.assertTrue(proj.games[0].enabled)
        self.assertTrue(same_meaning(text, generate(proj, DEV))[0])

    def test_things_version_1_cannot_hold_are_refused_with_reasons(self):
        for text, word in (
            ("modmap:\n  - remap:\n      CapsLock: Esc\nkeymap: []\n", "modmap"),
            ("keymap:\n  - name: D\n    remap:\n      KEY_F13: { set_mode: x }\n", "does not handle"),
            ("keymap:\n  - name: G\n    application:\n      not: [ 'x' ]\n    remap:\n      KEY_F13: KEY_A\n", "only"),
            ("keymap:\n  - name: D\n    remap:\n      CapsLock: Esc\n", "mouse only"),
            ("keymap:\n  - name: D\n    mode: m\n    remap:\n      KEY_F13: KEY_A\n", "mode"),
        ):
            with self.assertRaises(UnsupportedConfig, msg=text) as e:
                import_config(text, DEV)
            self.assertIn(word, str(e.exception))


class Meaning(unittest.TestCase):
    def test_names_comments_and_spelling_do_not_count(self):
        a = "keymap:\n  - name: one\n    remap:\n      f13: key_m   # note\n"
        b = "keymap:\n  - name: two\n    remap:\n      KEY_F13: \"M\"\n"
        self.assertTrue(same_meaning(a, b)[0])

    def test_blocks_on_different_buttons_may_swap_places(self):
        game = "  - name: G\n    application:\n      only: [x]\n    remap:\n      KEY_F14: KEY_M\n"
        desk = "  - name: D\n    remap:\n      KEY_F13: KEY_A\n"
        self.assertTrue(same_meaning("keymap:\n" + game + desk, "keymap:\n" + desk + game)[0])

    def test_order_counts_when_it_changes_the_result(self):
        game = "  - name: G\n    application:\n      only: [x]\n    remap:\n      KEY_F13: KEY_M\n"
        desk = "  - name: D\n    remap:\n      KEY_F13: KEY_A\n"
        self.assertFalse(same_meaning("keymap:\n" + game + desk, "keymap:\n" + desk + game)[0])
        self.assertEqual(len(effective_rules("keymap:\n" + desk + game)["KEY_F13"]), 1, "the game block is dead there")
        self.assertEqual(len(effective_rules("keymap:\n" + game + desk)["KEY_F13"]), 2)

    def test_touches_core_only_for_core_controls(self):
        base = generate(project(), DEV)
        self.assertTrue(touches_core("keymap:\n  - name: D\n    remap:\n      KEY_F13: KEY_A\n", base, DEV), "BTN_MIDDLE appeared")
        p2 = project()
        p2.games[0].assignments["KEY_F14"] = Action("key", keys="KEY_3")
        self.assertFalse(touches_core(base, generate(p2, DEV), DEV), "only a side button changed")
        p3 = project()
        p3.games[0].assignments["BTN_MIDDLE"] = Action("key", keys="KEY_9")
        self.assertTrue(touches_core(base, generate(p3, DEV), DEV))


if __name__ == "__main__":
    unittest.main()
