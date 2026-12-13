"""Transformed and portable fit splines use the same authored C2 geometry."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ezdxf
import numpy as np

from test_sketch_fit_curvature import scene
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_dxf import export_sketch_dxf
from UI.model.sketch_fit_curvature import fit_curvature_graph
from UI.model.sketch_fit_geometry import local_fit_curve
from UI.model.sketch_fit_interior import interior_tangent_graph
from UI.model.sketch_fit_tangent import tangent_graph
from UI.model.sketch_move import transform_sketch_selection
from UI.model.sketch_scale import scale_sketch_selection
from UI.model.snapshot import load_snapshot, save_snapshot


def fit(result, index=0):
    entity = result.entities[index]
    solved = result.constraint_status.points
    return local_fit_curve([solved[name] for name in entity['points']], entity)


class FitWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.sketch, self.graph = scene()
        curvature = fit_curvature_graph(self.graph, self.sketch.id, 0, 2, -.12)
        self.edited = interior_tangent_graph(curvature, self.sketch.id, 0, 2, [4.1, -.4])
        self.samples = np.linspace(0., 4., 129)

    def test_move_and_copy_rotate_tangents_then_scale_curvature(self):
        key = self.sketch.id
        source = self.edited.results[key]
        original = fit(source)
        before = self.edited.to_data()
        for copy in (False, True):
            with self.subTest(copy=copy):
                rotated = transform_sketch_selection(self.edited, key, [('entity', 0)], (26., -13.), 90., copy)
                result = rotated.results[key]
                index = 1 if copy else 0
                candidate = fit(result, index)
                points = original(self.samples)
                expected = np.c_[-points[:, 1], points[:, 0]] + [26., -13.]
                np.testing.assert_allclose(candidate(self.samples), expected, atol=1e-8)
                np.testing.assert_allclose(result.entities[index]['fit_interior_tangents'][1], [.4, 4.1], atol=1e-10)
                self.assertEqual(result.entities[index]['fit_curvatures'][1], -.12)
                if copy:
                    self.assertEqual(result.entities[0], source.entities[0])
                    np.testing.assert_allclose(fit(result)(self.samples), points, atol=1e-9)
                resized = scale_sketch_selection(rotated, key, [('entity', index)], [26., -13.], .75)
                changed = resized.results[key]
                np.testing.assert_allclose(fit(changed, index)(self.samples),
                                           .75 * expected + .25 * np.array([26., -13.]), atol=1e-8)
                self.assertAlmostEqual(changed.entities[index]['fit_curvatures'][1], -.16, places=12)
        self.assertEqual(self.edited.to_data(), before)

    def test_endpoint_derivative_transforms_when_all_points_selected(self):
        key = self.sketch.id
        starting = tangent_graph(self.graph, key, 0, 0, [4., 1.])
        selected = [('point', name) for name in starting.results[key].entities[0]['points']]
        rotated = transform_sketch_selection(starting, key, selected, (0., 0.), -90., False)
        result = rotated.results[key]
        np.testing.assert_allclose(result.entities[0]['fit_end_tangents'][0], [1., -4.], atol=1e-10)
        before = fit(starting.results[key])(self.samples)
        np.testing.assert_allclose(fit(result)(self.samples), np.c_[before[:, 1], -before[:, 0]], atol=1e-8)

    def test_clipboard_curvature_and_tangents_survive_new_plane_and_exact_dxf(self):
        key = self.sketch.id
        source = self.edited.results[key]
        clipboard = capture_sketch_selection(self.edited, key, [('entity', 0)])
        plane = Feature.create('Plane', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [1., 0., 0.]})
        sketch = Feature.create('Sketch', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        target, _ = clipboard.paste(FeatureGraph([plane, sketch]), sketch.id, [9., 7.])
        candidate = target.results[sketch.id]
        local_delta = fit(candidate)(self.samples) - fit(source)(self.samples)
        np.testing.assert_allclose(local_delta, np.broadcast_to(local_delta[0], local_delta.shape), atol=1e-8)
        entry = candidate.entities[0]
        self.assertEqual(entry['fit_curvatures'][1], -.12)
        self.assertEqual(entry['fit_interior_tangents'][1], [4.1, -.4])
        self.assertTrue(set(entry['points']).isdisjoint(source.entities[0]['points']))
        with TemporaryDirectory() as folder:
            snapshot, dxf = (Path(folder) / name for name in ('curve.fcad', 'curve.dxf'))
            save_snapshot(snapshot, None, [], [], feature_graph=target)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), target.to_data())
            export_sketch_dxf(reopened.results[sketch.id], dxf)
            drawing = ezdxf.readfile(dxf)
            self.assertFalse(drawing.audit().has_errors)
            native = indexed_sketch_edges(candidate.tools[0], tuple(candidate.plane.z_dir))
            exported = list(drawing.modelspace().query('SPLINE'))
            self.assertEqual(len(exported), len(native))
            self.assertTrue(any(len(e.knots) > 8 for e in exported))
            for (_, edge), entry in zip(native, exported):
                adaptor = candidate.plane.to_local_coords(edge).geom_adaptor()
                curve = entry.construction_tool()
                for param in np.linspace(0., 1., 65):
                    target = adaptor.FirstParameter() + param * (adaptor.LastParameter() - adaptor.FirstParameter())
                    np.testing.assert_allclose(tuple(curve.point(param)), adaptor.Value(target).Coord(), atol=1e-8)

    def test_parameter_dialog_draws_full_modified_path(self):
        from PySide6 import QtWidgets
        from UI.main.parametric_sketch_dialog import ParametricSketchDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = ParametricSketchDialog(self.edited, self.sketch.id)
        self.addCleanup(dialog.close)
        app.processEvents()
        item, _, _ = dialog.splines[0]
        path = item.path()
        curve = fit(self.edited.results[self.sketch.id])
        # Every native derivative break is explicitly included in the visual path.
        self.assertEqual(path.elementCount(), 24 * (len(curve.x) - 1) + 1)
        for i, point in enumerate(curve(curve.x)):
            element = path.elementAt(24 * i)
            np.testing.assert_allclose((element.x, element.y), point, atol=1e-10)


if __name__ == '__main__':
    unittest.main()
