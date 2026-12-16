"""Step 1: turning sharing on and off. A stand-in systemd works on a scratch folder; after every
operation the person's own config and unit file must be byte for byte what they were."""
import os
import shutil
import stat
import tempfile
import unittest

from uxremap import applier as A
from uxremap import dropin as D
from uxremap import setup_state as S
from uxremap import sharing as SH


class FakeSystemd:
    """Runs 'xremap' from the unit file and its drop-ins in the scratch folder, as systemd would order them.
    It fails to stay up if any config on the line is missing or contains BROKEN."""

    def __init__(self, unit_dir, unit="xremap.service"):
        self.unit_dir, self.unit, self.args, self.n_restarts, self.reloads = unit_dir, unit, [], 0, 0
        self.refuse = set()            # arguments this stand-in xremap will not start with

    def _texts(self):
        paths = [os.path.join(self.unit_dir, self.unit)]
        d = os.path.join(self.unit_dir, self.unit + ".d")
        if os.path.isdir(d):
            paths += [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith(".conf")]
        out = []
        for p in paths:
            with open(p) as f:
                out.append(f.read())
        return out

    def daemon_reload(self):
        self.reloads += 1

    def restart(self):
        lines = D.exec_starts(self._texts())
        self.args = D.args_of(lines[0]) if len(lines) == 1 else []

    def _healthy(self):
        if self.refuse & set(self.args):
            return False
        configs = D.configs_of(" ".join(D.quote(a) for a in self.args)) if self.args else []
        for c in configs:
            if not os.path.exists(c):
                return False
            with open(c) as f:
                if "BROKEN" in f.read():
                    return False
        return bool(configs)

    def is_active(self):
        return self._healthy()

    def restarts(self):
        return self.n_restarts

    def main_pid(self):
        return 4242 if self._healthy() else 0


def read(path):
    with open(path) as f:
        return f.read()


def valid(path):
    with open(path) as f:
        return "INVALID" not in f.read(), "Config is valid"


