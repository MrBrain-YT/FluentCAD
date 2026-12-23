"""Independent-degree, exact higher-order polynomial Spatial Patch boundaries."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spatial_coons_patch import HIGH_ORDER_COONS_ARCHIVE, HIGH_ORDER_COONS_BOUNDARY, coons_spatial_patch
from UI.model.surface_body import BOUNDARY_PATCH_KIND, boundary_patch_references
from test_planar_spline_patch import bezier
from test_sheet_base_flange import archive_version


def controls(a, b, degree, lifts, *, height=0.):
    anchors = np.linspace(np.asarray(a), np.asarray(b), degree + 1)
    for index, displacement in enumerate(lifts, 1):
        anchors[index, 2] += displacement * height
    return tuple(map(tuple, anchors))


def high_wire(height=1.):
    a, b, c, d = (0., 0., 0.), (10., 0., 0.), (10., 8., .45*height), (0., 8., 0.)
    lower = bezier(controls(a, b, 6, (.1, -.4, 1., .3, -.1), height=height))
    upper_bezier = bezier(controls(c, d, 5, (.25, .4, -.2, .1), height=height))
    spline = GeomConvert.CurveToBSplineCurve_s(upper_bezier.geom_adaptor().Bezier())
    spline.InsertKnot(.32, 1, 1.e-10, False)
    spline.InsertKnot(.71, 2, 1.e-10, False)
    top = cad.Edge(BRepBuilderAPI_MakeEdge(spline).Edge())
    left = bezier(controls(d, a, 4, (.1, -.1, .4), height=height))
    return cad.Wire([lower, cad.Edge.make_line(b, c), top, left])


def high_stock():
    wire = high_wire(0.)
    base = convert_snapshot(cad.extrude(cad.Face(wire), amount=4.), [], [], [])
    top = max(base.latest_solid.faces(), key=lambda face: face.center().Z)
    indices = [i for i, edge in enumerate(base.latest_solid.edges())
               if any(edge.is_same(other) for other in top.edges())]
    return base, indices


class HighOrderCoonsPatchTest(unittest.TestCase):
    def assert_loci(self, sources, result):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.edges()), 4)
        self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
        for edge in sources:
            self.assertEqual(sum(all(candidate.distance_to(cad.Vertex(*edge.position_at(t))) < 1.e-7
                                     for t in (0., .03, .27, .43, .58, .77, 1.))
                                 for candidate in result.edges()), 1)

    def test_exact_quartic_and_sextic_directions_promote_the_distinct_opposite_knot_bases(self):
        sources = list(high_wire().edges())
        result = coons_spatial_patch(sources, higher_order=True).face
        self.assert_loci(sources, result)
        support = BRep_Tool.Surface_s(result.wrapped)
        self.assertEqual(sorted((support.UDegree(), support.VDegree())), [4, 6])
        knots = (tuple(support.UKnot(i) for i in range(1, support.NbUKnots() + 1))
                 if support.UDegree() == 6 else
                 tuple(support.VKnot(i) for i in range(1, support.NbVKnots() + 1)))
        self.assertEqual(len(knots), 4)
        np.testing.assert_allclose(sorted(min(k, 1.-k) for k in knots[1:-1]), [.29, .32], atol=1.e-10)
        for u in np.linspace(.04, .96, 7):
            for v in np.linspace(.04, .96, 7):
                p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                support.D1(float(u), float(v), p, du, dv)
                self.assertGreater(abs(du.Crossed(dv).Z()), 50.)

    def test_reordered_reversed_and_rigidly_placed_selection_has_same_native_patch_area(self):
        original = list(high_wire().edges())
        expected = coons_spatial_patch(original, higher_order=True).face.area
        pose = cad.Location((2., -7., 8.), (30., 45., 20.))
        transformed = [original[i].moved(pose).reversed() for i in (2, 0, 3, 1)]
        result = coons_spatial_patch(transformed, body_location=pose, higher_order=True).face
        self.assert_loci(transformed, result)
        self.assertAlmostEqual(result.area, expected, places=5)

    def test_higher_order_requires_4_to_6_and_rejects_fold_or_rational_boundary(self):
        sources = list(high_wire().edges())
        with self.assertRaisesRegex(ValueError, 'at most three'):
            coons_spatial_patch(sources)
        box = list(cad.Wire.make_polygon([(0, 0, 0), (10, 0, 0), (10, 8, 1), (0, 8, 0)], close=True).edges())
        with self.assertRaisesRegex(ValueError, 'degree four to six'):
            coons_spatial_patch(box, higher_order=True)
        a, b, c, d = (0., 0., 0.), (10., 0., 0.), (10., 8., .3), (0., 8., 0.)
        remainder = [cad.Edge.make_line(b, c), cad.Edge.make_line(c, d), cad.Edge.make_line(d, a)]
        high = bezier(controls(a, b, 7, (.1, .2, .3, .1, .2, .1), height=1.))
        fold = bezier((a, (2., 12., 1.), (4., 14., 1.), (6., 14., 1.), (8., 12., 1.), b))
        rational = bezier(controls(a, b, 4, (.1, .3, .1), height=1.), (1., 2., 1., 2., 1.))
        for curve, reason in ((high, 'degree four to six'), (fold, 'fold-free'), (rational, 'nonrational')):
            with self.subTest(reason=reason):
                wire = cad.Wire([curve, *remainder])
                with self.assertRaisesRegex(ValueError, reason):
                    coons_spatial_patch(list(wire.edges()), higher_order=True)

    def test_actual_spatial_command_archive_and_timeline_association(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        base, indices = high_stock()
        self.assertEqual(len(indices), 4)
        manager.install_parametric_graph(base, reset_history=True)
        manager.selected_edge_indices = set(indices)
        self.assertTrue(owner.open_spatial_boundary_patch(), owner.report_status.call_args_list)
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.kind, BOUNDARY_PATCH_KIND)
        self.assertTrue(step.parameters[HIGH_ORDER_COONS_BOUNDARY])
        self.assertIs(built.latest_solid, base.latest_solid)
        self.assert_loci([base.latest_solid.edges()[i] for i in indices], built.results[step.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(step.id, manager.parametric_graph.results)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'higher-order-coons.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), HIGH_ORDER_COONS_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(restored.to_data(), built.to_data())
            self.assertAlmostEqual(restored.results[step.id].face.center().Z, 4., places=6)

    def test_body_local_references_survive_placement_without_reselecting(self):
        base, indices = high_stock()
        placement = Feature.create('Place', 'move', {'translation': [0., 0., 0.]}, base.latest_solid_id)
        base = base.inserting(len(base.features), [placement])
        source_id, references = boundary_patch_references(base, indices)
        patch = Feature.create('Spatial Patch', BOUNDARY_PATCH_KIND,
                               {'edges': references, HIGH_ORDER_COONS_BOUNDARY: True}, source_id)
        with_patch = base.inserting(len(base.features), [patch])
        shifted = with_patch.replacing(replace(placement, parameters={'translation': [4., -3., 3.]}))
        first = with_patch.results[patch.id].face.center()
        second = shifted.results[patch.id].face.center()
        np.testing.assert_allclose(tuple(second-first), (4., -3., 3.), atol=1.e-6)
