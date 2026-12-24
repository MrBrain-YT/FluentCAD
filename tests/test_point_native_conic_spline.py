"""Unique native circle/ellipse and rational spline intersections in CAD history."""
import json
from math import comb
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.GeomConvert import GeomConvert
from PySide6 import QtWidgets

from UI.model.conic_spline_point import (CONIC_SPLINE_POINT_ARCHIVE, POINT_CONIC_SPLINE, _transverse_roots,
                                         point_through_conic_and_native_spline)
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.parallel_sweep_native import BezierSpan
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_patch_surface import _brep


def curve(points, weights=None):
    weights = (1.,) * len(points) if weights is None else weights
    return BezierSpan(tuple(cad.Vector(point) for point in points), weights).edge()


def crossing():
    return curve(((3., -1., 0.), (4., -.4, 0.), (6., .4, 0.), (7., 1., 0.)), (1., .75, .75, 1.))


def double_crossing():
    return curve(((-6., 2., 0.), (0., 4., 0.), (6., 2., 0.)))


def ellipse(start=-40., end=40.):
    return cad.Edge.make_ellipse(5., 3., start_angle=start, end_angle=end)


class NativeConicSplineGeometryTest(unittest.TestCase):
    def assert_point(self, first, second, target):
        result = point_through_conic_and_native_spline(first, second)
        self.assertLess((result - target).length, 2.e-8)
        return result

    def test_native_ellipse_and_weighted_bezier_with_rotated_reversed_and_wrapped_trims(self):
        spline, conic = crossing(), ellipse(320., 400.)
        originals = _brep(spline), _brep(conic)
        point = cad.Vector(5., 0., 0.)
        self.assert_point(spline, conic, point)
        pose = cad.Pos(13., -27., 9.) * cad.Rot(24., 37., -65.)
        target = cad.Vertex(point).moved(pose).center()
        self.assert_point(conic.reversed().moved(pose), spline.reversed().moved(pose), target)
        self.assertEqual((_brep(spline), _brep(conic)), originals)

    def test_native_shared_bspline_knot_counts_once_and_excluded_span_does_not_count(self):
        native, _, _ = native_curve(crossing())
        spline = GeomConvert.CurveToBSplineCurve_s(native)
        spline.InsertKnot(.5, 1, 1.e-10, True)
        self.assert_point(ellipse(), make_curve_edge(spline), cad.Vector(5., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(ellipse(), make_curve_edge(spline, .54, .82))
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(ellipse(25., 35.), make_curve_edge(spline))

    def test_other_root_of_support_is_not_counted_outside_selected_arc(self):
        spline = curve(((-8., 0., 0.), (0., 0., 0.), (8., 0., 0.)))
        complete = cad.Edge.make_circle(5.)
        with self.assertRaisesRegex(ValueError, 'more than one station'):
            point_through_conic_and_native_spline(complete, spline)
        arc = cad.Edge.make_circle(5., start_angle=150., end_angle=210.)
        self.assert_point(arc, spline, cad.Vector(-5., 0., 0.))
        trimmed = cad.Edge.make_circle(5., start_angle=0., end_angle=90.)
        self.assert_point(trimmed, spline, cad.Vector(5., 0., 0.))

    def test_non_collinear_curve_proves_full_circle_cardinality_before_clipping(self):
        spline = double_crossing()
        circle = cad.Edge.make_circle(5.)
        with self.assertRaisesRegex(ValueError, 'more than one station'):
            point_through_conic_and_native_spline(circle, spline)
        half = cad.Edge.make_circle(5., start_angle=-90., end_angle=90.)
        eastern = point_through_conic_and_native_spline(half, spline)
        self.assertGreater(eastern.X, 3.)
        self.assertGreater(eastern.Y, 2.)
        self.assertAlmostEqual(eastern.length, 5., places=8)
        self.assert_point(spline.reversed(), half.reversed(), eastern)
        early = cad.Edge.make_circle(5., start_angle=0., end_angle=15.)
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(early, spline)

    def test_nearly_coincident_polynomial_roots_cannot_hide_behind_a_clear_crossing(self):
        def coefficients(roots):
            power = np.polynomial.Polynomial.fromroots(roots).coef
            degree = len(roots)
            return np.array([sum(power[j] * comb(i, j) / comb(degree, j) for j in range(i + 1))
                             for i in range(degree + 1)])

        separated = (.2, .201, .8)
        actual = tuple(_transverse_roots(coefficients(separated), 8.e-13))
        np.testing.assert_allclose(actual, separated, atol=1e-10)
        with self.assertRaisesRegex(ValueError, 'uncertain contact'):
            tuple(_transverse_roots(coefficients((.2, .2 + 3.e-12, .8)), 8.e-13))
        np.testing.assert_allclose(tuple(_transverse_roots(np.array([0., -1., 1.]), 8.e-13)),
                                   (0., 2. / 3.), atol=1e-10)

    def test_spatial_spline_filters_off_conic_plane_root_and_respects_both_trims(self):
        # z(t)=9t²−9t+2 crosses z=0 twice, but only x=5 is on the ellipse.
        spline = curve(((3., 0., 2.), (6., 0., -2.5), (9., 0., 2.)))
        conic = ellipse(320., 400.)
        point = cad.Vector(5., 0., 0.)
        self.assert_point(conic, spline, point)
        pose = cad.Pos(13., -27., 9.) * cad.Rot(24., 37., -65.)
        target = cad.Vertex(point).moved(pose).center()
        self.assert_point(spline.reversed().moved(pose), conic.reversed().moved(pose), target)
        before, _, _ = native_curve(spline)
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(conic, make_curve_edge(before, .4, .9))
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(ellipse(140., 220.), spline)

    def test_spatial_tangency_to_support_plane_is_not_a_certified_crossing(self):
        tangent = curve(((3., 0., 1.), (5., 0., -1.), (7., 0., 1.)))
        with self.assertRaisesRegex(ValueError, 'uncertain contact'):
            point_through_conic_and_native_spline(ellipse(), tangent)

    def test_tangent_coincidence_and_displaced_support_fail_closed(self):
        circle = cad.Edge.make_circle(5.)
        tangent = curve(((-2., 5., 0.), (0., 5., 0.), (2., 5., 0.)))
        with self.assertRaisesRegex(ValueError, 'uncertain contact'):
            point_through_conic_and_native_spline(circle, tangent)
        arc = cad.Edge.make_circle(5., start_angle=0., end_angle=90.)
        native, first, last = native_curve(arc)
        from OCP.Geom import Geom_TrimmedCurve
        rational_arc = make_curve_edge(GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(native, first, last)))
        with self.assertRaisesRegex(ValueError, 'uncertain contact'):
            point_through_conic_and_native_spline(circle, rational_arc)
        with self.assertRaisesRegex(ValueError, 'finite edges'):
            point_through_conic_and_native_spline(circle, crossing().moved(cad.Location((0., 0., .01))))


def two_solids(spline=None, *, spatial=False):
    if spatial:
        spline = curve(((3., 0., 2.), (6., 0., -2.5), (9., 0., 2.)))
    elif spline is None:
        spline = crossing()
    start, end = spline.position_at(0.), spline.position_at(1.)
    if spatial:
        upper_right, upper_left = cad.Vector(end.X, 0., 6.), cad.Vector(start.X, 0., 6.)
        sweep = (0., -3., 0.)
    else:
        upper_right, upper_left = cad.Vector(end.X, 6., 0.), cad.Vector(start.X, 6., 0.)
        sweep = (0., 0., -3.)
    wire = cad.Wire([spline, cad.Edge.make_line(end, upper_right), cad.Edge.make_line(upper_right, upper_left),
                     cad.Edge.make_line(upper_left, start)])
    stock = cad.Solid.extrude(cad.Face(wire), sweep)
    source = Feature.create('Stock with curved rim', 'frozen_body', {'brep': encode_body(cad.Part([stock]))})
    guide = Feature.create('Round rim', 'primitive', {
        'type': 'cylinder', 'dimensions': [5., 2.], 'position': ['shift', 0., -1.],
    }, source.id)
    graph = FeatureGraph([source, guide], {'shift': 0.})
    edges = list(graph.latest_solid.edges())
    curve_index = max((i for i, edge in enumerate(edges)
                       if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)),
                      key=lambda i: edges[i].center().Y if spatial else edges[i].center().Z)
    circle = min((i for i, edge in enumerate(edges) if edge.geom_type == cad.GeomType.CIRCLE),
                 key=lambda i: abs(edges[i].arc_center.Z))
    return graph, guide, curve_index, circle