class Sharing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.unit_dir = os.path.join(t, "systemd/user")
        os.makedirs(self.unit_dir)
        self.theirs = os.path.join(t, "xremap/config.yml")
        os.makedirs(os.path.dirname(self.theirs))
        with open(self.theirs, "w") as f:
            f.write("# my own config, with my comments\nmodmap:\n  - remap: {CapsLock: Esc}\n")
        self.unit_file = os.path.join(self.unit_dir, "xremap.service")
        self.base = f"/usr/bin/xremap --watch=device {self.theirs}"
        with open(self.unit_file, "w") as f:
            f.write(f"[Unit]\nDescription=xremap\n[Service]\nExecStart={self.base}\nRestart=on-failure\n")
        self.ours = os.path.join(t, "uxremap/xremap.yml")
        self.systemd = FakeSystemd(self.unit_dir)
        self.systemd.restart()
        self.before = self.snapshot()

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self):
        """Everything of theirs: their config folder and their unit file, as bytes."""
        snap = {}
        for p in [self.unit_file] + [os.path.join(os.path.dirname(self.theirs), n)
                                     for n in sorted(os.listdir(os.path.dirname(self.theirs)))]:
            with open(p, "rb") as f:
                snap[p] = f.read()
        return snap

    def assertTheirsUntouched(self):
        self.assertEqual(self.snapshot(), self.before)

    def state(self):
        files = [(self.unit_file, read(self.unit_file))]
        d = os.path.join(self.unit_dir, "xremap.service.d")
        if os.path.isdir(d):
            files += [(os.path.join(d, n), read(os.path.join(d, n))) for n in sorted(os.listdir(d))]
        f = S.Facts(program="/usr/bin/xremap", unit="xremap.service", unit_files=files,
                    running=[S.Running(1, self.systemd.args, "xremap.service", True)],
                    first_lines={self.theirs: "# my own config\n"})
        return S.classify(f, self.ours)

    def sharing(self, validate=valid, **kw):
        return SH.Sharing(self.state(), self.ours, self.systemd, validate,
                          args_of_pid=lambda pid: self.systemd.args if pid else [], settle=0.0,
                          unit_dir=self.unit_dir, **kw)

    @property
    def dropin_dir(self):
        return os.path.join(self.unit_dir, "xremap.service.d")

    def test_turn_on_then_off_leaves_their_setup_exactly_as_it_was(self):
        self.assertEqual(self.state().case, S.THEIRS)
        r = self.sharing().turn_on()
        self.assertEqual(r.status, SH.ON, r.detail)
        self.assertEqual(self.systemd.args, ["/usr/bin/xremap", "--watch=device", self.theirs, self.ours])
        self.assertEqual(self.state().case, S.SHARED)
        with open(self.ours) as f:
            self.assertEqual(f.read(), SH.STARTER)                 # UXremap's own starter file
        self.assertTheirsUntouched()
        r = self.sharing().turn_off()
        self.assertEqual(r.status, SH.OFF, r.detail)
        self.assertFalse(os.path.exists(self.dropin_dir))           # the folder UXremap made is gone too
        self.assertEqual(self.systemd.args, D.args_of(self.base))
        self.assertTrue(os.path.exists(self.ours))                  # UXremap's files and profiles stay
        self.assertTheirsUntouched()
        self.assertEqual(self.state().case, S.THEIRS)

    def test_mouse_is_added_only_when_asked(self):
        self.assertEqual(self.sharing(add_mouse=True).turn_on().status, SH.ON)
        self.assertIn("--mouse", self.systemd.args)
        self.assertTheirsUntouched()

    def test_when_xremap_will_not_stay_up_the_message_says_where_its_log_is(self):
        self.assertEqual(self.sharing().turn_on().status, SH.ON)
        self.systemd.refuse.add(self.theirs)                       # from now on it will not start at all
        r = self.sharing().turn_off()
        self.assertEqual(r.status, SH.STUCK, r.detail)
        self.assertIn("Its log: journalctl --user -u xremap.service", r.detail)
        self.assertNotIn("drop-in", r.detail)                       # plain words, not systemd's

    def test_a_failed_start_puts_everything_back(self):
        os.makedirs(os.path.dirname(self.ours))
        with open(self.ours, "w") as f:
            f.write("BROKEN\n")
        r = self.sharing().turn_on()
        self.assertEqual(r.status, SH.REVERTED, r.detail)
        self.assertFalse(os.path.exists(self.dropin_dir))
        self.assertEqual(self.systemd.args, D.args_of(self.base))
        self.assertTheirsUntouched()

    def test_an_invalid_pair_writes_no_dropin(self):
        os.makedirs(os.path.dirname(self.ours))
        with open(self.ours, "w") as f:
            f.write("INVALID\n")
        r = self.sharing().turn_on()
        self.assertEqual(r.status, SH.REFUSED)
        self.assertFalse(os.path.exists(self.dropin_dir))
        self.assertEqual(self.systemd.reloads, 0)
        self.assertTheirsUntouched()

    def test_an_existing_uxremap_file_is_never_overwritten(self):
        os.makedirs(os.path.dirname(self.ours))
        with open(self.ours, "w") as f:
            f.write("keymap: []  # profiles made earlier\n")
        self.assertEqual(self.sharing().turn_on().status, SH.ON)
        with open(self.ours) as f:
            self.assertEqual(f.read(), "keymap: []  # profiles made earlier\n")

    def test_their_own_dropins_are_left_alone(self):
        os.makedirs(self.dropin_dir)
        mine = os.path.join(self.dropin_dir, "my-env.conf")
        with open(mine, "w") as f:
            f.write("[Service]\nEnvironment=RUST_LOG=info\n")
        foreign = os.path.join(self.dropin_dir, D.DROPIN_NAME)
        with open(foreign, "w") as f:
            f.write("[Service]\nNice=5\n")                          # someone else's file with our name
        self.assertEqual(self.sharing().turn_on().status, SH.REFUSED)
        self.assertEqual(self.sharing().turn_off().status, SH.REFUSED)
        with open(foreign) as f:
            self.assertEqual(f.read(), "[Service]\nNice=5\n")
        os.remove(foreign)
        self.assertEqual(self.sharing().turn_on().status, SH.ON)
        self.assertEqual(self.sharing().turn_off().status, SH.OFF)
        self.assertTrue(os.path.exists(mine))                       # their folder and file stay
        self.assertTheirsUntouched()

    def test_a_later_override_of_theirs_is_noticed_and_undone(self):
        os.makedirs(self.dropin_dir)
        with open(os.path.join(self.dropin_dir, "zz-mine.conf"), "w") as f:
            f.write(f"[Service]\nExecStart=\nExecStart={self.base}\n")  # sorts after ours: wins
        r = self.sharing().turn_on()
        self.assertEqual(r.status, SH.REVERTED, r.detail)
        self.assertFalse(os.path.exists(os.path.join(self.dropin_dir, D.DROPIN_NAME)))
        self.assertTrue(os.path.isdir(self.dropin_dir))
        self.assertTheirsUntouched()

    def test_a_stale_dropin_is_rebuilt_and_restored_on_failure(self):
        self.assertEqual(self.sharing().turn_on().status, SH.ON)
        old_path = os.path.join(self.dropin_dir, D.DROPIN_NAME)
        with open(old_path) as f:
            old = f.read()
        changed = f"/usr/bin/xremap --watch=device,config {self.theirs}"
        with open(self.unit_file, "w") as f:                        # the person edits their service
            f.write(f"[Service]\nExecStart={changed}\n")
        self.before = self.snapshot()
        self.assertEqual(self.state().case, S.SHARED_STALE)
        self.systemd.refuse = {"--mouse"}                           # the rebuilt line will not start
        self.assertEqual(self.sharing(add_mouse=True).turn_on().status, SH.REVERTED)
        self.assertEqual(read(old_path), old)                       # the old drop-in is back
        self.assertEqual(self.systemd.args, D.args_of(self.base) + [self.ours])
        self.assertEqual(self.sharing().turn_on().status, SH.ON)
        self.assertEqual(self.state().case, S.SHARED)
        self.assertEqual(self.sharing().turn_off().status, SH.OFF)
        self.assertFalse(os.path.exists(self.dropin_dir))           # still known as UXremap's folder
        self.assertTheirsUntouched()

    def test_nothing_to_undo(self):
        self.assertEqual(self.sharing().turn_off().status, SH.NOTHING)
        self.assertTheirsUntouched()

    def test_owned_setups_are_not_shared(self):
        st = self.state()
        st.case = S.OWNED
        r = SH.Sharing(st, self.ours, self.systemd, valid, settle=0.0, unit_dir=self.unit_dir).turn_on()
        self.assertEqual(r.status, SH.REFUSED)


class Validators(unittest.TestCase):
    def test_their_files_are_checked_first_and_together(self):
        with tempfile.TemporaryDirectory() as t:
            fake = os.path.join(t, "xremap")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "$@"\n')
            os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
            ok, said = A.xremap_validator(fake, before=["/a.yml", "/b.yml"])("/ours.yml")
            self.assertTrue(ok)
            self.assertEqual(said, "--validate-config /a.yml /b.yml /ours.yml")

    @unittest.skipUnless(shutil.which("xremap"), "xremap is not installed")
    def test_real_xremap_accepts_a_typical_config_with_the_starter(self):
        with tempfile.TemporaryDirectory() as t:
            theirs, ours = os.path.join(t, "theirs.yml"), os.path.join(t, "ours.yml")
            with open(theirs, "w") as f:
                f.write("modmap:\n  - remap: {CapsLock: Esc}\nkeymap:\n  - remap: {BTN_SIDE: C-w}\n")
            with open(ours, "w") as f:
                f.write(SH.STARTER)
            ok, said = A.xremap_validator(shutil.which("xremap"), before=[theirs])(ours)
            self.assertTrue(ok, said)


if __name__ == "__main__":
    unittest.main()
