"""Annotation primitives do not enter scene selection or alter camera fitting."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call

import build123d as cad
import numpy as np
import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.measure_overlay import MeasureOverlay, measurement_angle_arc, measurement_segments
from UI.model.measure_geometry import PairMeasurement, measure_pair


class MeasureOverlayTest(unittest.TestCase):
    def setUp(self):
        self.plotter = Mock(devicePixelRatioF=Mock(return_value=1.), add_mesh=Mock(side_effect=lambda *_args, **_kw: vtk.vtkActor()))
        self.overlay = MeasureOverlay(self.plotter)
        self.result = PairMeasurement(5., (1., 1., 1.), (4., 5., 1.), xyz_delta_mm=(3., 4., 0.))

    def test_xyz_components_skip_zero_length_and_end_at_second_vertex(self):
        segments = measurement_segments(self.result, xyz_delta=True)
        self.assertEqual([edge.key for edge in segments], ['minimum', 'dx', 'dy'])
        self.assertEqual(segments[1].start, self.result.first_point)
        self.assertEqual(segments[-1].end, self.result.second_point)
        self.assertEqual([edge.key for edge in measurement_segments(self.result, xyz_delta=False)], ['minimum'])

    def test_hover_angle_uses_exact_smaller_angle_and_keeps_model_read_only(self):
        first = cad.Edge.make_line((0., 0., 0.), (5., 0., 0.))
        second = cad.Edge.make_line((-5., -5., 0.), (0., 0., 0.))
        measurement = measure_pair(first, second)
        self.assertAlmostEqual(measurement.angle_deg, 45.)
        center, points = measurement_angle_arc(measurement)
        radial = points - center
        radii = np.linalg.norm(radial, axis=1)
        np.testing.assert_allclose(radii, radii[0], atol=1e-12)
        self.assertAlmostEqual(np.dot(radial[0], radial[-1]) / radii[0]**2, 2**-.5)
        self.assertTrue(self.overlay.refresh([None, None], measurement, label_text='0 mm'))
        self.overlay.emphasize('angle', angle_text='45°')
        arc = self.overlay.angle_arc
        self.assertIsNotNone(arc)
        self.assertFalse(arc.GetUseBounds())
        self.assertFalse(self.plotter.add_mesh.call_args.kwargs['pickable'])
        self.overlay.emphasize('angle', angle_text='45.00°')
        self.assertIs(self.overlay.angle_arc, arc)
        self.overlay.emphasize(None)
        self.assertIsNone(self.overlay.angle_arc)
        self.plotter.remove_actor.assert_called_with(arc, render=False)

    def test_line_to_face_uses_the_plane_not_the_face_normal(self):
        face = cad.Face.make_rect(10., 8.)
        edge = cad.Edge.make_line((0., 0., 0.), (4., 0., 3.))
        measured = measure_pair(face, edge)
        self.assertAlmostEqual(measured.angle_deg, 36.86989765)
        center, points = measurement_angle_arc(measured)
        self.assertAlmostEqual((points[0] - center)[2], 0.)
        vertical = cad.Edge.make_line((0., 0., 0.), (0., 0., 4.))
        perpendicular = measure_pair(vertical, face)
        center, points = measurement_angle_arc(perpendicular)
        self.assertAlmostEqual(np.dot(points[0] - center, points[-1] - center), 0.)

    def test_annotation_changes_reuse_frame_for_equal_measurement_and_clean_only_own_actors(self):
        self.assertTrue(self.overlay.refresh([None, None], self.result))
        self.assertFalse(self.overlay.refresh([None, None], self.result))
        self.assertEqual(self.plotter.render.call_count, 1)
        for invocation in self.plotter.add_mesh.call_args_list:
            self.assertFalse(invocation.kwargs['pickable'])
            self.assertFalse(invocation.kwargs['reset_camera'])
        actors = tuple(self.overlay.actors.values())
        self.assertTrue(all(not actor.GetUseBounds() for actor in actors))
        self.overlay.emphasize('minimum')
        self.assertEqual(self.overlay.actors['minimum'].GetProperty().GetLineWidth(), 5.)
        self.overlay.clear()
        self.assertEqual(self.plotter.remove_actor.call_args_list, [call(actor, render=False) for actor in actors])
        self.assertFalse(self.overlay.actors)


if __name__ == '__main__':
    unittest.main()
