"""Step 1 of living beside a person's own config: the pure parts (devices, the drop-in text)."""
import unittest

from uxremap import dropin as D
from uxremap import input_devices as I

# A keyboard-like mouse (keys incl. Space/A/Z, like the G604), a plain mouse, and a tablet.
PROC = """I: Bus=0003 Vendor=046d Product=4085 Version=0111
N: Name="Logitech G604 "
H: Handlers=sysrq kbd leds event11 mouse1
B: KEY=200100040000000
B: ABS=100000000

I: Bus=0003 Vendor=1234 Product=0001 Version=0111
N: Name="Plain USB Mouse"
H: Handlers=mouse2 event20
B: KEY=1f0000 0 0 0 0

I: Bus=0003 Vendor=5678 Product=0002 Version=0111
N: Name="Drawing Tablet"
H: Handlers=mouse3 event21
B: KEY=10000 0 0 0 0
B: ABS=3
"""


class Devices(unittest.TestCase):
    def setUp(self):
        self.nodes = I.parse_devices(PROC)
        self.g604, self.plain, self.tablet = self.nodes

    def test_reads_names_ids_nodes_and_kinds(self):
        self.assertEqual(self.g604.name, "Logitech G604 ")
        self.assertEqual(self.g604.usb, "046d:4085")
        self.assertEqual(self.g604.paths, ["/dev/input/event11"])
        self.assertTrue(self.g604.is_keyboard)
        self.assertTrue(self.plain.is_mouse and not self.plain.is_keyboard)
        self.assertFalse(self.tablet.is_mouse)            # absolute axes: xremap leaves it alone

    def test_matching_like_xremap(self):
        for f in ("/dev/input/event11", "event11", "Logitech G604 ", "G604", "ids:0x046d:0x4085", "ids:046d:0"):
            self.assertTrue(I.matches(self.g604, f), f)
        for f in ("event1", "ids:0x046d:0x0001", "ids:0:0", "Razer"):
            self.assertFalse(I.matches(self.g604, f), f)

    def test_flag_values(self):
        args = ["xremap", "--device", "a,b", "--device=c", "--ignore=d", "x.yml"]
        self.assertEqual(I.flag_values(args, "--device"), ["a", "b", "c"])
        self.assertEqual(I.flag_values(args, "--ignore"), ["d"])

    def test_mouse_plan(self):
        base = ["/usr/bin/xremap", "--watch=device", "c.yml"]
        self.assertEqual(I.mouse_plan([self.g604], base)[0], I.HELD)          # a keyboard to xremap
        self.assertEqual(I.mouse_plan([self.plain], base)[0], I.NEEDS_MOUSE)
        self.assertEqual(I.mouse_plan([self.plain], base + ["--mouse"])[0], I.HELD)
        self.assertEqual(I.mouse_plan([self.plain], base + ["--device", "Keyboard"])[0], I.BLOCKED)
        self.assertEqual(I.mouse_plan([self.plain], base + ["--device=Plain"])[0], I.HELD)
        self.assertEqual(I.mouse_plan([self.g604], base + ["--ignore", "G604"])[0], I.BLOCKED)
        self.assertEqual(I.mouse_plan([self.tablet], base)[0], I.BLOCKED)
        self.assertEqual(I.mouse_plan([], base)[0], I.BLOCKED)                # not plugged in


class DropinText(unittest.TestCase):
    OURS = "/home/user/.config/uxremap/xremap.yml"

    def test_their_line_is_kept_exactly_and_ours_appended(self):
        base = '/usr/bin/xremap  --watch=device "/home/user/my configs/x.yml"'
        self.assertEqual(D.build_line(base, self.OURS, False), base + " " + self.OURS)

    def test_mouse_goes_after_the_xremap_word(self):
        self.assertEqual(D.build_line("/usr/bin/xremap c.yml", self.OURS, True),
                         f"/usr/bin/xremap --mouse c.yml {self.OURS}")
        self.assertEqual(D.build_line("/usr/bin/env RUST_LOG=info -/usr/bin/xremap c.yml", self.OURS, True),
                         f"/usr/bin/env RUST_LOG=info -/usr/bin/xremap --mouse c.yml {self.OURS}")
        self.assertEqual(D.build_line("xremap --mouse c.yml", self.OURS, True), f"xremap --mouse c.yml {self.OURS}")

    def test_odd_paths_are_quoted_for_systemd(self):
        self.assertEqual(D.quote("/home/a b/100%/$x.yml"), '"/home/a b/100%%/$$x.yml"')
        self.assertEqual(D.quote("/plain/path.yml"), "/plain/path.yml")
        line = D.build_line("xremap c.yml", "/home/a b/x.yml", False)
        self.assertEqual(D.args_of(line), ["xremap", "c.yml", "/home/a b/x.yml"])

    def test_lines_it_will_not_rewrite(self):
        for base in ("/usr/bin/sh -c 'xremap c.yml'", 'xremap "c.yml', f"xremap c.yml {self.OURS}"):
            with self.assertRaises(D.CannotShare, msg=base):
                D.build_line(base, self.OURS, False)

    def test_the_dropin_records_its_source_and_clears_execstart(self):
        base = "/usr/bin/xremap --watch=device c.yml"
        text = D.build_dropin(base, self.OURS, False)
        self.assertTrue(D.is_ours(text))
        self.assertEqual(D.built_from(text), base)
        self.assertEqual(D.exec_starts(["[Service]\nExecStart=" + base + "\n", text]),
                         [f"{base} {self.OURS}"])
        self.assertIsNone(D.built_from("[Service]\nExecStart=\n"))

    def test_exec_starts_follows_systemd(self):
        unit = ("[Unit]\nExecStart=not-a-service-key\n[Service]\n# ExecStart=commented\n"
                "ExecStart=/usr/bin/xremap \\\n  --watch=device c.yml\n")
        self.assertEqual(D.exec_starts([unit]), ["/usr/bin/xremap --watch=device c.yml"])
        self.assertEqual(D.exec_starts([unit, "[Service]\nExecStart=\nExecStart=xremap d.yml\n"]), ["xremap d.yml"])
        self.assertEqual(len(D.exec_starts([unit, "[Service]\nExecStart=xremap d.yml\n"])), 2)

    def test_configs_of_skips_flag_values(self):
        self.assertEqual(D.configs_of('/usr/bin/xremap --device "My Mouse" --watch=device --mouse a.yml b.toml'),
                         ["a.yml", "b.toml"])
        self.assertEqual(D.configs_of("/usr/bin/xremap --ignore=x c.yml"), ["c.yml"])


if __name__ == "__main__":
    unittest.main()