class NativeConicSplineHistoryTest(unittest.TestCase):
    def test_pinned_edges_save_rebuild_and_reject_an_old_archive_or_a_forged_unpinned_witness(self):
        graph, source, spline, circle = two_solids()
        refs = [make_reference(source.id, graph.latest_solid, 'edge', index,
                               graph.body_names[source.id], body_frame=True) for index in (spline, circle)]
        self.assertNotEqual(refs[0]['body_id'], refs[1]['body_id'])
        forged = Feature.create('Unpinned witness', 'datum_point', {'method': POINT_CONIC_SPLINE, 'references': refs})
        with self.assertRaisesRegex(ValueError, 'pinned finite edges'):
            graph.inserting(len(graph.features), [forged])
        point = Feature.create('Curve crossing', 'datum_point', {
            'method': POINT_CONIC_SPLINE, 'references': [{**ref, 'track_survivors': False} for ref in refs],
        })
        result = graph.inserting(len(graph.features), [point])
        self.assertSetEqual(feature_dependencies(point), {source.id})
        self.assertLess((result.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Conic-spline point.fcad')
            save_snapshot(snapshot, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), result.to_data())
            reopened.set_parameters({'shift': .6})
            self.assertGreater(reopened.results[point.id].X, 5.5)
            previous = reopened.to_data()
            with self.assertRaisesRegex(ValueError, 'finite edges'):
                reopened.set_parameters({'shift': 14.})
            self.assertEqual(reopened.to_data(), previous)
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], CONIC_SPLINE_POINT_ARCHIVE)
            manifest['version'] -= 1
            saved['manifest.json'] = json.dumps(manifest)
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'conic-spline point archive'):
                load_snapshot(snapshot)

    def test_ambiguous_preselected_edges_are_not_lost_or_added_to_history(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, spline, circle = two_solids(double_crossing())
        plotter = pv.Plotter(off_screen=True, window_size=(530, 390))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager = ActionManager(plotter)
        status = []
        owner.report_status = status.append
        manager.install_parametric_graph(graph, reset_history=True)
        baseline = manager.parametric_graph.to_data()
        manager.selected_edge_indices = {spline, circle}
        owner.create_point_through_two_edges(manager.parametric_graph)
        self.assertIn('more than one station', status[-1])
        self.assertEqual(manager.selected_edge_indices, {spline, circle})
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.graph_undo)

    def test_native_spatial_model_edges_are_pinned_to_the_correct_bodies(self):
        graph, source, spline, circle = two_solids(spatial=True)
        refs = [make_reference(source.id, graph.latest_solid, 'edge', index,
                               graph.body_names[source.id], body_frame=True) for index in (spline, circle)]
        self.assertNotEqual(refs[0]['body_id'], refs[1]['body_id'])
        point = Feature.create('Spatial crossing', 'datum_point', {
            'method': POINT_CONIC_SPLINE, 'references': [{**ref, 'track_survivors': False} for ref in refs],
        })
        applied = graph.inserting(len(graph.features), [point])
        self.assertLess((applied.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)
        reopened = FeatureGraph.from_data(applied.to_data())
        self.assertLess((reopened.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)

    def test_native_model_edge_command_commits_one_point_and_one_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, spline, circle = two_solids()
        plotter = pv.Plotter(off_screen=True, window_size=(530, 390))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager = ActionManager(plotter)
        manager.timeline_callback = lambda: None
        status = []
        owner.report_status = status.append
        owner.shell_language = SimpleNamespace(text=lambda label: label)
        manager.install_parametric_graph(graph, reset_history=True)
        baseline = manager.parametric_graph.to_data()
        manager.selected_edge_indices = {spline, circle}
        owner.create_point_through_two_edges(manager.parametric_graph)
        point = manager.parametric_graph.features[-1]
        self.assertEqual(point.parameters.get('method'), POINT_CONIC_SPLINE, status)
        self.assertTrue(all(ref['track_survivors'] is False for ref in point.parameters['references']))
        self.assertLess((manager.parametric_graph.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(manager.redo_solid())
        self.assertLess((manager.parametric_graph.results[point.id] - cad.Vector(5., 0., 0.)).length, 1.e-8)


if __name__ == '__main__':
    unittest.main()
