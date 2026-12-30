"""The editable closed cage and ordinary solid are one checked transaction."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.direct_document_mode import enter_direct_document
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.form_box import FORM_BOX_KIND
from UI.model.form_box_solid_output import (
    FORM_BOX_SOLID_ARCHIVE, FORM_BOX_SOLID_KIND, _native_record,
    editable_form_box_stock_slot, editable_source_of_finished_form, finish_new_shared_form,
)
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE, shared_box_arguments, transform_shared_box_cage,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_box_solid_output import scene
from test_sheet_base_flange import archive_version


def assert_finished_form(case, graph):
    """Check user-visible output and return the deliberately retained source."""
    source, result = graph.features[-2:]
    case.assertEqual(source.kind, FORM_BOX_KIND)
    case.assertEqual(result.kind, FORM_BOX_SOLID_KIND)
    case.assertEqual(result.input_id, source.id)
    case.assertEqual(graph.latest_solid_id, result.id)
    case.assertEqual(graph.body_names[result.id], graph.body_names[source.id])
    case.assertEqual(result.parameters, {'body_id': f'body:{source.id}'})
    case.assertEqual(len(graph.results[result.id].solids()), len(graph.results[source.id].solids()))
    return source


def inputs():
    graph, stock, form = scene()
    prefix = FeatureGraph([stock])
    return prefix, stock, form


class SharedFormAtomicFinishTest(TestCase):
    def assert_bound(self, graph, stock, form, output):
        self.assertEqual(graph.latest_solid_id, output.id)
        self.assertEqual(output.kind, FORM_BOX_SOLID_KIND)
        self.assertEqual(output.input_id, form.id)
        original_stock, original = graph.results[form.id].solids()
        final_stock, final = graph.latest_solid.solids()
        self.assertEqual(graph.body_names[output.id], (*graph.body_names[stock.id], f'body:{form.id}'))
        self.assertTrue(final_stock.is_same(original_stock))
        self.assertFalse(final.wrapped.IsPartner(original.wrapped))
        self.assertEqual(_native_record(final), _native_record(original))
        self.assertEqual(editable_form_box_stock_slot(graph, form.id, graph.latest_solid), 1)
        return final

    def test_candidate_atomically_builds_two_nodes_preserving_prior_stock_and_appearance(self):
        prefix, stock, form = inputs()
        metal = {'name': 'Медь', 'density_kg_m3': 8960., 'base_color': '#c8754a'}
        prefix = prefix.edit_body_material([0], metal)
        initial = prefix.to_data()
        self.assertEqual(tuple(step.id for step in prefix.features), (stock.id,))
        proposed = finish_new_shared_form(prefix, form, result_name='Завершённая форма')
        self.assertEqual(tuple(step.id for step in proposed.features[:2]), (stock.id, form.id))
        self.assertTrue(proposed.results[stock.id].is_same(prefix.latest_solid))
        self.assertEqual(proposed.body_material(0), metal)
        output = proposed.features[-1]
        self.assert_bound(proposed, stock, form, output)
        self.assertEqual(prefix.to_data(), initial)
        self.assertNotIn(form.id, prefix.results)
        self.assertNotIn(output.id, prefix.results)

    def test_edit_later_replays_same_conversion_in_place_and_reopens_in_editor(self):
        prefix, stock, form = inputs()
        graph = finish_new_shared_form(prefix, form, result_name='Обычное тело')
        output = graph.features[-1]
        before = _native_record(self.assert_bound(graph, stock, form, output))
        edited = transform_shared_box_cage(form.parameters, 5, 0, 0, 'vertex',
                                          translation=(.2, 0., .3), rotation_axis='z', degrees=0., factor=1.)
        candidate = graph.replacing(replace(form, parameters=edited))
        self.assertEqual(len(candidate.features), 3)
        self.assertEqual(candidate.feature_step(output.id), output)
        final = self.assert_bound(candidate, stock, form, output)
        self.assertNotEqual(_native_record(final), before)
        with TemporaryDirectory() as work:
            snapshot = Path(work) / 'Готовая форма.fcad'
            save_snapshot(snapshot, candidate.latest_solid, [], [], feature_graph=candidate)
            self.assertEqual(archive_version(snapshot), FORM_BOX_SOLID_ARCHIVE)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), candidate.to_data())
        self.assertEqual(_native_record(self.assert_bound(loaded, stock, form, output)), _native_record(final))

    def test_saved_form_can_be_edited_until_someone_changes_its_exact_native_result(self):
        prefix, stock, form = inputs()
        graph = finish_new_shared_form(prefix, form, result_name='Обычное тело')
        output = graph.features[-1]
        unrelated = Feature.create('Перемещение только прежнего тела', 'move', {
            'translation': [4., 0., 0.], 'body_targets': [graph.body_names[stock.id][0]],
        }, output.id)
        updated = graph.inserting(len(graph.features), [unrelated])
        self.assertEqual(editable_form_box_stock_slot(updated, form.id, updated.latest_solid), 1)
        self.assertEqual(editable_source_of_finished_form(updated, output.id, updated.latest_solid), form.id)
        with self.assertRaisesRegex(ValueError, 'original editable form'):
            editable_source_of_finished_form(updated, form.id, updated.latest_solid)
        move = Feature.create('Перемещение самой формы', 'move', {
            'translation': [3., 0., 0.], 'body_targets': [f'body:{form.id}'],
        }, output.id)
        changed = graph.inserting(len(graph.features), [move])
        with self.assertRaisesRegex(ValueError, 'later operation'):
            editable_form_box_stock_slot(changed, form.id, changed.latest_solid)
        with self.assertRaisesRegex(ValueError, 'later operation'):
            editable_source_of_finished_form(changed, output.id, changed.latest_solid)
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            editable_form_box_stock_slot(graph, form.id, cad.Part(list(graph.latest_solid.solids())))

    def test_bad_fold_direct_document_or_repeated_finish_cannot_stage_partial_history(self):
        prefix, _, form = inputs()
        initial = prefix.to_data()
        folder = shared_box_arguments()
        folder[SHARED_VOLUME_CAGE][0] = [1000., 0., 0.]
        with self.assertRaises(RebuildError):
            finish_new_shared_form(prefix, replace(form, parameters=folder), result_name='Не должно сохраниться')
        self.assertEqual(prefix.to_data(), initial)
        direct = enter_direct_document(prefix)
        with self.assertRaisesRegex(ValueError, 'parametric stock'):
            finish_new_shared_form(direct, replace(form, input_id=direct.latest_solid_id), result_name='Обычное тело')
        existing = prefix.inserting(len(prefix.features), [form])
        with self.assertRaisesRegex(ValueError, 'new shared-cage'):
            finish_new_shared_form(existing, form, result_name='Повторное завершение')

    def test_no_prior_stock_still_produces_only_one_active_solid(self):
        graph = FeatureGraph()
        form = Feature.create('Первая форма', FORM_BOX_KIND, shared_box_arguments())
        result = finish_new_shared_form(graph, form, result_name='Первое тело')
        self.assertEqual(len(result.features), 2)
        self.assertEqual(len(result.latest_solid.solids()), 1)
        self.assertEqual(editable_form_box_stock_slot(result, form.id, result.latest_solid), 0)
