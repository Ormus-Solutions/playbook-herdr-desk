"""Tests for src/herdr_desk.py (the installer) and the demo, on the made-up data in examples/. Offline."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
import herdr_desk as hd  # noqa: E402

EXAMPLE = REPO / "examples" / "desk.json"


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class Demo(unittest.TestCase):
    def test_demo_prints_the_expected_output(self):
        r = subprocess.run(["bash", str(REPO / "examples" / "run.sh")], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, (REPO / "examples" / "expected-output.txt").read_text(encoding="utf-8"))

    def test_demo_leaves_no_trace_in_the_repo(self):
        before = snapshot(REPO / "examples")
        subprocess.run(["bash", str(REPO / "examples" / "run.sh")], capture_output=True, text=True, timeout=120, check=True)
        self.assertEqual(snapshot(REPO / "examples"), before)


class Home(unittest.TestCase):
    """A copy of examples/herdr-home and of the example config, in a temporary folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "herdr-home"
        shutil.copytree(REPO / "examples" / "herdr-home", self.home)
        self.cfg = self.root / "desk.json"
        shutil.copy(EXAMPLE, self.cfg)
        self.before = snapshot(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, **change):
        cfg = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        cfg.update(change)
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")

    def keys(self):
        return json.loads((self.home / "keys.json").read_text(encoding="utf-8"))


