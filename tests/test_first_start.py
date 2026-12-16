"""Step 2: the first start. Install help, the newcomer service, the sandbox, and the screens, clicked through."""
import os
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from uxremap import install_help as IH  # noqa: E402
from uxremap import service_setup as SV  # noqa: E402
from uxremap import setup_state as S  # noqa: E402
from uxremap import sharing as SH  # noqa: E402
from uxremap.gui.first_start import FirstStart  # noqa: E402
from uxremap.gui.session import open_session  # noqa: E402
from uxremap.gui.start_context import SandboxMachine  # noqa: E402
from uxremap.input_devices import parse_devices  # noqa: E402
from uxremap.model import load_device  # noqa: E402
from uxremap.sandbox import TYPICAL, SandboxWorld  # noqa: E402

APP = QApplication.instance() or QApplication([])


def raw(path):
    with open(path, "rb") as f:
        return f.read()

XREMAP = shutil.which("xremap")
G604 = parse_devices('I: Bus=0003 Vendor=046d Product=4085 Version=1\nN: Name="Logitech G604 "\n'
                     f'H: Handlers=event11\nB: KEY={((1 << 30) | (1 << 44) | (1 << 57)):x}\n')
PLAIN = parse_devices('I: Bus=0003 Vendor=046d Product=4085 Version=1\nN: Name="A Plain Mouse"\n'
                      'H: Handlers=event20\nB: KEY=1f0000 0 0 0 0\n')


class InstallHelp(unittest.TestCase):
    def test_families(self):
        self.assertEqual(IH.family({"ID": "cachyos", "ID_LIKE": "arch"}), "arch")
        self.assertEqual(IH.family({"ID": "ubuntu", "ID_LIKE": "debian"}), "debian")
        self.assertEqual(IH.family({"ID": "linuxmint", "ID_LIKE": "ubuntu"}), "debian")
        self.assertEqual(IH.family({"ID": "fedora"}), "fedora")
        self.assertEqual(IH.family({"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"}), "other")

    def test_the_aur_package_follows_the_desktop(self):
        self.assertEqual(IH.aur_package("KDE", "wayland"), "xremap-kde-bin")
        self.assertEqual(IH.aur_package("ubuntu:GNOME", "wayland"), "xremap-gnome-bin")
        self.assertEqual(IH.aur_package("Hyprland", "wayland"), "xremap-hypr-bin")
        self.assertEqual(IH.aur_package("XFCE", "x11"), "xremap-x11-bin")

    def test_steps_per_family(self):
        arch = {"ID": "cachyos", "ID_LIKE": "arch"}
        _, cmds, _ = IH.install_steps(arch, "KDE", "wayland", which=lambda h: h == "paru")
        self.assertEqual(cmds, ["paru -S xremap-kde-bin"])
        _, cmds, _ = IH.install_steps(arch, "KDE", "wayland", which=lambda h: None)
        self.assertIn("makepkg -si", cmds[-1])
        _, cmds, _ = IH.install_steps({"ID": "fedora"}, "KDE", "wayland")
        self.assertEqual(cmds[-1], "sudo dnf install xremap")
        _, cmds, _ = IH.install_steps({"ID": "debian"}, "KDE", "wayland")
        self.assertEqual(cmds[-1], "sudo apt install xremap-full")
        _, cmds, link = IH.install_steps({"ID": "nixos"}, "KDE", "wayland")
        self.assertEqual((cmds, link), ([], IH.RELEASES))

    def test_access_steps_say_restart_and_the_risk(self):
        intro, cmds, caution, link = IH.access_steps()
        self.assertTrue(cmds[0].startswith("sudo gpasswd -a"))
        self.assertIn("restart the computer", caution)
        self.assertIn("keylogging", caution)


