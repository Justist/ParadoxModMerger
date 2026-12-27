"""Synthetic regression fixtures; these do not execute the EU4 engine."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
from pathlib import Path
import sys
import tempfile
from typing import Dict, Iterable, Optional, Tuple
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from paradoxmodmerger.analysis import analyze
from paradoxmodmerger.build import MARKER, _commit, make_plan, merge, write_output
from paradoxmodmerger.cli import main
from paradoxmodmerger.cwparse import Block, ParseError, Scalar, parse
from paradoxmodmerger.model import Config, Identity
from paradoxmodmerger.policy import Selection
from paradoxmodmerger.profiles import category, parse_document
from paradoxmodmerger.sources import BuildError, decode, load_mod, safe_relative


def event(identity: str, title: str = 't') -> str:
    namespace = identity.rpartition('.')[0]
    return f'namespace={namespace}\ncountry_event={{id={identity} title="{title}" option={{name=a}}}}\n'


def put(root: Path, relative: str, content: str | bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    return path


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def mod(self, name: str, files: Dict[str, str | bytes], descriptor: Optional[str] = None) -> Path:
        root = self.base / name
        root.mkdir(exist_ok=True)
        put(root, 'descriptor.mod', descriptor if descriptor is not None else f'name="{name}"')
        for path, data in files.items():
            put(root, path, data)
        return root

    def run_merge(self, *mods: Path, folder: str = 'output', **options):
        return merge(Config(mods=tuple(mods), output=self.base / folder, **options))

    def text(self, relative: str, folder: str = 'output') -> str:
        return decode((self.base / folder / relative).read_bytes())[0]

    def all_text(self, folder: str = 'events', output: str = 'output') -> str:
        return '\n'.join(decode(p.read_bytes())[0] for p in (self.base / output / folder).rglob('*') if p.is_file())


class PriorityTests(Fixture):
    def test_same_file_unique_events_are_united_and_duplicate_uses_last_mod(self):
        a = self.mod('A', {'events/shared.txt': event('x.1', 'A') + event('x.2', 'uniqueA')})
        b = self.mod('B', {'events/shared.txt': event('x.1', 'B') + event('x.3', 'uniqueB')})
        plan = self.run_merge(a, b)
        self.assertTrue(plan.ok)
        text = self.text('events/shared.txt')
        for title in ('B', 'uniqueA', 'uniqueB'):
            self.assertIn(f'title="{title}"', text)
        self.assertNotIn('title="A"', text)
        self.assertEqual(text.count('id=x.1'), 1)
        self.assertTrue(any(d.identity == 'x.1' and d.winner.startswith('B:') for d in plan.decisions))

    def test_reversing_mods_reverses_the_winner(self):
        a = self.mod('A', {'events/a.txt': event('x.1', 'A')})
        b = self.mod('B', {'events/b.txt': event('x.1', 'B')})
        self.run_merge(a, b)
        self.run_merge(b, a, folder='reverse')
        self.assertIn('title="B"', self.all_text())
        self.assertNotIn('title="A"', self.all_text())
        self.assertIn('title="A"', self.all_text(output='reverse'))

    def test_losing_file_remains_to_shadow_vanilla(self):
        a = self.mod('A', {'events/a.txt': event('x.1', 'A')})
        b = self.mod('B', {'events/b.txt': event('x.1', 'B')})
        self.run_merge(a, b)
        self.assertTrue((self.base/'output/events/a.txt').is_file())
        self.assertNotIn('country_event', self.text('events/a.txt'))
        self.assertIn('namespace=x', self.text('events/a.txt'))

    def test_event_id_numeric_suffixes_are_compared_numerically(self):
        a = self.mod('A', {'events/a.txt': event('x.001', 'A')})
        b = self.mod('B', {'events/b.txt': event('x.1', 'B')})
        self.run_merge(a, b)
        self.assertNotIn('title="A"', self.all_text())
        self.assertIn('title="B"', self.all_text())

    def test_whole_definition_not_deep_merged(self):
        a = self.mod('A', {'common/ideas/a.txt': 'idea={a=1 b=2}'})
        b = self.mod('B', {'common/ideas/b.txt': 'idea={b=3}'})
        self.run_merge(a, b)
        text = self.all_text('common/ideas')
        self.assertIn('idea={b=3}', text)
        self.assertNotIn('a=1', text)
        self.assertNotIn('b=2', text)

    def test_same_id_within_one_mod_uses_filename_then_source_order_and_warns(self):
        a = self.mod('A', {'events/a.txt': event('x.1', 'first'),
                           'events/z.txt': event('x.1', 'second') + event('x.1', 'last')})
        plan = self.run_merge(a)
        self.assertEqual(self.all_text().count('id=x.1'), 1)
        self.assertIn('title="last"', self.all_text())
        self.assertTrue(any(i.code == 'duplicate-within-mod' for i in plan.issues))

    def test_ids_preserve_case_with_explicit_ignore_option(self):
        a = self.mod('A', {'common/ideas/a.txt': 'MyID={a=1}'})
        b = self.mod('B', {'common/ideas/b.txt': 'myid={b=2}'})
        self.run_merge(a, b)
        self.assertIn('MyID', self.all_text('common/ideas'))
        self.run_merge(a, b, folder='folded', ignore_id_case=True)
        self.assertNotIn('MyID', self.all_text('common/ideas', 'folded'))

    def test_named_repeated_declaration_identity_even_when_only_one_per_file(self):
        a = self.mod('A', {'common/custom_gui/a.txt': 'custom_button={name=one x=1}'})
        b = self.mod('B', {'common/custom_gui/b.txt': 'custom_button={name=two x=2}'})
        self.run_merge(a, b)
        text = self.all_text('common/custom_gui')
        self.assertIn('name=one', text)
        self.assertIn('name=two', text)

    def test_named_declaration_collision_uses_name(self):
        a = self.mod('A', {'common/custom_gui/a.txt': 'custom_button={name=one x=1}'})
        b = self.mod('B', {'common/custom_gui/b.txt': 'custom_button={name=one x=2}'})
        self.run_merge(a, b)
        self.assertNotIn('x=1', self.all_text('common/custom_gui'))
        self.assertIn('x=2', self.all_text('common/custom_gui'))

    def test_decision_wrappers_merge_child_definitions(self):
        a = self.mod('A', {'decisions/a.txt': 'country_decisions={one={x=1} shared={x=1}}'})
        b = self.mod('B', {'decisions/a.txt': 'country_decisions={two={x=2} shared={x=2}}'})
        self.run_merge(a, b)
        text = self.text('decisions/a.txt')
        self.assertEqual(text.count('country_decisions ='), 1)
        for value in ('one={x=1}', 'two={x=2}', 'shared={x=2}'):
            self.assertIn(value, text)
        self.assertNotIn('shared={x=1}', text)

    def test_ui_keeps_unique_windows_but_replaces_a_window_atomically(self):
        a = self.mod('A', {'interface/a.gui': 'guiTypes={windowType={name=w old={x=1}} windowType={name=unique}}'})
        b = self.mod('B', {'interface/a.gui': 'GUITYPES={windowType={name=w new={x=2}}}'})
        self.run_merge(a, b)
        text = self.text('interface/a.gui')
        self.assertEqual(text.count('guiTypes ='), 1)
        self.assertIn('name=unique', text)
        self.assertIn('new={x=2}', text)
        self.assertNotIn('old=', text)

    def test_sprites_across_filenames_are_globally_deduplicated(self):
        a = self.mod('A', {'interface/a.gfx': 'spriteTypes={spriteType={name=GFX_a texturefile="a.dds"}}'})
        b = self.mod('B', {'interface/b.gfx': 'spriteTypes={spriteType={name=GFX_a texturefile="b.dds"}}'})
        self.run_merge(a, b)
        self.assertEqual(self.all_text('interface').count('name=GFX_a'), 1)
        self.assertIn('b.dds', self.all_text('interface'))

    def test_mission_series_is_atomic_and_child_ids_are_resolved_across_surviving_series(self):
        a = self.mod('A', {'missions/a.txt': 'series_a={slot=1 same={position=1 effect={a=1}} unique={position=2}}'})
        b = self.mod('B', {'missions/b.txt': 'series_b={slot=2 same={position=1 effect={b=2}}}'})
        plan = self.run_merge(a, b)
        text = self.all_text('missions')
        self.assertEqual(text.count('same={'), 1)
        self.assertIn('unique={', text)
        self.assertNotIn('a=1', text)
        self.assertTrue(any(d.kind == 'mission' and d.identity == 'same' for d in plan.decisions))

    def test_same_series_does_not_merge_inner_fields(self):
        a = self.mod('A', {'missions/a.txt': 'series={slot=1 old={position=1}}'})
        b = self.mod('B', {'missions/b.txt': 'series={slot=2 new={position=1}}'})
        self.run_merge(a, b)
        self.assertNotIn('old=', self.all_text('missions'))
        self.assertIn('new=', self.all_text('missions'))

    def test_localisation_same_file_and_cross_file_resolution_with_bom(self):
        a = self.mod('A', {'localisation/x_l_english.yml': 'l_english:\n key:0 "A"\n unique:0 "café 日本"\n'})
        b = self.mod('B', {'localisation/x_l_english.yml': 'l_english:\n key:0 "B"\n',
                           'localisation/y_l_german.yml': 'l_german:\n key:0 "Deutsch"\n'})
        self.run_merge(a, b)
        text = self.text('localisation/x_l_english.yml')
        self.assertIn('key:0 "B"', text)
        self.assertIn('unique:0 "café 日本"', text)
        self.assertNotIn('key:0 "A"', text)
        self.assertTrue((self.base/'output/localisation/x_l_english.yml').read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertIn('Deutsch', self.text('localisation/y_l_german.yml'))

    def test_localisation_duplicate_in_different_paths_removed(self):
        a = self.mod('A', {'localisation/a_l_english.yml': 'l_english:\n key:0 "A"\n'})
        b = self.mod('B', {'localisation/b_l_english.yml': 'l_english:\n key:0 "B"\n'})
        self.run_merge(a, b)
        self.assertNotIn('"A"', self.all_text('localisation'))
        self.assertIn('"B"', self.all_text('localisation'))

    def test_opaque_assets_and_unregistered_files_use_whole_file_priority(self):
        a = self.mod('A', {'gfx/a.dds': b'A', 'common/countries/SWE.txt': 'color={1 2 3}'})
        b = self.mod('B', {'gfx/a.dds': b'B', 'common/countries/SWE.txt': 'color={4 5 6}'})
        plan = self.run_merge(a, b)
        self.assertEqual((self.base/'output/gfx/a.dds').read_bytes(), b'B')
        self.assertEqual(self.text('common/countries/SWE.txt'), 'color={4 5 6}')
        self.assertTrue(any(i.code == 'unregistered-format' for i in plan.issues))

    def test_file_bound_common_country_and_unit_data_are_not_global_definition_merged(self):
        a = self.mod('A', {'common/countries/one.txt': 'color={1 2 3}', 'common/units/a.txt': 'type=infantry'})
        b = self.mod('B', {'common/countries/two.txt': 'color={4 5 6}', 'common/units/b.txt': 'type=cavalry'})
        self.run_merge(a, b)
        self.assertIn('color={1 2 3}', self.text('common/countries/one.txt'))
        self.assertIn('type=infantry', self.text('common/units/a.txt'))


class ContextTests(Fixture):
    def test_compatible_constants_and_namespaces_merge(self):
        a = self.mod('A', {'events/a.txt': '@v=1\n' + event('a.1')})
        b = self.mod('B', {'events/a.txt': '@v=1\n' + event('b.1')})
        plan = self.run_merge(a, b)
        text = self.text('events/a.txt')
        self.assertIn('namespace=a', text)
        self.assertIn('namespace=b', text)
        self.assertEqual(text.count('@v=1'), 1)
        self.assertEqual(len(plan.files), 1)

    def test_conflicting_file_local_constants_partition_without_rewriting(self):
        a = self.mod('A', {'common/scripted_effects/a.txt': '@v=1\na={add_prestige=@v}'})
        b = self.mod('B', {'common/scripted_effects/a.txt': '@v=2\nb={add_prestige=@v}'})
        plan = self.run_merge(a, b)
        files = list((self.base/'output/common/scripted_effects').glob('*.txt'))
        self.assertEqual(len(files), 2)
        self.assertIn('@v=2', self.text('common/scripted_effects/a.txt'))
        extra = next(p for p in files if p.name != 'a.txt')
        self.assertIn('@v=1', extra.read_text())
        self.assertIn('a={add_prestige=@v}', extra.read_text())
        self.assertTrue(any(d.kind == 'context-partition' for d in plan.decisions))

    def test_optional_macros_and_multiline_quoted_code_are_not_executed(self):
        text = 'helper={[[!amount] custom_tooltip="[Root.GetName]" ] [[amount] for={effect="\nif={limit={always=yes} add_prestige=1}\n"} ]}'
        a = self.mod('A', {'common/scripted_effects/a.txt': text})
        b = self.mod('B', {'common/scripted_effects/a.txt': 'another={add_prestige=5}'})
        self.run_merge(a, b)
        self.assertIn(text, self.text('common/scripted_effects/a.txt'))
        self.assertNotIn('imr_private', self.text('common/scripted_effects/a.txt'))

    def test_unchanged_files_cp1252_and_bom_are_preserved_exactly(self):
        cp = event('a.1', 'café').encode('cp1252')
        bom = ('\ufeff' + event('b.1')).encode('utf-8')
        a = self.mod('A', {'events/a.txt': cp, 'events/b.txt': bom})
        self.run_merge(a)
        self.assertEqual((self.base/'output/events/a.txt').read_bytes(), cp)
        self.assertEqual((self.base/'output/events/b.txt').read_bytes(), bom)

    def test_merged_cp1252_scripts_retain_a_compatible_encoding(self):
        a = self.mod('A', {'events/a.txt': event('x.1', 'café').encode('cp1252')})
        b = self.mod('B', {'events/a.txt': event('x.2', 'été').encode('cp1252')})
        self.run_merge(a, b)
        raw = (self.base/'output/events/a.txt').read_bytes()
        self.assertIn(b'caf\xe9', raw)
        self.assertIn(b'\xe9t\xe9', raw)

    def test_mixed_codepages_upgrade_to_signalled_utf8_when_required(self):
        a = self.mod('A', {'events/a.txt': event('x.1', '日本')})
        b = self.mod('B', {'events/a.txt': event('x.2', 'été').encode('cp1252')})
        self.run_merge(a, b)
        raw = (self.base/'output/events/a.txt').read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertIn('日本', raw.decode('utf-8-sig'))

    def test_identical_same_path_files_are_byte_preserved(self):
        raw = ('# header\r\n' + event('a.1')).encode()
        a = self.mod('A', {'events/a.txt': raw})
        b = self.mod('B', {'events/a.txt': raw})
        plan = self.run_merge(a, b)
        self.assertEqual((self.base/'output/events/a.txt').read_bytes(), raw)
        self.assertEqual(len(plan.identical), 1)

    def test_context_partition_name_collision_gets_a_different_name(self):
        a = self.mod('A', {'common/scripted_effects/a.txt': '@x=1\na={v=@x}',
                           'common/scripted_effects/_pmm_0000_0000_a.txt': 'c={v=3}'})
        b = self.mod('B', {'common/scripted_effects/a.txt': '@x=2\nb={v=@x}'})
        self.run_merge(a, b)
        self.assertEqual(len(list((self.base/'output/common/scripted_effects').glob('*.txt'))), 3)
        self.assertIn('c={v=3}', self.text('common/scripted_effects/_pmm_0000_0000_a.txt'))

    def test_unsupported_parse_falls_back_to_highest_file_without_partial_merge(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        b = self.mod('B', {'events/a.txt': 'country_event={id=b.1'})
        plan = self.run_merge(a, b)
        self.assertEqual(self.text('events/a.txt'), 'country_event={id=b.1')
        self.assertTrue(any(i.code == 'file-fallback' for i in plan.issues))
        with self.assertRaises(BuildError):
            self.run_merge(a, b, folder='strict', strict_parse=True)


class LayerAndSafetyTests(Fixture):
    def test_replace_path_masks_earlier_mods_but_not_own_or_later_files(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        b = self.mod('B', {'events/b.txt': event('b.1')}, 'name="B" replace_path="events"')
        c = self.mod('C', {'events/c.txt': event('c.1')})
        plan = self.run_merge(a, b, c)
        self.assertFalse((self.base/'output/events/a.txt').exists())
        self.assertIn('b.1', self.text('events/b.txt'))
        self.assertIn('c.1', self.text('events/c.txt'))
        self.assertIn('replace_path = "events"', self.text('descriptor.mod'))
        self.assertTrue(any(d.kind == 'replace_path' for d in plan.decisions))

    def test_empty_replace_path_masks_persist(self):
        a = self.mod('A', {}, 'name="A" replace_path="events"')
        plan = self.run_merge(a)
        self.assertEqual(plan.replace_paths, ('events',))
        self.assertIn('replace_path = "events"', self.text('descriptor.mod'))

    def test_mask_is_a_path_boundary_not_a_string_prefix(self):
        a = self.mod('A', {'events_extra/x.bin': b'x'})
        b = self.mod('B', {}, 'name="B" replace_path="events"')
        self.run_merge(a, b)
        self.assertTrue((self.base/'output/events_extra/x.bin').is_file())

    def test_history_alias_picks_one_whole_history_file(self):
        a = self.mod('A', {'history/provinces/1 - One.txt': 'owner=A 1444.1.1={x=1}'})
        b = self.mod('B', {'history/provinces/1 - Other.txt': 'owner=B 1444.1.1={x=2}'})
        plan = self.run_merge(a, b)
        self.assertEqual(len(list((self.base/'output/history/provinces').glob('*.txt'))), 1)
        self.assertTrue(any(i.code == 'history-alias' for i in plan.issues))

    def test_check_mode_retains_no_write_behavior(self):
        a = self.mod('A', {'events/a.txt': event('a.1', 'A')})
        b = self.mod('B', {'events/b.txt': event('a.1', 'B')})
        plan = self.run_merge(a, b, mode='check')
        self.assertFalse(plan.ok)
        self.assertFalse((self.base/'output').exists())

    def test_dry_run_writes_only_explicit_report(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        report = self.base/'report.json'
        self.run_merge(a, dry_run=True, report=report)
        self.assertTrue(report.is_file())
        self.assertFalse((self.base/'output').exists())

    def test_report_and_provenance_json_are_serializable(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        self.run_merge(a)
        report = json.loads(self.text('merge_report.json'))
        self.assertEqual(report['format_version'], 2)
        self.assertEqual(report['mode'], 'priority')
        provenance = json.loads(self.text('merge_provenance.json'))
        self.assertEqual(provenance['events/a.txt']['sources'][0]['mod'], 'A')

    def test_source_and_output_report_overlap_rejected(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        for output in (a, a/'nested', self.base):
            with self.subTest(output=output), self.assertRaises(BuildError):
                merge(Config(mods=(a,), output=output))
        with self.assertRaises(BuildError):
            self.run_merge(a, report=a/'events/a.txt')
        with self.assertRaises(BuildError):
            self.run_merge(a, report=self.base/'output/report.json')

    def test_force_only_replaces_marked_outputs(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        self.run_merge(a)
        with self.assertRaises(BuildError): self.run_merge(a)
        self.run_merge(a, force=True)
        foreign = self.base/'foreign';foreign.mkdir()
        with self.assertRaises(BuildError): self.run_merge(a, folder='foreign', force=True)

    def test_invalid_new_input_preserves_previous_output(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        self.run_merge(a)
        before = (self.base/'output/events/a.txt').read_bytes()
        put(a, 'events/a.txt', 'x={')
        with self.assertRaises(BuildError): self.run_merge(a, force=True, strict_parse=True)
        self.assertEqual((self.base/'output/events/a.txt').read_bytes(), before)

    def test_copy_failure_preserves_previous_output_and_cleans_stage(self):
        a = self.mod('A', {'gfx/a.dds': b'A'})
        self.run_merge(a)
        with patch('paradoxmodmerger.build.shutil.copyfile', side_effect=OSError('failure')):
            with self.assertRaises(OSError): self.run_merge(a, force=True)
        self.assertEqual((self.base/'output/gfx/a.dds').read_bytes(), b'A')
        self.assertFalse(list(self.base.glob('.eu4merge-stage-*')))

    def test_source_mutation_after_plan_is_detected(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        plan = make_plan(Config(mods=(a,), output=self.base/'output'))
        put(a, 'events/a.txt', event('a.2'))
        with self.assertRaisesRegex(BuildError, 'Source changed'): write_output(plan)
        self.assertFalse((self.base/'output').exists())

    def test_commit_rollback_on_rename_failure(self):
        output = self.base/'old';output.mkdir();put(output, 'x', 'old')
        stage = self.base/'stage';stage.mkdir();put(stage, 'x', 'new')
        original = Path.rename
        def fail_stage(path, target):
            if path == stage: raise PermissionError('locked')
            return original(path, target)
        with patch.object(Path, 'rename', fail_stage):
            with self.assertRaises(BuildError): _commit(stage, output)
        self.assertEqual((output/'x').read_text(), 'old')
        self.assertFalse((self.base/'old.eu4merge-backup').exists())

    def test_launcher_descriptor_and_dependencies(self):
        a = self.mod('A', {'events/a.txt': event('a.1')})
        launcher = put(self.base, 'a.mod', f'name="Launcher A" path="{a.as_posix()}"')
        b = self.mod('B', {'events/b.txt': event('b.1')}, 'name="B" dependencies={"Launcher A"}')
        plan = self.run_merge(launcher, b)
        self.assertEqual(plan.mods[0].name, 'Launcher A')
        self.assertNotIn('dependencies', self.text('descriptor.mod'))

    def test_unsafe_paths(self):
        for path in ('../outside', '/absolute', 'C:/drive', 'a/../b', 'a//b'):
            with self.subTest(path=path), self.assertRaises(BuildError): safe_relative(path)

    def test_case_only_duplicate_inside_one_mod_is_not_silently_discarded(self):
        a = self.mod('A', {'gfx/X.dds': b'A', 'gfx/x.dds': b'B'})
        if len(list((a/'gfx').iterdir())) == 1: self.skipTest('case-insensitive filesystem')
        with self.assertRaises(BuildError): self.run_merge(a)

    def test_cli_and_config_immutability(self):
        a = self.mod('A', {'events/a.txt': event('a.1', 'A')})
        b = self.mod('B', {'events/a.txt': event('a.1', 'B')})
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(a), str(b), '-o', str(self.base/'output'), '--name', 'Custom']), 0)
        self.assertIn('name = "Custom"', self.text('descriptor.mod'))
        config = Config(mods=(a,), output=self.base/'other')
        with self.assertRaises(dataclasses.FrozenInstanceError): config.mode = 'check'

    def test_archive_descriptors_require_unpacking_even_for_directory_input(self):
        a = self.mod('A', {}, 'name="A" archive="content.zip"')
        with self.assertRaisesRegex(BuildError, 'unpack archive'):
            self.run_merge(a)

    def test_invalid_policy_output_is_rejected_before_writing(self):
        class BrokenPolicy:
            def resolve(self, identity, candidates):
                winner = max(candidates, key=lambda d: d.rank)
                return Selection(winner, (winner,), 'invalid-fixture', 'country_event={')
        a = self.mod('A', {'events/a.txt': event('a.1')})
        with self.assertRaisesRegex(BuildError, 'Invalid generated structure'):
            merge(Config(mods=(a,), output=self.base/'output'), BrokenPolicy())
        self.assertFalse((self.base/'output').exists())

    def test_batch_policy_gets_the_full_index_once_before_resolution(self):
        class PreparedPolicy:
            calls = 0
            ready = False
            def prepare(self, context):
                self.calls += 1
                self.ready = True
                self.identities = set(context.definitions)
                with self_test.assertRaises(TypeError):
                    context.definitions[Identity('event', 'new')] = ()
            def resolve(self, identity, candidates):
                self_test.assertTrue(self.ready)
                winner = max(candidates, key=lambda d: d.rank)
                return Selection(winner, (winner,))
        self_test = self
        policy = PreparedPolicy()
        a = self.mod('A', {'events/a.txt': event('a.1')})
        b = self.mod('B', {'events/b.txt': event('a.2')})
        merge(Config(mods=(a,b), output=self.base/'output'), policy)
        self.assertEqual(policy.calls, 1)
        self.assertEqual(policy.identities, {Identity('event','a.1'), Identity('event','a.2')})

    def test_policy_can_be_replaced_without_changing_renderer(self):
        class FirstPolicy:
            def resolve(self, identity, candidates):
                winner = min(candidates, key=lambda d: d.rank)
                return Selection(winner, (winner,), 'test-first')
        a = self.mod('A', {'events/a.txt': event('a.1', 'A')})
        b = self.mod('B', {'events/a.txt': event('a.1', 'B')})
        merge(Config(mods=(a,b), output=self.base/'output'), FirstPolicy())
        self.assertIn('title="A"', self.text('events/a.txt'))


class ParserTests(unittest.TestCase):
    def test_order_duplicates_unicode_arrays_and_spans(self):
        text = '# hi\na={x=1 x=2 name="café 日本" values={1 2 3} {b=yes}}'
        result = parse(text)
        entry = result.root.entries[0]
        self.assertEqual(result.text[entry.start:entry.end], text[text.index('a='):])
        self.assertEqual([e.key.text for e in entry.value.entries[:2]], ['x','x'])
        self.assertEqual(entry.value.scalar('name'), 'café 日本')

    def test_5000_level_nesting(self):
        parse('a={' * 5000 + 'x=1' + '}' * 5000)

    def test_multiline_strings_quotes_and_optional_markers(self):
        result = parse('f={[[!amount] text="line1\nline2 \\"name\\"" ]}')
        self.assertEqual(result.root.entries[0].key.text, 'f')

    def test_errors_and_fingerprints(self):
        for text in ('x={', 'x=}', '}'):
            with self.subTest(text=text), self.assertRaises(ParseError): parse(text)
        a,b = parse('a={x=1}'),parse('a={ # hi\n x = 1 }')
        self.assertEqual(a.fingerprint(a.root.entries[0]), b.fingerprint(b.root.entries[0]))


if __name__ == '__main__':
    unittest.main(verbosity=2)
