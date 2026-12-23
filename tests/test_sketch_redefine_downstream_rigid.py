"""Checked downstream free move preserves native world rotations about a pivot."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import _overlap
from UI.model.sketch_reprojected_moves import _verify_placement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_downstream_move import append_move, reproject
from test_sketch_redefine_prism_review import projected_disks
from test_sketch_redefine_circular_stock_draft import stock_graph


class DownstreamRigidPlacementTest(unittest.TestCase):
    def test_intrinsic_rotation_keeps_order_pivot_translation_and_later_tilted_extrude(self):
        graph, sketch, target, tool = stock_graph()
        shift, pivot = (2., -4., 1.), (1., 3., -2.)
        graph, last = append_move(graph, tool, 'Position round stock', shift,
                                  rotation=[90., 90., 90.], pivot=list(pivot))
        original = graph.to_data()
        plan = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), original)
        move, = plan.retained_moves
        self.assertEqual(move.rotation, (90., 90., 90.))
        self.assertEqual(move.pivot, pivot)
        self.assertEqual(move.translation, shift)
        self.assertEqual(plan.graph.body_names[last.id], graph.body_names[last.id])
        for reference in (graph, plan.graph):
            stock = reference.results[tool.id].solids()[0]
            moved = reference.results[last.id].solids()[0]
            x, y, z = tuple(stock.center() - cad.Vector(*pivot))
            expected = cad.Vector(z, -y, x) + cad.Vector(*shift) + cad.Vector(*pivot)
            self.assertLess((moved.center() - expected).length, 2.e-8)
            self.assertAlmostEqual(moved.volume, stock.volume, places=7)

    def test_parameterized_rotation_only_and_named_body_survive_exact_archive(self):
        graph, sketch, target, tool = projected_disks({}, second=False, hole=True)
        graph.set_parameters({**graph.parameters, 'swing': '25 deg'})
        name, = graph.body_names[tool.id]
        pivot = (4., -2., 1.)
        step = Feature.create('Rotate reviewed ring', 'move', {
            'rotation': [0., 0., 'swing'], 'pivot': list(pivot), 'body_targets': [name],
        }, tool.id)
        graph = graph.inserting(len(graph.features), [step])
        plan = reproject(graph, sketch, target)
        self.assertEqual(plan.retained_moves[0].rotation, (0., 0., 25.))
        self.assertEqual(plan.retained_moves[0].translation, (0., 0., 0.))
        self.assertAlmostEqual(plan.graph.latest_solid.volume, plan.resized_extrusions[0].new_volume)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Parametric downstream rotation.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'swing': '90 deg'})
        stock, = reopened.results[tool.id].solids()
        result, = reopened.latest_solid.solids()
        x, y, z = tuple(stock.center() - cad.Vector(*pivot))
        expected = cad.Vector(-y, x, z) + cad.Vector(*pivot)
        self.assertLess((result.center() - expected).length, 2.e-8)
        self.assertEqual(reopened.body_names[step.id], (name,))
        self.assertAlmostEqual(result.volume, stock.volume)

    def test_same_centroid_and_volume_with_wrong_clocking_fails_full_solid_check(self):
        stock = cad.Solid.make_box(2., 4., 7.).translate((-1., -2., -3.5))
        self.assertLess(stock.center().length, 1.e-9)
        motion = ((0., 0., 0.), (0., 0., 90.), (0., 0., 0.))
        self.assertEqual(len(stock.faces()), 6)
        with self.assertRaisesRegex(ValueError, 'not the exact placement'):
            _verify_placement((('body:stock',), (stock,), (stock,), motion, (0,)), _overlap)

    def test_dialog_exposes_parameter_angles_and_pivot_in_document_units(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, _ = append_move(graph, tool, 'Combined placement', (25.4, 0., 0.),
                               rotation=[18., -30., 0.], pivot=[50.8, 25.4, 0.])
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, units='in')
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Combined placement: world translation +1, +0, +0 in, bodies: 1.', dialog.review_label.text())
        self.assertIn('Rotation X, Y, Z: +18°, -30°, +0°; pivot +2, +1, +0 in.', dialog.review_label.text())
