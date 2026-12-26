"""Exact projected arc and spline endpoints can drive a curvature-continuous Blend."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_round_face_modifications import _frozen
import test_sketch_brep_projected_blend as blend_fixture
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS, permits_brep_blend_ends
from UI.model.sketch_curve_blend import add_curve_blend, make_blend_support, projected_blend_support
from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC
from UI.model.sketch_links import make_sketch_link, rebuild_sketch_link
from UI.model.sketch_spline_orthographic import EXACT_ORTHOGRAPHIC_SPLINE
from UI.model.snapshot import load_snapshot, save_snapshot


def conic_arc(family, plane):
    if family == cad.GeomType.CIRCLE:
        return cad.Edge.make_circle(7., plane=plane, start_angle=12., end_angle=113.)
    return cad.Edge.make_ellipse(11., 4., plane=plane, start_angle=12., end_angle=113.)


def open_spline(weights):
    poles = ((-6., 0., 1.), (-4., -3., 1.), (1., -7., 1.), (8., -3., 1.))
    return cad.Edge.make_bezier(*poles, weights=weights)


def prism(edge):
    chord = cad.Edge.make_line(edge.position_at(1.), edge.position_at(0.))
    return cad.Solid.extrude(cad.Face(cad.Wire([edge, chord])), (0., 0., 5.))


def cap(shape, family):
    return next(i for i, edge in enumerate(shape.edges())
                if edge.geom_type == family and abs(edge.position_at(.5).Z-6.) < 1.e-7)


class ProjectedOpenBRepBlendTest(TestCase):
    assert_g2 = blend_fixture.BRepProjectedBlendTest.assert_g2

    def prove_rebuild(self, source_edge, projection, expected_family):
        select = lambda shape: cap(shape, source_edge.geom_type)
        graph, model, plane, sketch, name, geometry = blend_fixture.design(
            end_witness='auto', stock_factory=lambda: prism(source_edge), select=select)
        link, = graph.feature_step(sketch.id).parameters['links']
        self.assertIs(link[projection], True)
        self.assertTrue(permits_brep_blend_ends(link))
        self.assertEqual(len(link[BREP_BLEND_ENDS]), 2)
        self.assertIn(name, graph.results[sketch.id].live_blend_projections)
        _, result = geometry.edges[0]
        self.assertEqual(result.geom_type, expected_family)
        self.assertFalse(result.is_closed)
        self.assertGreater(source_edge.length-result.length, .05)
        if expected_family in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
            self.assertEqual(native_curve(result)[0].IsRational(), native_curve(source_edge)[0].IsRational())
        support = [projected_blend_support(name, 1),
                   make_blend_support(graph.feature_step(sketch.id).parameters['entities'][0], 0)]
        moved = add_curve_blend(graph, sketch.id, support, 'G2')
        self.assert_g2(moved, sketch)
        self.assertFalse(moved.link_issues)
        delta = np.asarray((.11, -.08, .12))
        moved.edit(model.id, parameters={'translation': delta.tolist()})
        self.assert_g2(moved, sketch)
        self.assertFalse(moved.link_issues)
        target = moved.results[plane.id]
        basis = np.asarray(tuple(target.z_dir))
        expected = np.asarray(geometry.endpoint_anchors[0][1]) + delta-np.dot(delta,basis)*basis
        current = rebuild_sketch_link(link, moved.results[model.id], moved.body_names[model.id], target)
        np.testing.assert_allclose(current.endpoint_anchors[0][1], expected, atol=1.e-8)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Blend follows exact projected B-rep ends.fcad')
            save_snapshot(snapshot, moved.latest_solid, [], [], feature_graph=moved)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), moved.to_data())
        self.assert_g2(reopened, sketch)

    def test_circular_and_elliptical_edges_project_to_open_ellipses_with_g2(self):
        plane = cad.Plane(origin=(2.,-3.,1.))
        for family in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
            with self.subTest(family=family):
                self.prove_rebuild(conic_arc(family, plane), EXACT_ORTHOGRAPHIC_CONIC, cad.GeomType.ELLIPSE)

    def test_polynomial_and_rational_beziers_keep_curve_family_and_g2(self):
        for weights in (None, (1., .8, 1.3, 1.)):
            with self.subTest(weighted=weights is not None):
                self.prove_rebuild(open_spline(weights), EXACT_ORTHOGRAPHIC_SPLINE, cad.GeomType.BEZIER)

    def test_closed_rim_remains_projectable_without_fictitious_blend_endpoints(self):
        model = _frozen(cad.Cylinder(6., 8.).translate((0., 0., 4.)))
        graph = FeatureGraph([model])
        solid = graph.results[model.id]
        index = next(i for i, edge in enumerate(solid.edges())
                     if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed)
        target = cad.Plane(origin=(1., -2., 0.), x_dir=(1., -.25, 0.), z_dir=(.2, .8, 1.))
        args = ('project', 'edge', model.id, solid, index, graph.body_names[model.id], target)
        link, closed = make_sketch_link(*args, end_witness='auto')
        self.assertIs(link[EXACT_ORTHOGRAPHIC_CONIC], True)
        self.assertNotIn(BREP_BLEND_ENDS, link)
        self.assertTrue(closed.edges[0][1].is_closed)
        self.assertFalse(closed.endpoint_anchors)
        with self.assertRaisesRegex(ValueError, 'identifiable model vertices'):
            make_sketch_link(*args, end_witness=True)

    def test_blend_picker_selects_the_certified_end_of_projected_arc(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        family = cad.GeomType.CIRCLE
        helper = lambda: prism(conic_arc(family, cad.Plane(origin=(2.,-3.,1.))))
        graph, _, plane, sketch, name, geometry = blend_fixture.design(
            end_witness='auto', stock_factory=helper, select=lambda shape: cap(shape, family))
        target = graph.results[plane.id]
        local_a = graph.feature_step(sketch.id).parameters['points']['a']
        local_b = graph.feature_step(sketch.id).parameters['points']['b']
        line_start = target.from_local_coords((*local_a, 0.))
        line_end = target.from_local_coords((*local_b, 0.))
        name2, curve = geometry.edges[0]
        self.assertEqual(name2, name)
        anchors = geometry.endpoint_anchors[0][1]
        station = oriented_parameter_fraction(curve, anchors[1], .05)
        midpoint = (curve.position_at(station)+line_start)*.5
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.camera_position = [tuple(midpoint + target.z_dir * 55.), tuple(midpoint), tuple(target.y_dir)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 13.
        plotter.render()
        manager.start_sketch_blend()
        session = manager.sketch_modifier
        session.set_continuity('G2')
        expected_latter = make_blend_support(graph.feature_step(sketch.id).parameters['entities'][0],0)
        for cursor, expected in ((curve.position_at(station), projected_blend_support(name,1)),
                                 (.92*line_start+.08*line_end, expected_latter)):
            plotter.renderer.SetWorldPoint(*tuple(cursor),1.)
            plotter.renderer.WorldToDisplay()
            x,y,_ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            self.assertIsNotNone(session.target)
            self.assertEqual(session._support(graph.results[sketch.id], session.target), expected)
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            manager._on_click()
        self.assert_g2(manager.history_edit_graph, sketch)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        app.processEvents()


def oriented_parameter_fraction(edge, end, clearance):
    location = cad.Vector(end)
    return clearance if (edge.position_at(0.)-location).length < 1.e-7 else 1.-clearance
