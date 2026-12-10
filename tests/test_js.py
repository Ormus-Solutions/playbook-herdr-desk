"""Runs the JavaScript tests (tests/*.test.mjs: the chat list rules, Send to session choices, History search,
tape groups, usage reads) with node's own test runner. Skipped when node is not installed."""
import glob
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class JavaScript(unittest.TestCase):
    def test_node_tests_pass(self):
        files = sorted(glob.glob(os.path.join(HERE, "*.test.mjs")))
        self.assertEqual(len(files), 5)
        r = subprocess.run(["node", "--test", *files], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertRegex(r.stdout, r"(?m)^ℹ fail 0$")

    def test_every_mod_parses(self):
        root = os.path.join(HERE, "..", "mods")
        for path in sorted(glob.glob(os.path.join(root, "*", "*.js"))):
            r = subprocess.run(["node", "--check", path], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"{path}: {r.stderr[-500:]}")


if __name__ == "__main__":
    unittest.main()