class Install(Home):
    def test_install_then_undo_leaves_the_home_as_it_was(self):
        hd.install(self.cfg, self.home, with_keys=True)
        for mod in hd.MODS:
            self.assertTrue((self.home / "mods" / mod / "mod.json").is_file(), mod)
        for rel in hd.FILES:
            self.assertTrue((self.home / rel).is_file(), rel)
        self.assertEqual(self.keys()["layout:desk"]["ctrl-shift-i"], "desk-needs.needs")
        self.assertEqual(self.keys()["layout:desk"]["ctrl-shift-g"], "layout.switch:main")  # already bound: kept
        self.assertTrue((self.home / "keys.json.bak-pre-desk").is_file())
        hd.undo(self.home)
        self.assertEqual(snapshot(self.home), self.before)

    def test_herdr_own_files_are_never_written(self):
        hd.install(self.cfg, self.home)
        after = snapshot(self.home)
        for rel, data in self.before.items():
            self.assertEqual(after[rel], data, rel)
        new = set(after) - set(self.before)
        self.assertTrue(all(hd.ours("/".join(r.split("/")[:2]) if r.startswith("mods/") else r) or r == hd.MANIFEST for r in new), new)

    def test_without_keys_keys_json_is_not_touched(self):
        lines = hd.install(self.cfg, self.home)
        self.assertEqual((self.home / "keys.json").read_bytes(), self.before["keys.json"])
        self.assertIn('  "ctrl-shift-i": "desk-needs.needs"', lines)

    def test_tiles_come_from_the_ormus_look(self):
        hd.install(self.cfg, self.home)
        tiles = (self.home / "mods" / "ormus-needs" / "tiles.js").read_bytes()
        self.assertEqual((self.home / "mods" / "desk-chats" / "tiles.js").read_bytes(), tiles)
        self.assertEqual((self.home / "mods" / "desk-needs" / "tiles.js").read_bytes(), tiles)

    def test_tiles_fall_back_to_the_repo_copy(self):
        (self.home / "mods" / "ormus-needs" / "tiles.js").unlink()
        hd.install(self.cfg, self.home)
        self.assertEqual((self.home / "mods" / "desk-chats" / "tiles.js").read_bytes(),
                         (REPO / "mods" / "desk-chats" / "tiles.js").read_bytes())

    def test_search_opens_the_ormus_picker_when_the_look_is_there(self):
        lines = hd.install(self.cfg, self.home)
        main = (self.home / "mods" / "desk-chrome" / "main.js").read_bytes()
        self.assertIn(hd.OPEN_LOOK_PICKER, main)
        self.assertIn("  search button: the Ormus look's picker (mods/ormus-picker)", lines)

    def test_works_without_the_ormus_look(self):
        for m in ("ormus-chrome", "ormus-picker", "ormus-spaces", "ormus-needs"):
            shutil.rmtree(self.home / "mods" / m, ignore_errors=True)
        self.before = snapshot(self.home)
        lines = hd.install(self.cfg, self.home)
        chrome = self.home / "mods" / "desk-chrome"
        main = (chrome / "main.js").read_bytes()
        self.assertNotIn(hd.OPEN_LOOK_PICKER, main)
        self.assertEqual(main.count(hd.OPEN_HERDR_PICKER), 1)
        self.assertIn("  search button: Herdr's own picker (no mods/ormus-picker in the home)", lines)
        # the layout's fonts travel with the header mod, so the look is not needed for them
        for font in ("Inter.ttf", "CormorantGaramond.ttf"):
            self.assertTrue((chrome / "fonts" / font).is_file(), font)
        self.assertEqual((self.home / "mods" / "desk-chats" / "tiles.js").read_bytes(),
                         (REPO / "mods" / "desk-chats" / "tiles.js").read_bytes())
        hd.undo(self.home)
        self.assertEqual(snapshot(self.home), self.before)

    def test_brand_name_and_mark_from_the_config(self):
        (self.root / "logo.png").write_bytes(b"\x89PNG made up")
        self.config(brand={"name": "Ana's \"desk\"", "mark": "logo.png"})
        hd.install(self.cfg, self.home)
        chrome = self.home / "mods" / "desk-chrome"
        self.assertEqual((chrome / "mark.png").read_bytes(), b"\x89PNG made up")
        self.assertFalse((chrome / "mark.svg").exists())
        self.assertIn('BRAND = { name: "Ana\'s \\"desk\\"", mark: "mark.png" }', (chrome / "brand.js").read_text())

    def test_install_again_replaces_the_mods_and_keeps_the_keys_record(self):
        hd.install(self.cfg, self.home, with_keys=True)
        (self.home / "mods" / "desk-home" / "stray.txt").write_text("x")
        hd.install(self.cfg, self.home)
        self.assertFalse((self.home / "mods" / "desk-home" / "stray.txt").exists())
        manifest = json.loads((self.home / hd.MANIFEST).read_text())
        self.assertEqual(manifest["keys"], {"layout:desk": {"ctrl-shift-i": "desk-needs.needs"}})
        hd.undo(self.home)
        self.assertEqual(snapshot(self.home), self.before)

    def test_a_key_changed_after_install_stays(self):
        hd.install(self.cfg, self.home, with_keys=True)
        keys = self.keys()
        keys["layout:desk"]["ctrl-shift-i"] = "my.own"
        (self.home / "keys.json").write_text(json.dumps(keys))
        lines = hd.undo(self.home)
        self.assertEqual(self.keys()["layout:desk"]["ctrl-shift-i"], "my.own")
        self.assertIn("  layout:desk ctrl-shift-i was changed after install: left as it is", lines)
        self.assertTrue((self.home / "keys.json.bak-pre-desk").is_file())  # it differs, so the copy stays


