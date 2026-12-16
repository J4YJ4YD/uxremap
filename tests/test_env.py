import unittest

from uxremap.xremap_env import find_program, parse_exec_start


class Env(unittest.TestCase):
    def test_his_exec_start(self):
        prog, flags, cfg = parse_exec_start("ExecStart=/usr/bin/xremap --watch=device /home/user/.config/xremap/config.yml")
        self.assertEqual((prog, flags, cfg), ("/usr/bin/xremap", ["--watch=device"], ["/home/user/.config/xremap/config.yml"]))

    def test_mouse_flag_two_configs_and_systemd_prefix(self):
        prog, flags, cfg = parse_exec_start("ExecStart=-/usr/bin/xremap --mouse --watch=device '/a b/one.yml' /c/two.yaml")
        self.assertEqual(prog, "/usr/bin/xremap")
        self.assertEqual(flags, ["--mouse", "--watch=device"])
        self.assertEqual(cfg, ["/a b/one.yml", "/c/two.yaml"])

    def test_an_override_that_is_not_a_program_is_skipped(self):
        import tempfile
        with tempfile.NamedTemporaryFile() as f:                  # exists, but is not executable
            self.assertNotEqual(find_program(f.name), f.name)
        self.assertNotEqual(find_program("/no/such/xremap"), "/no/such/xremap")

if __name__ == "__main__":
    unittest.main()
