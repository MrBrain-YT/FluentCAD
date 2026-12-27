"""Stationary weighted feet under rigid source placement and receiver edits."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_rational_bezier_point_links import design, normal_source, project
from test_rectangular_bezier_point_links import top_cap
from test_sketch_planar_datum_projection import point_params


class RedefineRationalBezierPointTest(TestCase):
    def assert_point(self, value, expected):
        self.assertLess((cad.Vector(value)-cad.Vector(expected)).length, 2.e-8)

    def test_rigid_target_placement_preserves_weighted_native_trim_and_recipe(self):
        graph, _, _, datum, _, receiver, _, trimmed, _, _ = design()
        moved = Feature.create('Перенос рациональной грани', 'move',
                               {'translation': [0., 0., 0.], 'rotation': [0., 0., 0.]}, trimmed.id)
        graph = graph.inserting(len(graph.features)-1, [moved])
        expected, source = normal_source((.19, .53), exterior=True)
        graph.edit(datum.id, parameters=point_params(*source))
        link, _ = project(graph, datum, moved, trimmed=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        shift = cad.Vector(3., -2., 4.)
        theta = math.radians(37.)
        def transform(point):
            return cad.Vector(math.cos(theta)*point.X-math.sin(theta)*point.Y,
                              math.sin(theta)*point.X+math.cos(theta)*point.Y, point.Z)+shift
        graph.edit(moved.id, parameters={'translation': list(shift), 'rotation': [0., 0., 37.]})
        graph.edit(datum.id, parameters=point_params(*transform(source)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], transform(expected))
        (saved,) = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face'], link['target_face'])
        self.assertEqual(saved['direction_mode'], link['direction_mode'])

    def test_two_weighted_feet_stay_in_world_and_only_the_local_pad_moves(self):
        graph, _, _, datum, spare, receiver, whole, trimmed, _, _ = design()
        translated = Feature.create('Параллельная опора', 'datum_plane', {'origin': [3., -4., 9.]})
        tilted = Feature.create('Наклонная опора', 'datum_plane', {
            'origin': [-2., 1., 3.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        })
        graph = graph.inserting(len(graph.features)-1, [translated, tilted])
        cut, query = normal_source((.19, .53), exterior=True)
        full, _ = normal_source((.56, .49))
        graph.edit(datum.id, parameters=point_params(*query))
        first, _ = project(graph, datum, trimmed, trimmed=True)
        second, _ = project(graph, spare, whole)
        graph.edit(receiver.id, parameters={
            'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .5}],
            'links': [first, second],
        })
        key = graph.results[receiver.id].profile_keys[0]
        pad = Feature.create('Выдавливание по локальному эскизу', 'extrude', {
            'profile_index': 0, 'profile_key': key, 'distance': 2.5, 'operation': 'new_body',
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [pad])
        baseline = graph.to_data()
        step_links = graph.feature_step(receiver.id).parameters['links']
        choices = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({translated.id, tilted.id} <= choices)
        for plane in (translated, tilted):
            with self.subTest(plane=plane.name):
                result = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                self.assertEqual(result.fixed_bezier_projection_points, (first['id'], second['id']))
                self.assertEqual(result.fixed_live_points, (first['id'], second['id']))
                self.assertFalse(result.reprojected_links)
                p, q = result.graph.results[receiver.id].linked_points
                self.assert_point(p, cut)
                self.assert_point(q, full)
                self.assertEqual(result.graph.feature_step(receiver.id).parameters['links'], step_links)
                target = result.graph.results[plane.id]
                self.assert_point(result.graph.results[pad.id].center(), target.from_local_coords((2.,2.))+1.25*target.z_dir)
                self.assertAlmostEqual(result.graph.results[pad.id].volume, math.pi*.5**2*2.5, places=8)
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as directory:
            path = Path(directory)/'Рациональные грани и наклонная опора.fcad'
            save_snapshot(path, result.graph.latest_solid, [], [], feature_graph=result.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), result.graph.to_data())

        reopened.edit(datum.id, parameters=point_params(4., 5., 700.))
        self.assertTrue(lost_projections(reopened, receiver.id))
        lost = reopened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live Bézier-face point projection'):
            redefine_sketch_plane(reopened, receiver.id, translated.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(reopened.to_data(), lost)

    def test_russian_repair_filters_polynomial_and_full_weighted_supports_out_of_trimmed_recipe(self):
        graph, old, _, datum, spare, receiver, full, trimmed, alternate, _ = design()
        link, _ = project(graph, datum, trimmed, trimmed=True)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(4., 5., 700.))
        baseline = graph.to_data()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.target.findData(old.id), -1)
        self.assertEqual(panel.target.findData(full.id), -1)
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, trimmed.id, top_cap(graph, trimmed))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('единственную ближайшую точку', panel.message.text())
        controls.CylindricalPointPanelTest.choose(self, panel, spare.id, DATUM_PICK_ITEM, alternate.id, top_cap(graph, alternate))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('Новая точка:', panel.message.text())
        self.assertIn('Обрезанная рациональная грань', panel.face.currentText())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        (saved,) = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'], saved['direction_mode']), (link['id'], link['direction_mode']))
        self.assertEqual(saved['target_face']['feature_id'], alternate.id)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], normal_source((.56,.49))[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
