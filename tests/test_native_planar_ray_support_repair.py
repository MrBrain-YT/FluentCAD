"""Replace only a lost mixed-trim planar support without guessing a new ray."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad

import test_cylindrical_point_projection_panel as controls
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost
from UI.model.sketch_lost_projections import (
    lost_projections, relink_lost_projection, reviewed_ray_support_replacement,
)
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide
from test_planar_native_ray import capsule
from test_planar_native_ray_links import design, project, support_args
from test_planar_point_geometry_guide import guide_ref
from test_sketch_planar_datum_projection import point_params


def lost_design():
    graph, source, receiver, datum, guide, target, _ = design()

    def body(title, face, height):
        shape = cad.Solid.extrude(face, (0., 0., -2.)).moved(cad.Pos(0., 0., height))
        return Feature.create(title, 'frozen_body', {'brep': encode_body(shape)})

    good = body('Тот же тип контура и отверстия', capsule((-.5, 0.)), 1.)
    wrong = body('Нет отверстия', capsule(), 1.)
    later = body('Грань после эскиза', capsule((-.5, 0.)), 1.)
    now = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(now, [good, wrong])
    graph = graph.inserting(len(graph.features), [later])
    guide_reference, _ = guide_ref(graph, guide, 'model_face')
    link, _ = project(graph, datum, target, PointRayGeometryGuide(guide_reference, graph.results, graph.body_names))
    graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
    missing = graph.to_data()
    missing['features'] = [item for item in missing['features'] if item['id'] != target.id]
    return FeatureGraph.from_data(missing), receiver, datum, source, guide, good, wrong, later, link


class NativePlanarRaySupportRepairTest(TestCase):
    def test_lost_trim_can_only_replace_the_face_and_keep_source_and_direction(self):
        graph, receiver, datum, other_source, _, good, wrong, later, link = lost_design()
        before = graph.to_data()
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_relink)
        self.assertFalse(row.can_group_relink)
        self.assertIsNone(row.missing_direction)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'changed.*trim topology'):
            reviewed_ray_support_replacement(graph, receiver.id, link['id'], wrong.id, support_args(graph, wrong)[2])
        with self.assertRaisesRegex(ValueError, 'before the receiving sketch'):
            reviewed_ray_support_replacement(graph, receiver.id, link['id'], later.id, support_args(graph, later)[2])
        proposed, proof = reviewed_ray_support_replacement(graph, receiver.id, link['id'], good.id,
                                                           support_args(graph, good)[2])
        self.assertEqual({key for key in proposed if proposed[key] != link[key]}, {'target_face'})
        self.assertLess((proof.points[0] - cad.Vector(4., 0., 1.)).length, 2.e-8)
        forged = {**proposed, 'source_id': other_source.id, 'kind': 'sketch_point', 'point_name': 'alternate'}
        with self.assertRaisesRegex(ValueError, 'original projection type'):
            relink_lost_projection(graph, receiver.id, link['id'], forged, proof)
        swapped_datum = next(item for item in graph.features if item.kind == 'datum_point' and item.id != datum.id)
        with self.assertRaisesRegex(ValueError, 'original ray source'):
            relink_lost_projection(graph, receiver.id, link['id'], {**proposed, 'source_id': swapped_datum.id}, proof)
        candidate = relink_lost_projection(graph, receiver.id, link['id'], proposed, proof)
        saved, = candidate.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_reference'], link['direction_reference'])
        self.assertEqual(saved[PLANAR_NATIVE_RAY_REGION], link[PLANAR_NATIVE_RAY_REGION])
        self.assertEqual(saved['target_face']['feature_id'], good.id)
        self.assertFalse(lost_projections(candidate, receiver.id))
        self.assertEqual(graph.to_data(), before)

    def test_two_missing_dependencies_and_live_support_misses_do_not_offer_relink(self):
        graph, receiver, datum, _, guide, good, _, _, link = lost_design()
        base = graph.to_data()
        for lost_id in (datum.id, guide.id):
            with self.subTest(lost=lost_id):
                modified = deepcopy(base)
                modified['features'] = [item for item in modified['features'] if item['id'] != lost_id]
                two_missing = FeatureGraph.from_data(modified)
                row, = lost_projections(two_missing, receiver.id)
                self.assertFalse(row.can_relink)
                self.assertTrue(row.can_break)
        new, result = reviewed_ray_support_replacement(graph, receiver.id, link['id'], good.id,
                                                       support_args(graph, good)[2])
        repaired = relink_lost_projection(graph, receiver.id, link['id'], new, result)
        repaired.edit(datum.id, parameters=point_params(-.5, 0.))
        row, = lost_projections(repaired, receiver.id)
        self.assertFalse(row.can_relink)
        self.assertIsNotNone(row.missing_direction)
        self.assertIn('misses the material', row.issue)

    def test_russian_repair_panel_filters_geometric_candidates_and_locks_source(self):
        graph, receiver, datum, _, _, good, wrong, later, link = lost_design()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        before = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.source.currentData(), datum.id)
        self.assertFalse(panel.source.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertEqual(panel.target.findData(wrong.id), -1)
        self.assertEqual(panel.target.findData(later.id), -1)
        panel.target.setCurrentIndex(panel.target.findData(good.id))
        panel.face.setCurrentIndex(panel.face.findData(support_args(graph, good)[2]))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['source_id'], datum.id)
        self.assertEqual(saved['target_face']['feature_id'], good.id)
        self.assertEqual(saved['direction_reference'], link['direction_reference'])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
