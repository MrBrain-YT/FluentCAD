"""Repair only a live planar ray's direction, including grouped independent points."""
from unittest import TestCase

from PySide6 import QtWidgets

import test_cylindrical_point_projection_panel as controls
from UI.main.sketch_projection_direction_repair import SketchProjectionDirectionRepair
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost
from UI.model.sketch_lost_projections import (
    can_repair_projection_directions, lost_projections, repair_projection_directions,
)
from UI.model.sketch_planar_point_projection import PLANAR_POINT_GEOMETRY_VECTOR, PLANAR_POINT_VECTOR
from UI.model.sketch_projection_direction import make_projection_direction
from test_planar_point_geometry_guide import design, guide_ref, project
from test_sketch_planar_datum_projection import point_params


def broken():
    graph, support, source, receiver, datum, old = design()
    graph.edit(datum.id, parameters=point_params(2., 5.))
    candidate = Feature.create('Запасная направляющая', 'move', {
        'translation': [16., 5., 2.], 'rotation': [15., 0., 0.],
    }, old.input_id)
    axis = Feature.create('Отдельная строительная плоскость', 'datum_plane', {})
    at = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(at, [candidate, axis])
    reference, _ = guide_ref(graph, old, 'model_face')
    entries = [project(graph, item, support, reference)[0] for item in (datum, source)]
    graph.edit(receiver.id, parameters={'entities': [], 'links': entries})
    before = graph.to_data()
    before['features'] = [step for step in before['features'] if step['id'] != old.id]
    return FeatureGraph.from_data(before), receiver, datum, support, candidate, axis, entries


class PlanarGeometryDirectionRepairTest(TestCase):
    def test_two_distinct_points_retain_source_support_kind_and_ids_in_each_variant(self):
        graph, receiver, _, _, candidate, _, entries = broken()
        old_state = graph.to_data()
        selected = tuple(link['id'] for link in entries)
        self.assertTrue(can_repair_projection_directions(lost_projections(graph, receiver.id)))
        replacement, _ = guide_ref(graph, candidate, 'model_face')
        self.assertNotEqual(replacement, entries[0]['direction_reference'])
        for new_ref in (None, replacement):
            with self.subTest(fixed=new_ref is None):
                repaired, previews = repair_projection_directions(graph, receiver.id, selected, new_ref)
                self.assertEqual(tuple(identifier for identifier, _ in previews), selected)
                self.assertFalse(lost_projections(repaired, receiver.id))
                saved = repaired.feature_step(receiver.id).parameters['links']
                for link, original in zip(saved, entries, strict=True):
                    self.assertEqual(link.get('direction_reference'), new_ref)
                    self.assertEqual(link['direction_mode'], PLANAR_POINT_VECTOR if new_ref is None
                                     else PLANAR_POINT_GEOMETRY_VECTOR)
                    for key in ('source_id', 'target_face', 'id', 'point_name', 'kind'):
                        self.assertEqual(link.get(key), original.get(key))
                old = graph.results[receiver.id].linked_points
                current = repaired.results[receiver.id].linked_points
                offsets = tuple((a-b).length for a, b in zip(old, current, strict=True))
                if new_ref is None:
                    self.assertTrue(all(delta < 2.e-8 for delta in offsets))
                else:
                    self.assertTrue(all(delta > .9 for delta in offsets))
                self.assertEqual(graph.to_data(), old_state)

    def test_refuses_an_axis_or_reversed_guide_and_hides_repair_when_source_is_also_absent(self):
        graph, receiver, datum, _, guide, axis, entries = broken()
        selected = tuple(link['id'] for link in entries)
        old = graph.to_data()
        ref, _ = guide_ref(graph, guide, 'model_face')
        with self.assertRaisesRegex(ValueError, 'straight segment'):
            repair_projection_directions(graph, receiver.id, selected, make_projection_direction(axis.id, 'z', True))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'forward projection ray'):
            repair_projection_directions(graph, receiver.id, selected, {**ref, 'sense': -ref['sense']})
        self.assertEqual(graph.to_data(), old)
        old['features'] = [step for step in old['features'] if step['id'] != datum.id]
        absent = FeatureGraph.from_data(old)
        rows = {row.identifier: row for row in lost_projections(absent, receiver.id)}
        self.assertIsNone(rows[entries[0]['id']].missing_direction)
        self.assertIsNotNone(rows[entries[1]['id']].missing_direction)
        self.assertFalse(can_repair_projection_directions(tuple(rows.values())))

    def test_russian_panel_compares_saved_points_with_fixed_or_live_repair_without_saving(self):
        graph, receiver, _, _, guide, axis, entries = broken()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = manager.history_edit_graph.to_data()
        selected = tuple(link['id'] for link in entries)
        dialog = SketchProjectionDirectionRepair(
            manager, manager.history_edit_graph, receiver.id, selected, owner.window, owner.shell_language.text)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.clear_preview)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertEqual(dialog.source.feature.findData(axis.id), -1)
        self.assertEqual(len(dialog.initial), 2)
        dialog.fixed_vector.setChecked(True)
        self.assertTrue(dialog.apply_button.isEnabled(), dialog.note.text())
        self.assertEqual(len(dialog.actors), 2)
        self.assertIsNone(dialog.candidate.feature_step(receiver.id).parameters['links'][0].get('direction_reference'))
        dialog.fixed_vector.setChecked(False)
        dialog.source.feature.setCurrentIndex(dialog.source.feature.findData(guide.id))
        reference, slot = guide_ref(graph, guide, 'model_face')
        dialog.source.axis.setCurrentIndex(next(row for row in range(dialog.source.axis.count())
                                                if tuple(dialog.source.axis.itemData(row)) == ('model_face', slot)))
        dialog.source.reverse.setChecked(reference['sense'] < 0)
        self.assertTrue(dialog.apply_button.isEnabled(), dialog.note.text())
        self.assertIn('бирюзовым', dialog.note.text())
        self.assertEqual(len(dialog.initial), 2)
        self.assertEqual(len(dialog.actors), 2)
        dialog.apply_button.click()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.candidate.feature_step(receiver.id).parameters['links'][0]['direction_reference'],
                         reference)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
