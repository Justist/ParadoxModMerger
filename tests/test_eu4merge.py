"""Small regression suite: parser, conflict detection and safe output writing."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eu4merge.build import MARKER, merge
from eu4merge.cli import main
from eu4merge.cwparse import ParseError, Block, Scalar, parse
from eu4merge.model import Config
from eu4merge.sources import BuildError

EVENT = 'namespace = {ns}\ncountry_event = {{ id = {ns}.1 title = "t" option = {{ name = a }} }}\n'


def write(root: Path, relative: str, content="x"):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


class Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def mod(self, name, files, descriptor=None):
        root = self.base / name
        root.mkdir(parents=True, exist_ok=True)
        write(root, "descriptor.mod", descriptor if descriptor is not None else f'name = "{name}"\n')
        for relative, content in files.items():
            write(root, relative, content)
        return root

    def run_merge(self, mods, out="out", **kwargs):
        return merge(Config(mods=tuple(mods), output=self.base / out, **kwargs))

    def codes(self, plan, severity="error"):
        return sorted(i.code for i in plan.issues if i.severity == severity)


class ParserTests(unittest.TestCase):
    def test_nested_blocks_comments_strings_and_operators(self):
        text = ('# header {\nroot = { a = 1 # c }\n s = "br{ace} # not a comment" '
                'inner = { b >= 2 c != no } 1 2 3 { anon = yes } }\n')
        root = parse(text).root
        top = root.entries[0]
        self.assertEqual(top.key.text, "root")
        values = top.value
        self.assertEqual(values.find("s").value.text, "br{ace} # not a comment")
        self.assertTrue(values.find("s").value.quoted)
        self.assertEqual(values.find("inner").value.find("b").op, ">=")
        self.assertEqual([e.value.text for e in values.entries if e.key is None and isinstance(e.value, Scalar)],
                         ["1", "2", "3"])
        self.assertTrue(any(e.key is None and isinstance(e.value, Block) for e in values.entries))

    def test_repeated_keys_order_and_no_spaces(self):
        entries = parse("a=1 a=2 b={c=3}").root.entries
        self.assertEqual([(e.key.text, e.value.text if isinstance(e.value, Scalar) else "{}") for e in entries],
                         [("a", "1"), ("a", "2"), ("b", "{}")])

    def test_spans_slice_original_text_and_fingerprint_ignores_formatting(self):
        text = "x = { a = 1 }\n"
        entry = parse(text).root.entries[0]
        self.assertEqual(text[entry.start:entry.end], "x = { a = 1 }")
        first, second = parse("x = { a = 1 }"), parse("x={ # note\n  a   =   1\n}")
        self.assertEqual(first.fingerprint(first.root.entries[0]), second.fingerprint(second.root.entries[0]))
        third = parse("x = { a = 2 }")
        self.assertNotEqual(first.fingerprint(first.root.entries[0]), third.fingerprint(third.root.entries[0]))

    def test_non_ascii_text_is_not_mangled_and_bom_is_accepted(self):
        parsed = parse('\ufeffname = "caf\u00e9 \u65e5\u672c"')
        self.assertEqual(parsed.root.find("name").value.text, "caf\u00e9 \u65e5\u672c")

    def test_deep_nesting_does_not_recurse(self):
        depth = 5000
        parse("a = {" * depth + "x = 1" + "}" * depth)

    def test_errors_report_line_and_column(self):
        for text, fragment, line in [("a = {\n b = 1", "unclosed", 1), ("a = 1 }", "unmatched", 1),
                                     ("a =\n", "missing value", 1), ('a = "x\nb = 1', "unterminated", 1),
                                     ("a = 1\n= 2", "unexpected", 2)]:
            with self.subTest(text=text), self.assertRaises(ParseError) as caught:
                parse(text)
            self.assertIn(fragment, caught.exception.message)
            self.assertEqual(caught.exception.line, line)


class MergeTests(Fixture):
    def test_unifies_non_conflicting_mods_byte_for_byte(self):
        blob = bytes(range(256))
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a"), "gfx/x.dds": blob,
                           "localisation/a_l_english.yml": '\ufeffl_english:\n a_key:0 "Caf\u00e9"\n'},
                     'name = "Mod A"\ntags = { "Gameplay" }\n')
        b = self.mod("B", {"events/b.txt": EVENT.format(ns="b"), "common/ideas/b.txt": "b_ideas = { start = { } }\n",
                           "localisation/b_l_english.yml": '\ufeffl_english:\n b_key:0 "Two"\n'},
                     'name = "Mod B"\ntags = { "Gameplay" "Utilities" }\n')
        plan = self.run_merge([a, b], name="My Pack", supported_version="1.37.1")
        self.assertTrue(plan.ok, plan.issues)
        out = self.base / "out"
        self.assertEqual((out / "gfx/x.dds").read_bytes(), blob)
        self.assertEqual((out / "localisation/a_l_english.yml").read_bytes(),
                         (a / "localisation/a_l_english.yml").read_bytes())
        for name in ("events/a.txt", "events/b.txt", "common/ideas/b.txt"):
            self.assertTrue((out / name).is_file(), name)
        descriptor = (out / "descriptor.mod").read_text(encoding="utf-8")
        self.assertIn('name = "My Pack"', descriptor)
        self.assertIn('supported_version = "1.37.1"', descriptor)
        self.assertIn('tags = { "Gameplay" "Utilities" }', descriptor)
        self.assertNotIn("dependencies", descriptor)
        registration = (out / "My_Pack.mod").read_text(encoding="utf-8")
        self.assertIn(f'path = "{out.as_posix()}"', registration)
        self.assertTrue((out / MARKER).is_file())
        provenance = json.loads((out / "merge_provenance.json").read_text())
        self.assertEqual(provenance["events/b.txt"]["mod"], "Mod B")
        self.assertTrue(json.loads((out / "merge_report.json").read_text())["can_build"])

    def test_result_does_not_depend_on_mod_order_when_conflict_free(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        b = self.mod("B", {"events/b.txt": EVENT.format(ns="b")})
        self.run_merge([a, b], "ab")
        self.run_merge([b, a], "ba")
        listing = lambda name: sorted(p.relative_to(self.base / name).as_posix()
                                      for p in (self.base / name).rglob("*") if p.is_file()
                                      and p.suffix != ".json" and p.suffix != ".mod" and p.name != MARKER)
        self.assertEqual(listing("ab"), listing("ba"))

    def test_identical_duplicate_files_are_accepted_once(self):
        a = self.mod("A", {"gfx/shared.dds": b"same", "events/a.txt": EVENT.format(ns="a")})
        b = self.mod("B", {"gfx/shared.dds": b"same"})
        plan = self.run_merge([a, b])
        self.assertTrue(plan.ok)
        self.assertEqual(list(plan.identical), ["gfx/shared.dds"])
        self.assertEqual((self.base / "out/gfx/shared.dds").read_bytes(), b"same")

    def test_different_content_at_same_path_is_a_file_conflict(self):
        a = self.mod("A", {"interface/main.gui": 'guiTypes = { windowType = { name = "w" } }'})
        b = self.mod("B", {"Interface/Main.gui": 'guiTypes = { windowType = { name = "w2" } }'})
        plan = self.run_merge([a, b])
        self.assertEqual(self.codes(plan), ["file-conflict"])
        self.assertIn("letter case", plan.errors[0].message)
        self.assertFalse((self.base / "out").exists())

    def test_same_event_id_in_different_files_conflicts(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="x")})
        b = self.mod("B", {"events/other.txt": EVENT.format(ns="x").replace('title = "t"', 'title = "u"')})
        plan = self.run_merge([a, b])
        self.assertEqual(self.codes(plan), ["definition-conflict"])
        self.assertIn("event 'x.1'", plan.errors[0].message)
        self.assertEqual(len(plan.errors[0].locations), 2)

    def test_identical_definition_in_different_files_is_only_a_warning(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="x")})
        b = self.mod("B", {"events/b.txt": "# copy\n" + EVENT.format(ns="x").replace(" ", "  ")})
        plan = self.run_merge([a, b])
        self.assertTrue(plan.ok)
        self.assertEqual(self.codes(plan, "warning"), ["duplicate-definition"])

    def test_same_file_modified_by_two_mods_lists_shared_definitions(self):
        a = self.mod("A", {"events/x.txt": EVENT.format(ns="x")})
        b = self.mod("B", {"events/x.txt": EVENT.format(ns="x").replace('"t"', '"changed"')})
        plan = self.run_merge([a, b])
        self.assertEqual(self.codes(plan), ["file-conflict"])
        self.assertIn("event 'x.1'", plan.errors[0].message)

    def test_localisation_keys_per_language(self):
        a = self.mod("A", {"localisation/a_l_english.yml": 'l_english:\n k:0 "one"\n j:0 "same"\n'})
        b = self.mod("B", {"localisation/b_l_english.yml": 'l_english:\n K:0 "two"\n j:0 "same"\n',
                           "localisation/b_l_german.yml": 'l_german:\n k:0 "zwei"\n'})
        plan = self.run_merge([a, b])
        self.assertEqual(self.codes(plan), ["localisation-conflict"])
        self.assertIn("localisation:l_english 'k'", plan.errors[0].message)
        self.assertEqual(self.codes(plan, "warning"), ["duplicate-definition"])

    def test_decisions_missions_sprites_and_windows_are_indexed(self):
        a = self.mod("A", {
            "decisions/d.txt": "country_decisions = { shared_decision = { potential = { } } }",
            "missions/m.txt": "series_a = { slot = 1 shared_mission = { position = 1 } }",
            "interface/s.gfx": 'spriteTypes = { spriteType = { name = "GFX_shared" } }',
            "interface/w.gui": 'guiTypes = { windowType = { name = "shared_window" } }'})
        b = self.mod("B", {
            "decisions/d_b.txt": "country_decisions = { shared_decision = { potential = { always = yes } } }",
            "missions/m_b.txt": "series_b = { slot = 2 shared_mission = { position = 2 } }",
            "interface/s_b.gfx": 'spriteTypes = { spriteType = { name = "GFX_shared" size = { x = 1 } } }',
            "interface/w_b.gui": 'guiTypes = { windowType = { name = "shared_window" size = { x = 1 } } }'})
        plan = self.run_merge([a, b])
        names = " ".join(i.message for i in plan.errors)
        for expected in ("decision 'shared_decision'", "mission 'shared_mission'",
                         "sprite 'GFX_shared'", "gui_window 'shared_window'"):
            self.assertIn(expected, names)
        self.assertEqual(len(plan.errors), 4)

    def test_common_definitions_conflict_but_repeated_generic_keys_use_inner_names(self):
        a = self.mod("A", {"common/ideas/a.txt": "same_group = { }\n", "common/custom_gui/a.txt":
                           "custom_button = { name = one }\ncustom_button = { name = two }\n"})
        b = self.mod("B", {"common/ideas/b.txt": "SAME_GROUP = { x = 1 }\n", "common/custom_gui/b.txt":
                           "custom_button = { name = three }\ncustom_button = { name = four }\n"})
        plan = self.run_merge([a, b])
        self.assertEqual(len(plan.errors), 1)
        self.assertIn("common/ideas 'same_group'", plan.errors[0].message)

    def test_history_files_with_different_names_but_same_identity_conflict(self):
        a = self.mod("A", {"history/provinces/1 - Stockholm.txt": "owner = SWE", "history/countries/SWE - Sweden.txt": "x=1"})
        b = self.mod("B", {"history/provinces/1 - Stockholms.txt": "owner = DAN", "history/countries/SWE.txt": "x=2"})
        plan = self.run_merge([a, b])
        self.assertEqual(self.codes(plan), ["identity-conflict", "identity-conflict"])

    def test_replace_path_is_carried_over_or_flagged(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")}, 'name = "A"\nreplace_path = "events"\n')
        b = self.mod("B", {"gfx/b.dds": b"b"})
        plan = self.run_merge([a, b], "ok")
        self.assertTrue(plan.ok)
        self.assertIn('replace_path = "events"', (self.base / "ok/descriptor.mod").read_text())
        c = self.mod("C", {"events/c.txt": EVENT.format(ns="c")})
        plan = self.run_merge([a, c], "bad")
        self.assertEqual(self.codes(plan), ["replace-path"])
        self.assertFalse((self.base / "bad").exists())

    def test_defines_from_several_mods_are_order_sensitive(self):
        a = self.mod("A", {"common/defines/a.lua": "NDefines.NGame.X = 1"})
        b = self.mod("B", {"common/defines/b.lua": "NDefines.NGame.Y = 2"})
        self.assertEqual(self.codes(self.run_merge([a, b])), ["order-sensitive"])

    def test_unparseable_script_warns_by_default_and_fails_when_strict(self):
        a = self.mod("A", {"events/bad.txt": "country_event = { id = a.1", "gfx/a.dds": b"1"})
        b = self.mod("B", {"gfx/b.dds": b"2"})
        plan = self.run_merge([a, b])
        self.assertTrue(plan.ok)
        self.assertEqual(self.codes(plan, "warning"), ["parse-skipped"])
        self.assertTrue((self.base / "out/events/bad.txt").is_file())
        with self.assertRaises(BuildError):
            self.run_merge([a, b], "strict", strict_parse=True)

    def test_cp1252_scripts_are_indexed_and_copied_unchanged(self):
        raw = 'country_event = { id = c.1 title = "caf\u00e9" }'.encode("cp1252")
        a = self.mod("A", {"events/a.txt": raw})
        b = self.mod("B", {"events/b.txt": raw.replace(b"c.1", b"c.2")})
        plan = self.run_merge([a, b])
        self.assertTrue(plan.ok)
        self.assertEqual((self.base / "out/events/a.txt").read_bytes(), raw)

    def test_metadata_and_vcs_files_are_ignored(self):
        a = self.mod("A", {"readme.md": "r", ".git/config": "g", "events/a.txt": EVENT.format(ns="a")})
        b = self.mod("B", {"gfx/b.dds": b"b", "readme.md": "different"})
        plan = self.run_merge([a, b])
        self.assertTrue(plan.ok)
        self.assertFalse((self.base / "out/readme.md").exists())
        self.assertFalse((self.base / "out/.git").exists())
        self.assertIn("ignored-root-files", self.codes(plan, "warning"))

    def test_launcher_mod_file_is_resolved(self):
        mods_dir = self.base / "userdir/mod"
        mods_dir.mkdir(parents=True)
        real = self.mod("realmod", {"events/a.txt": EVENT.format(ns="a")}, 'name = "From Descriptor"\n')
        (mods_dir / "ugc_1.mod").write_text(f'name = "Launcher Name"\npath = "{real.as_posix()}"\n')
        other = self.mod("B", {"events/b.txt": EVENT.format(ns="b")})
        plan = self.run_merge([mods_dir / "ugc_1.mod", other])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.mods[0].name, "Launcher Name")  # the launcher .mod file is authoritative


class OutputSafetyTests(Fixture):
    def test_dry_run_and_report_write_no_mod(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        b = self.mod("B", {"events/b.txt": EVENT.format(ns="b")})
        report = self.base / "reports/r.json"
        plan = self.run_merge([a, b], dry_run=True, report=report)
        self.assertTrue(plan.ok)
        self.assertFalse((self.base / "out").exists())
        self.assertEqual(json.loads(report.read_text())["summary"]["output_files"], 2)

    def test_existing_output_needs_force_and_marker(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        self.run_merge([a])
        with self.assertRaises(BuildError):
            self.run_merge([a])
        self.run_merge([a], force=True)
        foreign = self.base / "foreign"
        foreign.mkdir()
        with self.assertRaises(BuildError):
            self.run_merge([a], "foreign", force=True)

    def test_failed_rebuild_keeps_previous_output_and_removes_staging(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="x")})
        self.run_merge([a])
        before = (self.base / "out/events/a.txt").read_bytes()
        b = self.mod("B", {"events/b.txt": EVENT.format(ns="x").replace('"t"', '"u"')})
        plan = self.run_merge([a, b], force=True)
        self.assertFalse(plan.ok)
        self.assertEqual((self.base / "out/events/a.txt").read_bytes(), before)
        self.assertFalse((self.base / "out/events/b.txt").exists())
        self.assertEqual([p.name for p in self.base.iterdir() if p.name.startswith(".eu4merge-stage")], [])

    def test_output_inside_or_around_a_source_is_refused(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        for output in (a / "merged", self.base):
            with self.subTest(output=output), self.assertRaises(BuildError):
                merge(Config(mods=(a,), output=output))

    def test_bad_inputs(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        with self.assertRaises(BuildError):
            self.run_merge([a, a])
        with self.assertRaises(BuildError):
            self.run_merge([self.base / "missing"])
        with self.assertRaises(BuildError):
            self.run_merge([self.mod("Z", {}, 'name = "z"\nreplace_path = "../x"\n')])


class CliTests(Fixture):
    def test_exit_codes_and_options(self):
        a = self.mod("A", {"events/a.txt": EVENT.format(ns="a")})
        b = self.mod("B", {"events/b.txt": EVENT.format(ns="b")})
        c = self.mod("C", {"events/c.txt": EVENT.format(ns="a").replace('"t"', '"u"')})
        out = str(self.base / "cli_out")
        quiet = contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())
        with quiet[0], quiet[1]:
            self._run_cli(a, b, c, out)

    def _run_cli(self, a, b, c, out):
        self.assertEqual(main([str(a), str(b), "-o", out, "--name", "CLI Pack"]), 0)
        self.assertIn('name = "CLI Pack"', (Path(out) / "descriptor.mod").read_text())
        self.assertEqual(main([str(a), str(c), "-o", str(self.base / "x"), "--dry-run"]), 1)
        self.assertEqual(main([str(a), "-o", out]), 2)  # output exists, no --force


if __name__ == "__main__":
    unittest.main(verbosity=2)
