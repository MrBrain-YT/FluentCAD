"""Nonuniform scaling is replayed only with a bounded exact planar certificate."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.sketch_redefine_plane import _overlap
from UI.model.sketch_reprojected_affine import planar_affine_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_downstream_move import reproject
from test_sketch_redefine_downstream_scale import append_scale
from test_sketch_redefine_pierced_draft import linked_pierced, rectangle_wire


def transformed(point, center, factor):
    return cad.Vector(*(c + (p - c) * f for p, c, f in zip(point, center, factor, strict=True)))


class ReprojectedAffineTest(unittest.TestCase):
    def test_exact_concave_stock_void_and_oblique_planar_side_survive_affine_map(self):
        plane = cad.Plane(origin=(2., 3., 5.), x_dir=(1., 0., 0.), z_dir=(0., 2., 3.))
        boundary = ((-4., -3.), (4., -3.), (4., 1.), (1., 1.), (1., 4.), (-4., 4.))
        outline = cad.Wire.make_polygon([plane.from_local_coords((*p, 0.)) for p in boundary], close=True)
        face = cad.Face(outline, [rectangle_wire(plane, -2., 0., 2., 2.)])
        stock = cad.Solid.extrude(face, plane.z_dir * 2.5)
        factors, anchor = (.8, 1.4, 1.7), (1., .5, -2.)
        exact = planar_affine_reference(stock, factors, anchor)
        self.assertAlmostEqual(exact.volume, stock.volume * math.prod(factors), places=8)
        self.assertLess((exact.center() - transformed(stock.center(), anchor, factors)).length, 2.e-8)
        self.assertEqual(len([f for f in exact.faces() if f.inner_wires()]), 2)
        for u, v, expected in ((-2., 0., False), (2., 2., False), (0., 0., True)):
            point = plane.from_local_coords((u, v, 1.2))
            self.assertEqual(exact.is_inside(transformed(point, anchor, factors)), expected)

    def test_real_scale_keeps_named_pierced_stock_and_editable_axis_expressions(self):
        graph, sketch, target, tool = linked_pierced(angle='0 deg')
        graph.set_parameters({**graph.parameters, 'squeeze': .75})
        center = (-2., .4, 1.)
        graph, scale = append_scale(graph, tool, {'factors': [1.25, 'squeeze', 1.5], 'center': list(center)})
        before = graph.to_data()
        review = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), before)
        stock = review.graph.results[tool.id].solids()[0]
        result = review.graph.latest_solid.solids()[0]
        factors = (1.25, .75, 1.5)
        self.assertEqual(review.retained_moves[0].factor, factors)
        self.assertEqual(review.graph.body_names[scale.id], review.graph.body_names[tool.id])
        self.assertLess((result.center() - transformed(stock.center(), center, factors)).length, 2.e-8)
        self.assertAlmostEqual(result.volume, stock.volume * math.prod(factors), places=7)
        exact = planar_affine_reference(stock, factors, center)
        self.assertAlmostEqual(_overlap(exact, result, 'volume'), exact.volume, places=7)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Affine pierced stock.fcad')
            save_snapshot(file, review.graph.latest_solid, [], [], feature_graph=review.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'squeeze': .9})
        self.assertAlmostEqual(reopened.latest_solid.volume, stock.volume * 1.25 * .9 * 1.5, places=7)
        self.assertEqual(reopened.body_names[scale.id], review.graph.body_names[scale.id])

    def test_curved_source_is_not_silently_faceted_or_flattened(self):
        cone = cad.Solid.make_cone(3., 2., 4.)
        with self.assertRaisesRegex(ValueError, 'straight-edged planar'):
            planar_affine_reference(cone, (1.2, 1.3, .9), (0., 0., 0.))

    def test_preview_reads_three_axis_ratios_not_uniform_label(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = linked_pierced(angle='0 deg')
        graph, _ = append_scale(graph, tool, {'factors': [.75, 1.25, 1.5], 'center': [25.4, 0., 0.]})
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, units='in')
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('scale X, Y, Z ×0.75, 1.25, 1.5, center +1, +0, +0 in, bodies: 1.',
                      dialog.review_label.text())
