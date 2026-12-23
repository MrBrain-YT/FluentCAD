"""Planar solid-rim Patch preserves native Bézier and B-spline boundary curves."""

import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierCurve
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfReal
from OCP.gp import gp_Pnt

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import convert_snapshot
from UI.model.planar_spline_patch import PLANAR_SPLINE_BOUNDARY, PLANAR_SPLINE_PATCH_ARCHIVE
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, boundary_patch_references, patch_boundary_edges
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version


def bezier(points, weights=()):
    poles = TColgp_Array1OfPnt(1, len(points))
    for index, point in enumerate(points, 1):
        poles.SetValue(index, gp_Pnt(*point))
    if weights:
        array = TColStd_Array1OfReal(1, len(points))
        for index, weight in enumerate(weights, 1):
            array.SetValue(index, weight)
        geometry = Geom_BezierCurve(poles, array)
    else:
        geometry = Geom_BezierCurve(poles)
    return cad.Edge(BRepBuilderAPI_MakeEdge(geometry).Edge())


def integrated_area(face):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, props, 1.e-10)
    return props.Mass()


def bowed_wire(height=0.):
    a, b, c, d = (0., 0., 0.), (9., 0., 0.), (9., 5., 0.), (0., 5., 0.)
    curve = bezier((a, (3., -2., height), (6., -2., height), b))
    return cad.Wire([curve, cad.Edge.make_line(b, c), cad.Edge.make_line(c, d), cad.Edge.make_line(d, a)])


def stock():
    original = cad.extrude(cad.Face(bowed_wire()), amount=4.)
    base = convert_snapshot(original, [], [], [])
    cap = max(base.latest_solid.faces(), key=lambda face: face.center().Z)
    wanted = [i for i, edge in enumerate(base.latest_solid.edges())
              if any(edge.is_same(boundary) for boundary in cap.edges())]
    return base, wanted