class World(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-world-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_check_again_walks_a_newcomer_forward(self):
        w = SandboxWorld(self.tmp, "not-installed", XREMAP)
        self.assertEqual(S.classify(w.facts(), w.our_config).case, S.NOT_INSTALLED)
        w.check_again()
        self.assertEqual(S.classify(w.facts(), w.our_config).case, S.NO_ACCESS)
        w.check_again()
        self.assertEqual(S.classify(w.facts(), w.our_config).case, S.NO_SERVICE)

    def test_a_newcomer_service_is_made_and_can_be_taken_away(self):
        w = SandboxWorld(self.tmp, "new-user", XREMAP)
        validate = (lambda p: (True, "")) if not XREMAP else __import__("uxremap.applier").applier.xremap_validator(XREMAP)
        r = SV.create_service(w.program or "/usr/bin/xremap", w.our_config, w.service, validate,
                              unit_dir=w.unit_dir, args_of_pid=w.service.args_of_pid, settle=0)
        self.assertEqual(r.status, SH.ON, r.detail)
        self.assertEqual(S.classify(w.facts(), w.our_config).case, S.OWNED)
        again = SV.create_service("/usr/bin/xremap", w.our_config, w.service, validate, unit_dir=w.unit_dir, settle=0)
        self.assertEqual(again.status, SH.REFUSED)                  # never replaces a service
        trash = os.path.join(self.tmp, "Trash")
        r = SV.remove_service(w.service, unit_dir=w.unit_dir, trash_dir=trash)
        self.assertEqual(r.status, SH.OFF, r.detail)
        self.assertTrue(os.path.exists(os.path.join(trash, "files", "xremap.service")))
        self.assertTrue(os.path.exists(os.path.join(trash, "info", "xremap.service.trashinfo")))
        self.assertTrue(os.path.exists(w.our_config))               # UXremap's own files stay

    def test_a_service_that_will_not_stay_up_is_taken_away(self):
        w = SandboxWorld(self.tmp, "new-user", XREMAP)
        r = SV.create_service("/usr/bin/xremap", w.our_config, w.service, lambda p: (True, ""),
                              unit_dir=w.unit_dir, args_of_pid=lambda pid: [], settle=0)
        self.assertEqual(r.status, SH.REVERTED)
        self.assertFalse(os.path.exists(os.path.join(w.unit_dir, "xremap.service")))

    def test_a_service_someone_else_made_is_never_removed(self):
        w = SandboxWorld(self.tmp, "existing-user", XREMAP)
        unit = os.path.join(w.unit_dir, "xremap.service")
        before = raw(unit)
        self.assertEqual(SV.remove_service(w.service, unit_dir=w.unit_dir, trash_dir=self.tmp).status, SH.REFUSED)
        with open(unit, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_trash_names_never_collide(self):
        trash = os.path.join(self.tmp, "T")
        for _ in range(2):
            p = os.path.join(self.tmp, "x.service")
            open(p, "w").close()
            SV.to_trash(p, trash)
        self.assertEqual(sorted(os.listdir(os.path.join(trash, "files"))), ["x.service", "x.service.2"])


class Screens(unittest.TestCase):
    """The first-start window on a sandbox, clicked through offscreen."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="uxremap-screens-test-")
        self.dev = load_device("g604")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def ctx(self, scenario, nodes=G604):
        c = SandboxMachine(self.tmp, scenario)
        c.devices = lambda: nodes
        return c

    def test_install_then_permissions_then_ready_for_the_mouse(self):
        c = self.ctx("not-installed")
        d = FirstStart(c)
        self.assertEqual(d.title.text(), "xremap is not installed")
        self.assertTrue(d.code.toPlainText())
        d.check_again()
        self.assertEqual(d.title.text(), "xremap needs permission to see your mouse")
        d.check_again()
        self.assertEqual((d.result(), d.live), (QDialog.Accepted, None))    # next: which mouse?

    def test_a_newcomer_gets_a_service_on_yes(self):
        c = self.ctx("new-user")
        d = FirstStart(c, self.dev)
        self.assertEqual(d.title.text(), "Start xremap in the background?")
        self.assertNotIn("--mouse", d.code.toPlainText())          # a G604 counts as a keyboard
        d.go.click()
        self.assertEqual(d.result(), QDialog.Accepted, d.status.text())
        self.assertEqual(d.live.case, S.OWNED)
        self.assertEqual(d.live.config, c.our_config)

    def test_a_plain_mouse_gets_mouse_added(self):
        d = FirstStart(self.ctx("new-user", PLAIN), self.dev)
        self.assertIn("--mouse", d.code.toPlainText())

    def test_an_existing_user_keeps_their_config_byte_for_byte(self):
        c = self.ctx("existing-user")
        their = c.world.their_config
        unit = os.path.join(c.unit_dir, "xremap.service")
        before = {p: raw(p) for p in (their, unit)}
        d = FirstStart(c, self.dev)
        self.assertEqual(d.title.text(), "You already use xremap")
        self.assertIn("uxremap-built-from", d.code.toPlainText())
        d.go.click()
        self.assertEqual(d.result(), QDialog.Accepted, d.status.text())
        self.assertEqual((d.live.case, d.live.before), (S.SHARED, [their]))
        self.assertEqual({p: raw(p) for p in (their, unit)}, before)
        s = open_session(practice=False, device_id="g604", data_dir=c.data_dir, sandbox=self.tmp, live=d.live)
        self.assertEqual(s.applier.config_path, c.our_config)
        self.assertEqual(s.project.desktop.assignments, {})          # their rules are theirs, not imported
        self.assertEqual(s.save(lambda: True).status, "saved")
        self.assertEqual({p: raw(p) for p in (their, unit)}, before)
        with open(their) as f:
            self.assertEqual(f.read(), TYPICAL)

    def test_started_outside_systemd(self):
        c = self.ctx("other-start")
        d = FirstStart(c)
        self.assertEqual(d.title.text(), "Add UXremap's file to how you start xremap")
        self.assertEqual(d.code.toPlainText(), c.our_config)
        d.check_again()                                             # the sandbox pretends it was added
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(d.live.case, S.OTHER_START)

    def test_a_service_name_keeps_its_capitals_and_the_copy_button_says_what_it_copies(self):
        c = self.ctx("other-start")
        real_state = c.state
        def system_service():
            st = real_state()
            st.why = ["xremap is started by the system service MyXremap.service"]
            return st
        c.state = system_service
        d = FirstStart(c)
        self.assertIn("xremap is started by the system service MyXremap.service, so UXremap", d.text.text())
        self.assertEqual(d.copy.text(), "Copy the file's path")
        d.page_install()                                            # a page with commands to copy
        self.assertEqual(d.copy.text(), "Copy the commands")
        self.assertIn("terminal", d.copy.toolTip())

    def test_the_undo_line_says_where_stop_using_is(self):
        d = FirstStart(self.ctx("new-user"), self.dev)
        self.assertIn("Stop using UXremap… (a button in UXremap's window)", d.after.text())

    def test_tooltips_on_these_screens_are_short_lines(self):
        d = FirstStart(self.ctx("existing-user"), self.dev)
        for w in (d.copy, d.again, d.later):
            self.assertTrue(all(len(line) <= 60 for line in w.toolTip().splitlines()), w.toolTip())


if __name__ == "__main__":
    unittest.main()
