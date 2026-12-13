"""Local construction frames retain exact dependent axes and sketch orientation."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME, coordinate_frame


class UserCoordinateSystemTest(unittest.TestCase):
    def test_intrinsic_rotations_and_final_local_offsets_are_orthogonal(self):
        frame = coordinate_frame((4., 7., 8.), angles=(90., 0., 90.), offsets=(2., 3., 4.))
        np.testing.assert_allclose(tuple(frame.x_dir), (0., 0., 1.), atol=1e-9)
        np.testing.assert_allclose(tuple(frame.y_dir), (-1., 0., 0.), atol=1e-9)
        np.testing.assert_allclose(tuple(frame.z_dir), (0., -1., 0.), atol=1e-9)
        np.testing.assert_allclose(tuple(frame.origin), (1., 3., 10.), atol=1e-9)
        x_only = coordinate_frame((0., 0., 0.), x_direction=(0., 0., 1.))
        np.testing.assert_allclose(tuple(x_only.x_dir), (0., 0., 1.), atol=1e-9)
        with self.assertRaisesRegex(ValueError, 'cannot be parallel'):
            coordinate_frame((0., 0., 0.), x_direction=(0., 0., -1.), z_direction=(0., 0., 1.))

    def test_associative_origin_alignment_late_axis_and_v43_roundtrip(self):
        support = Feature.create('Side plane', 'datum_plane', {'origin': [7., 3., 4.], 'normal': [0., 1., 0.]})
        mark = Feature.create('Point sketch', 'planar_sketch',
                              {'points': {'mark': ['travel', 2.]}, 'entities': []}, support.id)
        origin_ref = {'kind': 'sketch_point', 'feature_id': mark.id, 'name': 'mark'}
        z_ref = {'kind': 'plane', 'feature_id': support.id, 'align': 'z'}
        frame = Feature.create('Fixture UCS', 'datum_plane', {
            'method': USER_FRAME, 'references': [origin_ref, z_ref],
            'offsets': [0., 0., 'lift'], 'angles': [0., 0., 90.]})
        axes = [Feature.create(f'Local {axis}', 'datum_axis', {
            'method': FRAME_AXIS, 'axis': axis, 'references': [{'kind': 'plane', 'feature_id': frame.id}],
        }) for axis in 'XYZ']
        sketch = Feature.create('Part', 'rectangle_sketch', {'width': 6., 'height': 9.}, frame.id)
        graph = FeatureGraph([support, mark, frame, *axes, sketch], {'lift': 2., 'travel': 6.})
        self.assertEqual(feature_dependencies(frame), {support.id, mark.id})
        before = graph.results[frame.id]
        point = graph.results[support.id].from_local_coords((6., 2., 0.))
        np.testing.assert_allclose(tuple(before.origin - point), (0., 2., 0.))
        for axis, vector in zip(axes, (before.x_dir, before.y_dir, before.z_dir), strict=True):
            self.assertEqual(feature_dependencies(axis), {frame.id})
            self.assertAlmostEqual(graph.results[axis.id].direction.dot(vector), 1.)
        graph.set_parameters({'lift': -2., 'travel': 6.})
        after = graph.results[frame.id]
        np.testing.assert_allclose(tuple(after.origin - before.origin), (0., -4., 0.))
        self.assertAlmostEqual(graph.results[sketch.id].center().Y, after.origin.Y)
        self.assertIn(axes[2].id, graph.with_suppression([support.id], True).blocked)

        with self.assertRaisesRegex(ValueError, 'world origin'):
            graph.replacing(replace(frame, parameters={**frame.parameters, 'references': [
                            {'kind': 'coordinates', 'point': [1., 0., 0.]}, z_ref]}))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'frame.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 43)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), graph.to_data())


class UserCoordinateSystemNativeTest(unittest.TestCase):
    def test_native_panel_picks_origin_edits_and_adds_reusable_axes_in_single_step(self):
        from unittest.mock import Mock

        import pyvista as pv
        from PySide6 import QtCore, QtWidgets

        from UI.main.content import LayoutManager
        from UI.main.panel_inputs import PanelInputs
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.operation_panel = QtWidgets.QFrame(owner.window)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: (
            owner.operation_content.layout().addWidget(dialog), owner.operation_panel.show())
        owner.panel_inputs = PanelInputs(owner)
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        point = Feature.create('Origin witness', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [5., 6., 7.]}]})
        datum = Feature.create('Guide', 'datum_plane', {'normal': [0., 0., 1.]})
        graph = FeatureGraph([point, datum], {'span': 2.})
        manager.install_parametric_graph(graph, allow_empty=True)
        manager.set_datum_plane_visible(point.id, True)
        plotter.camera.position = (30., -30., 80.)
        plotter.camera.focal_point = (5., 6., 7.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 20.
        plotter.show(auto_close=False)
        camera = plotter.camera_position

        def run(*, apply, editing=None):
            errors, widgets = [], []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                widgets.append(dialog)
                try:
                    self.assertTrue(manager.interaction_locked)
                    self.assertEqual(len(dialog.preview), 3)
                    self.assertTrue(all(not actor.GetPickable() for actor in dialog.preview))
                    if editing is None:
                        dialog.pickers['origin'].click()
                        renderer = plotter.renderer
                        renderer.SetWorldPoint(5., 6., 7., 1.)
                        renderer.WorldToDisplay()
                        x, y, _ = renderer.GetDisplayPoint()
                        plotter.iren.interactor.SetEventPosition(round(x), round(y))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        self.assertEqual(dialog.origin.currentData()['feature_id'], point.id)
                        dialog.z_direction.setCurrentIndex(1)
                        self.assertTrue(dialog.angles[2].apply_input('90'))
                        self.assertTrue(dialog.offsets[0].apply_input('span'))
                        dialog.update_preview()
                        np.testing.assert_allclose(tuple(dialog.frame.origin), (5., 8., 7.), atol=1e-8)
                        self.assertNotIn(0, dialog.badges.labels)
                        self.assertIs(manager.parametric_graph, graph)
                    else:
                        self.assertEqual(dialog.offsets[0].stored_expression(), 'span')
                        self.assertTrue(dialog.offsets[0].apply_input('span + 1'))
                        dialog.update_preview()
                    self.assertEqual(plotter.camera_position, camera)
                    if apply:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(drive)
            timer.start(0)
            result = owner.open_user_coordinate_system(editing=editing)
            timer.stop()
            for dialog in widgets:
                dispose_viewport_test_widget(dialog)
            if errors:
                raise errors[0]
            self.assertEqual(result, apply)
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)
            self.assertIsNone(manager.operation_scene_release)
            self.assertEqual(plotter.camera_position, camera)

        run(apply=False)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        entry = manager.parametric_graph.features[-1]
        actor = plotter.actors[manager.datum_actor_name(entry.id)]
        self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(), 3)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(owner.add_axes_from_user_frame(entry.id))
        self.assertFalse(owner.add_axes_from_user_frame(entry.id))
        self.assertEqual(len(manager.graph_undo), 2)
        axes = manager.parametric_graph.features[-3:]
        self.assertEqual([axis.parameters['axis'] for axis in axes], list('XYZ'))
        run(apply=True, editing=entry)
        self.assertEqual(len(manager.graph_undo), 3)
        changed = manager.parametric_graph
        for axis in axes:
            np.testing.assert_allclose(tuple(changed.results[axis.id].position), (5., 9., 7.), atol=1e-8)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].id, entry.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        owner.report_status.assert_not_called()
        app.processEvents()
