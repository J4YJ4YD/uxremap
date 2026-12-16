import os
import tempfile
import unittest

from uxremap import applier as A


class FakeService:
    """Stands in for xremap: it 'fails to start' on any config containing BROKEN, and can die outright."""

    def __init__(self, config_path):
        self.config_path, self.n_restarts, self.dead, self.calls = config_path, 0, False, 0

    def _text(self):
        if not os.path.exists(self.config_path):
            return ""
        with open(self.config_path) as f:
            return f.read()

    def restart(self):
        self.calls += 1
        if "BROKEN" in self._text():
            self.n_restarts += 1          # systemd restarting it in a loop

    def is_active(self):
        return not self.dead and "BROKEN" not in self._text()

    def restarts(self):
        return self.n_restarts


def validate(path):
    with open(path) as f:
        text = f.read()
    return ("INVALID" not in text), ("Config is valid" if "INVALID" not in text else "Unknown key")


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, "config.yml")
        with open(self.cfg, "w") as f:
            f.write("v0\n")
        self.svc = FakeService(self.cfg)
        self.ap = A.Applier(self.cfg, self.svc, validate, settle_seconds=0)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, path=None):
        with open(path or self.cfg) as f:
            return f.read()

    def backups(self):
        return {n: self.read(p) for n, p in self.ap.backups()}

    def leftovers(self):
        return sorted(f for f in os.listdir(self.tmp.name) if f.startswith("."))

    def test_a_config_kept_as_a_symlink_stays_a_symlink(self):
        real_dir = os.path.join(self.tmp.name, "dotfiles")
        os.mkdir(real_dir)
        real = os.path.join(real_dir, "config.yml")
        os.replace(self.cfg, real)
        os.symlink(real, self.cfg)                       # a dotfile manager's link
        self.assertEqual(self.ap.save("v1\n").status, A.SAVED)
        self.assertTrue(os.path.islink(self.cfg), "the link is kept")
        self.assertEqual(self.read(real), "v1\n", "the file it points to holds the new config")

    def test_a_good_save_makes_the_old_config_backup_1(self):
        r = self.ap.save("v1\n")
        self.assertEqual(r.status, A.SAVED)
        self.assertEqual(self.read(), "v1\n")
        self.assertEqual(self.backups(), {1: "v0\n"})
        self.assertEqual(self.leftovers(), [])

    def test_three_backups_rotate_and_the_oldest_goes(self):
        for i in range(1, 6):
            self.assertTrue(self.ap.save(f"v{i}\n").ok)
        self.assertEqual(self.read(), "v5\n")
        self.assertEqual(self.backups(), {1: "v4\n", 2: "v3\n", 3: "v2\n"})

    def test_undoing_a_change_never_keeps_a_copy_of_what_is_in_use(self):
        for t in ("v1\n", "v2\n", "v3\n", "v2\n"):      # change, change, change, change back
            self.assertEqual(self.ap.save(t).status, A.SAVED)
        self.assertEqual(self.read(), "v2\n")
        self.assertEqual(self.backups(), {1: "v3\n", 2: "v1\n", 3: "v0\n"},
                         "no backup equals the live config, and v0 is not pushed out by a duplicate")

    def test_a_backup_never_appears_twice(self):
        for t in ("v1\n", "v2\n", "v1\n", "v2\n"):
            self.ap.save(t)
        self.assertEqual(self.backups(), {1: "v1\n", 2: "v0\n"})
        self.assertEqual(self.leftovers(), [])

    def test_profiles_stay_beside_their_config_when_backups_shift(self):
        self.ap.save("v1\n", companion="P0")
        self.ap.save("v2\n", companion="P1")
        self.ap.save("v1\n", companion="P2")                # v1 is live again: its old backup goes, P2 rides with v2
        self.assertEqual(self.backups(), {1: "v2\n", 2: "v0\n"})
        self.assertEqual((self.ap.companion_text(1), self.ap.companion_text(2), self.ap.companion_text(3)),
                         ("P2", "P0", None))

    def test_saving_the_same_text_changes_nothing(self):
        self.ap.save("v1\n")
        before, calls = self.backups(), self.svc.calls
        self.assertEqual(self.ap.save("v1\n").status, A.UNCHANGED)
        self.assertEqual((self.backups(), self.svc.calls), (before, calls))

    def test_an_invalid_config_never_reaches_the_live_file(self):
        r = self.ap.save("INVALID\n")
        self.assertEqual(r.status, A.REJECTED)
        self.assertEqual(self.read(), "v0\n")
        self.assertEqual((self.backups(), self.svc.calls, self.leftovers()), ({}, 0, []))

    def test_a_config_that_will_not_start_is_reverted(self):
        self.ap.save("v1\n")
        r = self.ap.save("v2 BROKEN\n")
        self.assertEqual(r.status, A.REVERTED_START)
        self.assertEqual(self.read(), "v1\n")
        self.assertTrue(self.svc.is_active())
        self.assertEqual(self.backups(), {1: "v0\n"}, "the failed save must not use up a backup")
        self.assertEqual(self.leftovers(), [])

    def test_two_failed_saves_in_a_row_leave_all_three_backups_alone(self):
        for i in range(1, 4):
            self.ap.save(f"v{i}\n")
        good = self.backups()
        self.assertEqual(good, {1: "v2\n", 2: "v1\n", 3: "v0\n"})
        self.assertEqual(self.ap.save("a BROKEN\n").status, A.REVERTED_START)
        self.assertEqual(self.ap.save("b BROKEN\n").status, A.REVERTED_START)
        self.assertEqual(self.read(), "v3\n")
        self.assertEqual(self.backups(), good, "failed saves never replace a backup")

    def test_a_click_change_that_is_not_kept_is_reverted(self):
        self.ap.save("v1\n")
        r = self.ap.save("v2 click\n", core_changed=True, confirm=lambda: False)
        self.assertEqual(r.status, A.REVERTED_NOT_KEPT)
        self.assertEqual(self.read(), "v1\n")
        self.assertEqual(self.backups(), {1: "v0\n"})

    def test_a_click_change_with_nobody_to_ask_is_reverted(self):
        self.assertEqual(self.ap.save("v1 click\n", core_changed=True).status, A.REVERTED_NOT_KEPT)
        self.assertEqual(self.read(), "v0\n")

    def test_a_click_change_that_is_kept_is_saved(self):
        r = self.ap.save("v1 click\n", core_changed=True, confirm=lambda: True)
        self.assertEqual(r.status, A.SAVED)
        self.assertEqual(self.backups(), {1: "v0\n"})

    def test_the_keep_question_is_only_asked_after_xremap_is_up(self):
        asked = []
        self.ap.save("v1 BROKEN\n", core_changed=True, confirm=lambda: asked.append(1) or True)
        self.assertEqual(asked, [], "a config that will not start is reverted before anyone is asked")

    def test_restoring_a_backup_goes_through_the_same_pipeline(self):
        self.ap.save("v1\n")
        self.ap.save("v2\n")
        r = self.ap.restore_backup(2)
        self.assertEqual(r.status, A.SAVED)
        self.assertEqual(self.read(), "v0\n")
        self.assertEqual(self.backups(), {1: "v2\n", 2: "v1\n"}, "v0 is live again, so it is not kept as a backup too")
        self.assertEqual(self.ap.restore_backup(9).status, A.REJECTED)

    def test_if_even_the_old_config_will_not_start_the_old_config_is_kept_for_him(self):
        self.ap.save("v1\n")
        self.svc.dead = True
        r = self.ap.save("v2\n")
        self.assertEqual(r.status, A.RESTORE_FAILED)
        self.assertEqual(self.read(), "v1\n", "the previous config is back on disk")
        self.assertTrue(self.ap.interrupted(), "and a copy is kept so the window can offer it")
        self.assertEqual(self.backups(), {1: "v0\n"})

    def test_first_ever_save_with_no_config_yet(self):
        os.remove(self.cfg)
        self.assertEqual(self.ap.save("v1\n").status, A.SAVED)
        self.assertEqual(self.backups(), {})
        os.remove(self.cfg)
        self.assertEqual(self.ap.save("x BROKEN\n").status, A.REVERTED_START)
        self.assertFalse(os.path.exists(self.cfg))


if __name__ == "__main__":
    unittest.main()