class PlanarSplinePatchTest(unittest.TestCase):
    def assert_native_loci(self, edges, face):
        self.assertTrue(face.is_valid)
        self.assertEqual(face.geom_type, cad.GeomType.PLANE)
        self.assertEqual(len(face.edges()), len(edges))
        for edge in edges:
            candidates = [result for result in face.edges() if result.geom_type == edge.geom_type
                          and math.isclose(edge.length, result.length, abs_tol=1.e-7)
                          and all(result.distance_to(cad.Vertex(*edge.position_at(t))) < 1.e-7
                                  for t in (.03, .17, .42, .68, .85, .99))]
            self.assertEqual(len(candidates), 1)

    def test_bowed_native_bezier_boundary_preserves_exact_locus_and_area(self):
        wire = bowed_wire()
        edges = list(wire.edges())
        before = _brep(wire)
        for ordered in (edges, [edges[3].reversed(), edges[1], edges[2], edges[0].reversed()]):
            patch = patch_boundary_edges(ordered, spline=True).face
            self.assert_native_loci(edges, patch)
            # The cubic is x=9t, y=-6t(1-t). Its exact added area is 9 mm².
            self.assertAlmostEqual(patch.area, 54., places=7)
            self.assertGreater(patch.normal_at().Z, .999999)
        self.assertEqual(_brep(wire), before)

    def test_positive_rational_bezier_and_two_line_patch_stays_a_true_quarter_circle(self):
        r = 6.
        arc = bezier(((r, 0., 0.), (r, r, 0.), (0., r, 0.)),
                     (1., math.sqrt(.5), 1.))
        wire = cad.Wire([arc, cad.Edge.make_line((0., r, 0.), (0., 0., 0.)),
                        cad.Edge.make_line((0., 0., 0.), (r, 0., 0.))])
        edges = list(wire.edges())
        patch = patch_boundary_edges(edges, spline=True).face
        self.assert_native_loci(edges, patch)
        self.assertAlmostEqual(patch.area, math.pi * r * r / 4., places=6)

    def test_periodic_native_bspline_is_one_closed_boundary_after_rigid_placement(self):
        edge = cad.Edge.make_spline([(6., 0., 0.), (2., 4., 0.), (-3., 3., 0.),
                                     (-5., -1., 0.), (-1., -4., 0.), (4., -3., 0.)],
                                    periodic=True)
        self.assertTrue(edge.is_closed)
        expected = integrated_area(cad.Face(cad.Wire([edge])))
        movement = cad.Location((7., 11., -3.), (34., -17., 22.))
        placed = edge.moved(movement)
        face = patch_boundary_edges([placed.reversed()], spline=True, body_location=movement).face
        self.assert_native_loci([placed], face)
        self.assertAlmostEqual(integrated_area(face), expected, places=7)
        expected_normal = cad.Vertex(0., 0., 1.).moved(movement).center() - cad.Vertex(0., 0., 0.).moved(movement).center()
        self.assertGreater(face.normal_at().dot(expected_normal), .999999)

    def test_trimmed_bezier_discards_unused_support_span_and_keeps_local_range(self):
        reference = bezier(((-4., 0., 0.), (-1., -6., 0.), (7., -5., 0.), (13., 0., 0.)))
        curve = reference.geom_adaptor().Bezier()
        trim = cad.Edge(BRepBuilderAPI_MakeEdge(curve, .18, .78).Edge())
        ends = tuple(trim.position_at(value) for value in (0., 1.))
        wire = cad.Wire([trim, cad.Edge.make_line(*reversed(ends))])
        edges = list(wire.edges())
        result = patch_boundary_edges(edges, spline=True).face
        self.assert_native_loci(edges, result)
        self.assertAlmostEqual(result.area, cad.Face(wire).area, places=7)
        self.assertGreater(reference.length, result.edges().filter_by(cad.GeomType.BEZIER)[0].length)

    def test_nonplanar_open_duplicate_and_mismatched_mode_fail_without_source_change(self):
        warped = bowed_wire(height=.2)
        before = _brep(warped)
        with self.assertRaisesRegex(ValueError, 'planar|coplanar'):
            patch_boundary_edges(list(warped.edges()), spline=True)
        self.assertEqual(_brep(warped), before)
        planar = list(bowed_wire().edges())
        with self.assertRaisesRegex(ValueError, 'open end|branch'):
            patch_boundary_edges(planar[:-1], spline=True)
        with self.assertRaisesRegex(ValueError, 'branch|connected'):
            patch_boundary_edges([*planar, planar[0]], spline=True)
        with self.assertRaisesRegex(ValueError, 'elliptical'):
            patch_boundary_edges(planar, curved=True)
        square = list(cad.Wire.make_polygon([(0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0)], close=True).edges())
        with self.assertRaisesRegex(ValueError, 'at least one native spline'):
            patch_boundary_edges(square, spline=True)

    def test_crossed_native_boundary_and_excess_degree_are_rejected(self):
        a, b, c, d = (0., 0., 0.), (9., 0., 0.), (9., 5., 0.), (0., 5., 0.)
        other_sides = [cad.Edge.make_line(b, c), cad.Edge.make_line(c, d), cad.Edge.make_line(d, a)]
        crossing = bezier((a, (3., 12., 0.), (6., 12., 0.), b))
        crossed = cad.Wire([crossing, *other_sides])
        self.assertTrue(crossed.is_closed)
        with self.assertRaisesRegex(ValueError, 'invalid|self-intersecting'):
            patch_boundary_edges(list(crossed.edges()), spline=True)
        high_degree = bezier(((0., 0., 0.), *((float(i), -1., 0.) for i in range(1, 9)), b))
        high = cad.Wire([high_degree, *other_sides])
        with self.assertRaisesRegex(ValueError, 'degree 1–8'):
            patch_boundary_edges(list(high.edges()), spline=True)

    def test_graph_reopen_and_restore_keep_exact_rim_and_refuse_older_archive(self):
        base, wanted = stock()
        original = _brep(base.latest_solid)
        source_id, refs = boundary_patch_references(base, wanted, curved=True)
        step = Feature.create('Spline Rim Patch', BOUNDARY_PATCH_KIND,
                              {'edges': refs, PLANAR_SPLINE_BOUNDARY: True}, source_id)
        graph = base.inserting(len(base.features), [step])
        self.assertIs(graph.latest_solid, base.latest_solid)
        self.assertEqual(_brep(graph.latest_solid), original)
        self.assertAlmostEqual(graph.results[step.id].face.area, 54., places=6)
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'planar-spline-rim.fcad'
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(filename), PLANAR_SPLINE_PATCH_ARCHIVE)
            *_, restored = load_snapshot(filename, include_feature_graph=True)
            self.assertEqual(restored.to_data(), graph.to_data())
            self.assertAlmostEqual(restored.results[step.id].face.area, 54., places=6)
            bad = filename.with_name('older.fcad')
            with ZipFile(filename) as source, ZipFile(bad, 'w') as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['version'] = 187
                        data = json.dumps(manifest)
                    target.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported native surface archive'):
                load_snapshot(bad, include_feature_graph=True)

    def test_planar_boundary_command_resolves_solid_rim_reopens_and_undoes(self):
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
        base, indices = stock()
        manager.install_parametric_graph(base, reset_history=True)
        manager.selected_edge_indices = set(indices)
        self.assertTrue(owner.open_boundary_patch(), owner.report_status.call_args_list)
        created = manager.parametric_graph.features[-1]
        self.assertEqual(created.kind, BOUNDARY_PATCH_KIND)
        self.assertTrue(created.parameters[PLANAR_SPLINE_BOUNDARY])
        self.assertAlmostEqual(manager.parametric_graph.results[created.id].face.area, 54., places=6)
        self.assertIs(manager.current_part, base.latest_solid)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(created.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(created.id, manager.parametric_graph.results)