class Refusals(Home):
    def stops(self, fn, *args, says):
        with self.assertRaises(hd.Stop) as e:
            fn(*args)
        self.assertIn(says, str(e.exception))
        self.assertEqual(snapshot(self.home), self.before)  # nothing was written

    def test_a_desk_folder_this_tool_did_not_make(self):
        (self.home / "mods" / "desk-home").mkdir()
        (self.home / "mods" / "desk-home" / "mine.js").write_text("x")
        self.before = snapshot(self.home)
        self.stops(hd.install, self.cfg, self.home, says="mods/desk-home already in")

    def test_no_home(self):
        with self.assertRaises(hd.Stop) as e:
            hd.install(self.cfg, self.root / "nowhere")
        self.assertIn("no Herdr home", str(e.exception))

    def test_bad_configs(self):
        cases = [
            ({"workspaces": {}}, "at least one Linear workspace"),
            ({"default_workspace": "umbrella"}, "'default_workspace' is 'umbrella'"),
            ({"whatsapp": {"server": "x"}}, "'whatsapp' needs"),
            ({"microsoft": {"command": "ms"}}, "'microsoft' needs command (a list)"),
            ({"microsoft": {"command": ["ms"], "workspace": "nope"}}, "'microsoft.workspace' is 'nope'"),
            ({"brand": {"name": "X", "mark": "missing.svg"}}, "'brand.mark': no file"),
            ({"brand": {"name": "X", "mark": "logo.gif"}}, "an .svg or .png file"),
            ({"hide": "wa:1"}, "'hide' is a list"),
        ]
        for change, says in cases:
            with self.subTest(says=says):
                self.config(**change)
                self.stops(hd.install, self.cfg, self.home, says=says)
        self.cfg.write_text("{not json", encoding="utf-8")
        self.stops(hd.install, self.cfg, self.home, says="is not valid JSON")
        self.stops(hd.install, self.root / "none.json", self.home, says="copy examples/desk.json there first")

    def test_undo_without_an_install(self):
        self.stops(hd.undo, self.home, says="nothing from this tool to undo")

    def test_undo_refuses_a_manifest_that_names_other_files(self):
        hd.install(self.cfg, self.home)
        m = json.loads((self.home / hd.MANIFEST).read_text())
        m["paths"].append("mods/spaces")
        (self.home / hd.MANIFEST).write_text(json.dumps(m))
        self.before = snapshot(self.home)
        self.stops(hd.undo, self.home, says="not one of the Desk's own files")


class Preview(Home):
    def test_never_prints_a_key(self):
        fake = self.root / "fake-home"
        key = fake / ".config" / "herdr-desk" / "linear" / "globex"
        key.parent.mkdir(parents=True)
        key.write_text("lin_secret_value_123")
        text = "\n".join(hd.preview(hd.load_config(self.cfg), self.cfg, fake))
        self.assertNotIn("secret", text)
        self.assertIn("key ~/.config/herdr-desk/linear/globex (found)", text)
        self.assertIn("key ~/.config/herdr-desk/linear/acme (no file yet)", text)

    def test_sources_left_out_say_so(self):
        cfg = {"workspaces": {"a": {}}}
        self.cfg.write_text(json.dumps(cfg))
        text = "\n".join(hd.preview(hd.load_config(self.cfg), self.cfg, self.root))
        for line in ("Gmail            not read", "WhatsApp         not read", "Outlook + Teams  not read"):
            self.assertIn(line, text)


class Command(Home):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = hd.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_check_writes_nothing(self):
        code, out, _ = self.run_cli("check", "--config", str(self.cfg), "--home", str(self.home), "--keys")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^check: the Desk fits .*; install would write \d+ files\n$")
        self.assertEqual(snapshot(self.home), self.before)

    def test_a_stop_exits_1_with_the_reason(self):
        code, _, err = self.run_cli("undo", "--home", str(self.home))
        self.assertEqual(code, 1)
        self.assertIn("undo: no .herdr-desk.json", err)


if __name__ == "__main__":
    unittest.main()


class Layout(unittest.TestCase):
    def test_layout_names_only_desk_mods_and_herdr_own(self):
        text = (REPO / "layouts" / "desk.json").read_text(encoding="utf-8")
        layout = json.loads(text)
        self.assertEqual((layout["preview"], layout["theme"]), ("layouts/desk.svg", "desk-sol"))
        mods = set()

        def walk(node):
            if isinstance(node, dict):
                if isinstance(node.get("mod"), str):
                    mods.add(node["mod"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(layout)
        herdr_own = {"tabs", "files", "changes", "workspace-status"}
        self.assertEqual(mods - herdr_own, {"desk-chrome", "desk-needs", "desk-chats", "desk-pane"})
        json.loads((REPO / "themes" / "desk-sol.json").read_text(encoding="utf-8"))

    def test_every_mod_has_a_manifest(self):
        for mod in hd.MODS:
            json.loads((REPO / "mods" / mod / "mod.json").read_text(encoding="utf-8"))
