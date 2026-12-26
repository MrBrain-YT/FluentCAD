"""Exact orientation and viewport feedback for the tangent of an open arc."""
from math import cos, sin
from unittest import TestCase

import build123d as cad
import numpy as np

import test_inline_spatial_work_grid as fixture
from test_inline_spatial_work_plane_midpoint import native_arc, work_face
from test_round_face_modifications import _frozen
from UI.main.spatial_face_orientation import (
    SpatialArcTangentReference, exact_arc_tangent_axis, exact_work_edge_midpoint, unique_reference_edge,
)
from UI.model.feature_graph import FeatureGraph


class ExactConicTangentTest(TestCase):
    def test_tangent_follows_placed_native_conic_not_the_chord(self):
        for circular in (True, False):
            with self.subTest(circular=circular):
                arc = native_arc(circle=circular).moved(cad.Pos(-7., -9., 12.) * cad.Rot(23., -12., 32.))
                curve = arc.geom_adaptor()
                angle = arc.param_at(.5)
                conic = curve.Circle() if circular else curve.Ellipse()
                coordinate = conic.Position()
                x, y = (cad.Vector(d.Coord()) for d in (coordinate.XDirection(), coordinate.YDirection()))
                a = conic.Radius() if circular else conic.MajorRadius()
                b = conic.Radius() if circular else conic.MinorRadius()
                analytic = (-a * sin(angle) * x + b * cos(angle) * y).normalized()
                exact = exact_arc_tangent_axis(arc)
                self.assertLess((exact.direction-analytic).length, 2.e-9)
                self.assertLess((exact.position-exact_work_edge_midpoint(arc)).length, 2.e-9)
                reversed_axis = exact_arc_tangent_axis(arc.reversed())
                self.assertLess((reversed_axis.direction-analytic).length, 2.e-9)
                self.assertLess((reversed_axis.position-exact.position).length, 2.e-9)
                if not circular:
                    chord = (arc.position_at(1.)-arc.position_at(0.)).normalized()
                    self.assertLess(abs(exact.direction.dot(chord)), .9999)

    def test_closed_curves_and_straight_edges_do_not_arm_the_tangent(self):
        line = cad.Edge.make_line((0., 0., 0.), (30., 0., 0.))
        for edge in (line, cad.Edge.make_circle(18.), cad.Edge.make_ellipse(14., 7.)):
            with self.subTest(edge=edge.geom_type):
                with self.assertRaisesRegex(ValueError, 'open circular or elliptical'):
                    exact_arc_tangent_axis(edge)
        face = cad.Face.make_rect(40., 24.)
        view = lambda xyz: (xyz[0]*2., xyz[1]*2., .45)
        point = view((0., -12., 0.))[:2]
        self.assertIsNotNone(unique_reference_edge(face, point, view))
        self.assertIsNone(unique_reference_edge(face, point, view, tangent=True))


class ArcTangentViewportTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def test_arc_highlight_axis_and_anchor_preserve_camera_and_source(self):
        stock = _frozen(cad.Solid.extrude(work_face(native_arc()), (0., 0., 4.)))
        old = self.manager.history_edit_graph
        sketch = old.feature_step(self.manager.history_edit_id)
        datum = old.feature_step(sketch.input_id)
        graph = FeatureGraph([stock, datum, sketch])
        self.manager.history_edit_graph = graph
        self.manager.parametric_graph = graph
        self.session.refresh()
        self.scene.camera_position = [(11., 6., 38.), (11., 6., 5.), (0., 1., 0.)]
        self.scene.camera.parallel_scale = 16.
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        original = graph.to_data()
        top = next(face for face in graph.results[stock.id].faces() if face.normal_at().Z > .99999)
        native = next(edge for edge in top.edges() if edge.geom_type == cad.GeomType.ELLIPSE)
        axis = exact_arc_tangent_axis(native)
        inward = (top.center()-axis.position).normalized()
        self.session.pick_arc_tangent.click()
        self.assertEqual(self.session.reference_picker.mode, 'edge_tangent')
        self.fixture.point_event(axis.position + .12*inward)
        self.session.hover()
        marker = self.session.reference_picker.highlight
        self.assertIsNotNone(marker)
        self.assertFalse(marker.GetPickable())
        self.assertFalse(marker.GetUseBounds())
        start, end = marker.mapper.dataset.points
        np.testing.assert_allclose((start+end)/2., tuple(axis.position), atol=1.e-6)
        np.testing.assert_allclose((end-start)/np.linalg.norm(end-start), tuple(axis.direction), atol=1.e-6)
        self.assertTrue(self.session.click())
        self.assertFalse(self.session.pick_arc_tangent.isChecked())
        self.assertTrue(self.session.start_on_reference.isChecked())
        self.assertIsInstance(self.session._model_reference, SpatialArcTangentReference)
        self.assertTrue(self.session._model_reference.edge.is_same(native))
        drawing_axis = self.session._orientation_reference()
        np.testing.assert_allclose(tuple(drawing_axis.position), tuple(axis.position), atol=1.e-9)
        np.testing.assert_allclose(tuple(drawing_axis.direction), tuple(axis.direction), atol=1.e-9)
        center, u, v = self.verify_grid_coordinates()
        np.testing.assert_allclose(u, tuple(axis.direction), atol=1.e-9)
        self.assertAlmostEqual(float(np.dot(center-np.asarray(tuple(axis.position)), np.cross(u, v))), 0., places=9)
        self.assertFalse(self.session.points)
        self.assertEqual(graph.to_data(), original)
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        name, = graph.body_names[stock.id]
        self.fixture.owner.model_browser.hidden_body_ids.add(name)
        self.session.refresh()
        self.assertNotIn('sketch_grid', self.scene.actors)
        with self.assertRaisesRegex(ValueError, 'Pick its tangent again'):
            self.session._orientation_reference()
        self.assertFalse(self.session.click())
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertEqual(graph.to_data(), original)
