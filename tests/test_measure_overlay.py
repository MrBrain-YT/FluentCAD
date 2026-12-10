"""Annotation primitives do not enter scene selection or alter camera fitting."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call

import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.measure_overlay import MeasureOverlay, measurement_segments
from UI.model.measure_geometry import PairMeasurement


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
