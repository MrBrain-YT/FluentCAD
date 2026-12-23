"""Checked downstream uniform scales after linked sketch reprojection."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_reprojected_moves import ReprojectedScale, _scale_spec
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_downstream_move import append_move, reproject
from test_sketch_redefine_prism_review import projected_disks
from test_sketch_redefine_circular_stock_draft import stock_graph


def append_scale(graph, parent, args):
    step = Feature.create('Scale the reviewed stock', 'scale', args, parent.id)
    return graph.inserting(len(graph.features), [step]), step


class ReprojectedScaleTest(unittest.TestCase):
    def test_round_taper_moves_then_scales_about_fixed_world_center(self):
        graph, sketch, target, tool = stock_graph()
        graph.set_parameters({**graph.parameters, 'sizing': 1.25, 'pivotX': '4 mm'})
        graph, move = append_move(graph, tool, 'Move the tapered stock', (3., -2., 1.),
                                  rotation=[0., 0., 17.], pivot=[1., 0., 3.])
        graph, scale = append_scale(graph, move, {'factor': 'sizing', 'center': ['pivotX', -2., 1.]})
        original = graph.to_data()
        plan = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), original)
        self.assertIsInstance(plan.retained_moves[-1], ReprojectedScale)
        self.assertEqual(plan.retained_moves[-1].factor, 1.25)
        self.assertEqual(plan.retained_moves[-1].center, (4., -2., 1.))
        self.assertEqual(plan.graph.body_names[scale.id], plan.graph.body_names[tool.id])
        self.assertEqual(plan.graph.feature_step(scale.id), scale)
        placed = plan.graph.results[move.id].solids()[0]
        result = plan.graph.latest_solid.solids()[0]
        fixed = cad.Vector(4., -2., 1.)
        self.assertLess((result.center() - (fixed + (placed.center() - fixed) * 1.25)).length, 2.e-8)
        self.assertAlmostEqual(result.volume, placed.volume * 1.25 ** 3, places=7)
        self.assertEqual(len([f for f in result.faces() if f.geom_type == cad.GeomType.CONE]), 1)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Parametric scaled tapered stock.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'sizing': .85})
        result = reopened.latest_solid.solids()[0]
        self.assertAlmostEqual(result.volume, placed.volume * .85 ** 3, places=7)
        self.assertLess((result.center() - (fixed + (placed.center() - fixed) * .85)).length, 2.e-8)
        self.assertEqual(reopened.body_names[scale.id], graph.body_names[scale.id])

    def test_equal_legacy_axis_ratios_then_move_retain_two_bodies_and_bore(self):
        graph, sketch, target, tool = projected_disks({}, hole=True)
        graph, scale = append_scale(graph, tool, {'factors': [1.5, 1.5, 1.5], 'center': [0., 0., 2.]})
        graph, last = append_move(graph, scale, 'Translate both resized bodies', (0., 3., 1.))
        plan = reproject(graph, sketch, target)
        self.assertEqual(plan.retained_moves[0].targets, (None, None))
        self.assertEqual(plan.retained_moves[1].identifier, last.id)
        self.assertEqual(len(plan.graph.latest_solid.solids()), 2)
        unscaled = plan.resized_extrusions[0].new_volume
        self.assertAlmostEqual(plan.graph.latest_solid.volume, unscaled * 1.5 ** 3, places=7)
        plane = plan.graph.results[target.id]
        point_in_hole = plane.from_local_coords((-11., 0., 2.5))
        point_in_wall = plane.from_local_coords((-9., 0., 2.5))
        center, shift = cad.Vector(0., 0., 2.), cad.Vector(0., 3., 1.)
        ring = min(plan.graph.latest_solid.solids(), key=lambda solid: solid.center().X)
        self.assertFalse(ring.is_inside(center + (point_in_hole - center) * 1.5 + shift))
        self.assertTrue(ring.is_inside(center + (point_in_wall - center) * 1.5 + shift))

    def test_unbounded_and_almost_equal_nonuniform_scales_cannot_pass_review(self):
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, _ = append_scale(graph, tool, {'factors': [1.2, 1.3, 1.2]})
        before = graph.to_data()
        with self.assertRaises((ValueError, RuntimeError)):
            reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), before)
        ratios = (1., math.nextafter(1., 2.), 1.)
        self.assertEqual(_scale_spec({'factors': ratios}, {})[0], ratios)
        for factor in (0., -1., .0001, 2000.):
            with self.subTest(factor=factor), self.assertRaisesRegex(ValueError, 'factor between'):
                _scale_spec({'factor': factor}, {})

    def test_dialog_previews_scale_center_in_document_units(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, _ = append_scale(graph, tool, {'factor': 1.25, 'center': [25.4, -50.8, 0.]})
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, units='in')
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Scale the reviewed stock: uniform scale ×1.25, center +1, -2, +0 in, bodies: 1.',
                      dialog.review_label.text())
