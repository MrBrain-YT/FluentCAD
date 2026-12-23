"""Reprojection retains Move along an independent construction frame or axis."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.referenced_move import REFERENCED_MOVE
from UI.model.sketch_reprojected_moves import ReprojectedSupportMove
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME
from test_sketch_redefine_circular_stock_draft import stock_graph
from test_sketch_redefine_downstream_move import reproject
from test_sketch_redefine_prism_review import projected_disks


def supports(graph):
    graph.set_parameters({**graph.parameters, 'heading': '90 deg', 'travel': '4 mm', 'swing': '30 deg'})
    frame = Feature.create('Fixture UCS', 'datum_plane', {
        'method': USER_FRAME, 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]}],
        'angles': [0., 0., 'heading'], 'offsets': [3., 4., 5.],
    })
    axis = Feature.create('Fixture X axis', 'datum_axis', {
        'method': FRAME_AXIS, 'axis': 'X', 'references': [{'kind': 'plane', 'feature_id': frame.id}],
    })
    return graph.inserting(len(graph.features), [frame, axis]), frame, axis


def add_move(graph, stock, recipe):
    target, = graph.body_names[stock.id]
    step = Feature.create('Move in fixture', 'move', {REFERENCED_MOVE: recipe, 'body_targets': [target],
                                                      'copy': False}, stock.id)
    return graph.inserting(len(graph.features), [step]), step


class ReprojectedSupportMoveTest(unittest.TestCase):
    def test_named_frame_translation_and_oblique_stock_continue_in_same_typed_frame(self):
        graph, sketch, target, tool = stock_graph()
        graph, frame, _ = supports(graph)
        graph, moved = add_move(graph, tool, {'mode': 'translate', 'frame': frame.id, 'values': ['travel', 2., 1.]})
        before = graph.to_data()
        plan = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), before)
        step, = plan.retained_moves
        self.assertIsInstance(step, ReprojectedSupportMove)
        self.assertEqual(step.motion.support, frame.name)
        self.assertEqual(step.motion.components, (4., 2., 1.))
        solid = plan.graph.results[tool.id].solids()[0]
        self.assertLess((plan.graph.latest_solid.center() - solid.center() - cad.Vector(-2., 4., 1.)).length, 2.e-8)
        self.assertEqual(plan.graph.body_names[moved.id], graph.body_names[tool.id])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Independent downstream frame.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'heading': '0 deg', 'travel': '5 mm'})
        shift = reopened.latest_solid.center() - reopened.results[tool.id].center()
        self.assertLess((shift - cad.Vector(5., 2., 1.)).length, 2.e-8)

    def test_reversed_oblique_datum_axis_uses_unchanged_origin_and_direct_angle(self):
        graph, sketch, target, tool = projected_disks({}, second=False, hole=True)
        graph, _, axis = supports(graph)
        graph, moved = add_move(graph, tool, {'mode': 'axis', 'axis': {'kind': 'datum', 'source': axis.id},
                                            'angle': 'swing', 'reverse': True})
        plan = reproject(graph, sketch, target)
        spec = plan.retained_moves[0].motion
        self.assertEqual(spec.angle, -30.)
        self.assertEqual(spec.support, axis.name)
        actual_axis = plan.graph.results[axis.id]
        anchor = actual_axis.position
        direction = actual_axis.direction
        p = plan.graph.results[tool.id].center() - anchor
        theta = math.radians(-30.)
        expected = anchor + p * math.cos(theta) + direction.cross(p) * math.sin(theta) + (
            direction * p.dot(direction) * (1. - math.cos(theta)))
        self.assertLess((plan.graph.results[moved.id].center() - expected).length, 2.e-8)
        self.assertAlmostEqual(plan.graph.results[moved.id].volume, plan.graph.results[tool.id].volume)

    def test_frame_axis_and_world_axis_can_be_used_in_one_existing_chain(self):
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, frame, _ = supports(graph)
        graph, first = add_move(graph, tool, {'mode': 'axis', 'axis': {'kind': 'frame', 'source': frame.id, 'axis': 'Y'},
                                            'angle': 19., 'reverse': False})
        graph, last = add_move(graph, first, {'mode': 'axis', 'axis': {'kind': 'world', 'axis': 'Z'},
                                            'angle': 90., 'reverse': False})
        plan = reproject(graph, sketch, target)
        self.assertEqual(tuple(move.motion.support for move in plan.retained_moves), ('Fixture UCS / Y', 'Z'))
        p = plan.graph.results[first.id].center()
        self.assertLess((plan.graph.results[last.id].center() - cad.Vector(-p.Y, p.X, p.Z)).length, 2.e-8)

    def test_component_or_geometry_dependent_placements_are_not_given_fixed_support_proof(self):
        from UI.model.sketch_reprojected_move_support import construction_move_dependencies
        for recipe in ({'mode': 'translate', 'frame': {'component': 'component'}, 'values': [1., 0., 0.]},
                       {'mode': 'axis', 'axis': {'kind': 'cylinder', 'reference': {}}, 'angle': 30., 'reverse': False},
                       {'mode': 'position', 'frame': 'frame', 'values': [1., 0., 0.], 'origin': {'kind': 'vertex'}}):
            with self.subTest(recipe=recipe):
                self.assertIsNone(construction_move_dependencies(recipe))

    def test_dialog_labels_constructed_axis_and_signed_angle(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, _, axis = supports(graph)
        graph, _ = add_move(graph, tool, {'mode': 'axis', 'axis': {'kind': 'datum', 'source': axis.id},
                                        'angle': 'swing', 'reverse': True})
        dialog = SketchRedefinePlaneDialog(graph, sketch.id)
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Move in fixture: rotation about Fixture X axis, -30°, bodies: 1.', dialog.review_label.text())
