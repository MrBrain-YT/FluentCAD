"""One reviewed mesh section can yield a joined, editable profile."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.mesh_section_dialog import MeshSectionDialog
from UI.model.document_mesh_section import mesh_section_features
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mesh_section_fit import SectionFitRequest, fit_mesh_section_batch
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_mesh_prism_fit import prism_fixture


def rectangle():
    return np.array([[0., 0.], [6., 0.], [6., 4.], [0., 4.], [0., 0.]])


def request(start, end, *, contour=0, kind='line', tolerance=.01):
    return SectionFitRequest(contour, start, end, kind, tolerance)


class MeshSectionBatchTest(unittest.TestCase):
    def test_exact_join_at_seam_one_native_loop_and_hole_extrude_after_reopen(self):
        angles = np.linspace(0., 2.*np.pi, 33)
        ring = np.column_stack((3. + np.cos(angles), 2. + np.sin(angles)))
        ring[-1] = ring[0]
        paths = (rectangle(), ring)
        requests = [request(0, 1), request(1, 2), request(2, 3), request(3, 0),
                    request(0, 1, kind='circle', contour=1)]
        datum, sketch = mesh_section_features('Reverse engineering', 'XY', 3., paths, requests=requests)
        params = sketch.parameters
        self.assertEqual(len(params['points']), 5)
        self.assertEqual(len(params['entities']), 7)
        source_rows, fittings = params['entities'][:2], params['entities'][2:]
        self.assertTrue(all(row['construction'] for row in source_rows))
        for first, following in zip(fittings[:4], (*fittings[1:4], fittings[0]), strict=True):
            self.assertEqual(first['points'][-1], following['points'][0])
        graph = FeatureGraph([datum, sketch])
        result = graph.results[sketch.id]
        radius = fittings[-1]['radius']
        areas = sorted(face.area for face in result.profiles)
        np.testing.assert_allclose(areas, [np.pi * radius ** 2, 24. - np.pi * radius ** 2])
        position = next(i for i, face in enumerate(result.profiles) if len(face.inner_wires()) == 1)
        profile = result.profiles[position]
        extrude = Feature.create('Section extrude', 'extrude', {
            'distance': 5., 'profile_key': result.profile_keys[position]}, sketch.id)
        built = graph.inserting(len(graph.features), [extrude])
        self.assertAlmostEqual(built.latest_solid.volume, 5. * profile.area)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'section.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), built.to_data())

    def test_wrapped_overlap_and_full_circle_reject_atomically_not_just_by_endpoints(self):
        path = rectangle()
        with self.assertRaisesRegex(ValueError, 'not contour edges'):
            fit_mesh_section_batch((path,), (request(3, 1, tolerance=100.), request(0, 1)))
        with self.assertRaisesRegex(ValueError, 'not contour edges'):
            fit_mesh_section_batch((path,), (request(1, 2), request(1, 2)))
        angles = np.linspace(0., 2.*np.pi, 25)
        ring = np.column_stack((np.cos(angles), np.sin(angles)))
        ring[-1] = ring[0]
        with self.assertRaisesRegex(ValueError, 'not contour edges'):
            fit_mesh_section_batch((ring,), (request(0, 1), request(0, 1, kind='circle')))
        with self.assertRaisesRegex(ValueError, '1 and 24'):
            fit_mesh_section_batch((path,), [request(0, 1)] * 25)
        with self.assertRaisesRegex(ValueError, 'valid mesh section contour'):
            fit_mesh_section_batch((path,), [request(0, 1, contour=1)])

    def test_mixed_arc_and_line_share_only_their_actual_contour_vertex(self):
        angles = np.linspace(0., np.pi/2., 13)
        arc = np.column_stack((4.*np.cos(angles), 4.*np.sin(angles)))
        contour = np.vstack(([0., 0.], arc, [0., 0.]))
        datum, sketch = mesh_section_features('Arc and lines', 'XZ', 2., (contour,),
                                             requests=[request(0,1), request(1,13,kind='arc'),
                                                       request(13,0)])
        entries = sketch.parameters['entities'][1:]
        self.assertEqual([x['type'] for x in entries], ['line', 'arc', 'line'])
        self.assertEqual(entries[0]['points'][1], entries[1]['points'][0])
        self.assertEqual(entries[2]['points'][0], entries[1]['points'][1])
        profile, = FeatureGraph([datum, sketch]).results[sketch.id].profiles
        self.assertAlmostEqual(profile.area, 4. * np.pi)

    def test_widget_fit_list_removes_and_invalidates_only_when_the_plane_changes(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        source = prism_fixture(bores=())
        calls = []
        preview = []
        dialog = MeshSectionDialog(None, source, 'mm', lambda text: text,
                                   lambda opts: (calls.append(opts) or (rectangle(),)),
                                   show_world_preview=lambda *args: preview.append(args))
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.show()
        self.app.processEvents()
        dialog.preview()
        dialog.fit_kind.setCurrentIndex(dialog.fit_kind.findData('line'))
        dialog.pick_last.click()
        self.assertIsNotNone(dialog.view.pick_points)
        x, y = dialog.view.transform()(rectangle()[1])
        QtTest.QTest.mouseClick(dialog.view, QtCore.Qt.LeftButton, pos=QtCore.QPoint(round(x), round(y)))
        self.assertEqual(dialog.last.value(), 2)
        self.assertFalse(dialog.pick_last.isChecked())
        self.assertTrue(dialog.add_fit.isEnabled())
        dialog.add_fit.click()
        self.assertEqual(len(dialog.fit_requests), 1)
        self.assertEqual(len(dialog.view.saved_paths), 1)
        dialog.add_fit.click()
        self.assertIn('not contour edges', dialog.status.text())
        self.assertEqual(len(dialog.fit_requests), 1)
        dialog.first.setValue(2)
        dialog.last.setValue(3)
        dialog.add_fit.click()
        self.assertEqual(len(dialog.fit_requests), 2)
        dialog.preview()
        self.assertEqual(len(dialog.fit_requests), 2)
        self.assertEqual(len(calls), 1)
        dialog.remove_fit.click()
        self.assertEqual(len(dialog.fit_requests), 1)
        dialog.fit_kind.setCurrentIndex(0)
        self.assertIn('OK saves the curves in the fit list', dialog.status.text())
        dialog.offset.setValue(dialog.offset.value() + 1.)
        self.assertEqual(dialog.fit_requests, ())
        self.assertFalse(dialog.view.saved_paths)
        self.assertEqual(preview[-1], (None, None))
