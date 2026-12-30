"""Linked ordinary solid replaces precisely one editable shared Form Box body."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.form_box import native_form_box_volume
from UI.model.form_box_solid_output import FORM_BOX_SOLID_ARCHIVE, FORM_BOX_SOLID_KIND, _native_record
from UI.model.form_shared_box import SHARED_BOX_ARCHIVE, transform_shared_box_cage
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_box_solid_output import scene


def conversion(form, parameters=None):
    return Feature.create('Завершить форму как тело', FORM_BOX_SOLID_KIND,
                          {'body_id': f'body:{form.id}'} if parameters is None else parameters,
                          form.id)


class FormBoxSolidTimelineTest(TestCase):
    def assert_replacement(self, graph, form, finish):
        self.assertEqual(graph.body_names[finish.id], graph.body_names[form.id])
        before_stock, before_form = graph.results[form.id].solids()
        after_stock, after_form = graph.results[finish.id].solids()
        self.assertTrue(after_stock.is_same(before_stock))
        self.assertFalse(after_form.wrapped.IsPartner(before_form.wrapped))
        self.assertEqual(_native_record(before_form), _native_record(after_form))
        return after_form

    def test_exact_replacement_and_ordinary_move_of_same_body_only(self):
        graph, _, form = scene()
        metal = {'name': 'Медь', 'density_kg_m3': 8960., 'base_color': '#C8754A'}
        graph = graph.edit_body_material([1], metal)
        original_material = graph.body_material(1)
        self.assertEqual(original_material, {**metal, "base_color": metal["base_color"].lower()})
        step = conversion(form)
        self.assertEqual(feature_dependencies(step), {form.id})
        move = Feature.create('Сдвиг обычного тела', 'move', {
            'translation': [4., -3., 2.], 'body_targets': [f'body:{form.id}']}, step.id)
        graph = graph.inserting(len(graph.features), [step, move])
        after_form = self.assert_replacement(graph, form, step)
        stock, moved = graph.latest_solid.solids()
        self.assertEqual(graph.latest_solid_id, move.id)
        self.assertEqual(graph.body_names[move.id], graph.body_names[step.id])
        self.assertEqual(graph.body_material(1), original_material)
        self.assertIsNone(graph.body_material(0))
        self.assertLess((stock.center() - graph.results[form.id].solids()[0].center()).length, 1.e-9)
        self.assertLess((moved.center() - after_form.center() - cad.Vector(4., -3., 2.)).length, 1.e-7)
        self.assertAlmostEqual(native_form_box_volume(moved), native_form_box_volume(after_form), places=7)

    def test_source_edit_replays_and_archive_restores_authored_and_ordinary_bodies(self):
        graph, _, form = scene()
        step = conversion(form)
        graph = graph.inserting(len(graph.features), [step])
        before = _native_record(self.assert_replacement(graph, form, step))
        changed = transform_shared_box_cage(form.parameters, 5, 0, 0, 'vertex',
                                           translation=(.2, .1, .2), rotation_axis='z', degrees=0., factor=1.)
        graph.edit(form.id, parameters=changed)
        exact = _native_record(self.assert_replacement(graph, form, step))
        self.assertNotEqual(before, exact)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Готовая форма.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(snapshot) as zipped:
                content = {name: zipped.read(name) for name in zipped.namelist()}
            meta = json.loads(content['manifest.json'])
            self.assertEqual(meta['version'], FORM_BOX_SOLID_ARCHIVE)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(loaded.latest_solid_id, step.id)
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(_native_record(self.assert_replacement(loaded, form, step)), exact)
            for version, reason in ((FORM_BOX_SOLID_ARCHIVE - 1, 'archive data'),
                                    (SHARED_BOX_ARCHIVE, 'Form archive data')):
                with self.subTest(version=version):
                    content['manifest.json'] = json.dumps({**meta, 'version': version})
                    lowered = Path(work) / f'Старый формат {version}.fcad'
                    with ZipFile(lowered, 'w') as archive:
                        for name, data in content.items():
                            archive.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, reason):
                        load_snapshot(lowered, include_feature_graph=True)

    def test_suppressed_form_blocks_conversion_and_move_without_replacing_prior_stock(self):
        graph, stock, form = scene()
        step = conversion(form)
        move = Feature.create('Сдвиг', 'move', {'translation': [4., 0., 0.]}, step.id)
        graph = graph.inserting(len(graph.features), [step, move])
        graph.edit(form.id, suppressed=True)
        self.assertEqual(graph.latest_solid_id, stock.id)
        self.assertIn(step.id, graph.blocked)
        self.assertIn(move.id, graph.blocked)
        self.assertNotIn(step.id, graph.results)
        self.assertNotIn(move.id, graph.results)
        graph.edit(form.id, suppressed=False)
        self.assertEqual(graph.latest_solid_id, move.id)
        self.assert_replacement(graph, form, step)

    def test_wrong_slot_intervening_solid_and_extra_recipe_refused_transactionally(self):
        graph, stock, form = scene()
        before = graph.to_data()
        for args, message in (
            ({'body_id': graph.body_names[stock.id][0]}, 'earlier stock'),
            ({'body_id': f'body:{form.id}', 'brep': 'embedded'}, 'only its original body identity'),
            ({}, 'only its original body identity'),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(RebuildError, message):
                graph.inserting(len(graph.features), [conversion(form, args)])
            self.assertEqual(graph.to_data(), before)
        moved = Feature.create('Сдвиг до преобразования', 'move', {'translation': [1., 0., 0.]}, form.id)
        with self.assertRaisesRegex(RebuildError, 'active stock'):
            graph.inserting(len(graph.features), [moved, conversion(form)])
        self.assertEqual(graph.to_data(), before)
