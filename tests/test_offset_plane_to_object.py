"""Offset To Object follows a named target without changing the source frame."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.construction_geometry import OFFSET_TO_OBJECT, has_v43_construction_manifest
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    source = Feature.create('Tilted source', 'datum_plane',
                            {'origin': [7., 8., 9.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    target_frame = Feature.create('Datum for the target sketch', 'datum_plane', {'origin': [0., 0., 'target_z']})
    point = Feature.create('Named reference', 'planar_sketch',
                           {'points': {'mark': [21., 3.]}, 'entities': []}, target_frame.id)
    moved = Feature.create('To Object', 'datum_plane', {
        'method': OFFSET_TO_OBJECT,
        'references': [{'kind': 'plane', 'feature_id': source.id},
                       {'kind': 'sketch_point', 'feature_id': point.id, 'name': 'mark'}],
        'offset': 'gap',
    })
    profile = Feature.create('Sector layout', 'rectangle_sketch', {'width': 4., 'height': 5.}, moved.id)
    solid = Feature.create('Pad', 'extrude', {'distance': 3.}, profile.id)
    return (source, target_frame, point, moved, profile, solid), FeatureGraph(
        [source, target_frame, point, moved, profile, solid], {'gap': -2., 'target_z': 26.})


class OffsetPlaneToObjectTest(unittest.TestCase):
    def test_signed_normal_station_follows_target_and_preserves_dependents(self):
        (source, _, point, moved, profile, solid), graph = design()
        self.assertEqual(feature_dependencies(moved), {source.id, point.id})
        before = graph.results[moved.id]
        basis = graph.results[source.id]
        normal = np.asarray(tuple(basis.z_dir))
        shift = np.asarray(tuple(before.origin - basis.origin))
        self.assertAlmostEqual((before.origin - (21., 3., 26.)).dot(before.z_dir), -2.)
        np.testing.assert_allclose(shift, np.dot(shift, normal) * normal, atol=1e-10)
        np.testing.assert_allclose(tuple(before.x_dir), tuple(basis.x_dir), atol=1e-12)
        np.testing.assert_allclose(tuple(before.z_dir), tuple(basis.z_dir), atol=1e-12)
        volume = graph.latest_solid.volume
        names = graph.body_names[solid.id]
        prior_solid_center = graph.latest_solid.center()
        graph.set_parameters({'gap': -2., 'target_z': 37.})
        after = graph.results[moved.id]
        self.assertAlmostEqual((after.origin - (21., 3., 37.)).dot(after.z_dir), -2.)
        self.assertAlmostEqual((after.origin - before.origin).dot(after.z_dir), 11. / np.sqrt(2.))
        np.testing.assert_allclose(tuple(graph.latest_solid.center() - prior_solid_center),
                                   tuple(after.origin - before.origin), atol=1e-8)
        self.assertEqual(graph.features[-2].id, profile.id)
        self.assertEqual(graph.body_names[solid.id], names)
        self.assertAlmostEqual(volume, 60.)
        self.assertAlmostEqual(graph.latest_solid.volume, volume)

    def test_rejects_coordinate_fallback_and_suppresses_dependents_with_missing_target(self):
        (_, _, point, moved, profile, solid), graph = design()
        before = graph.to_data()
        params = dict(moved.parameters)
        params['references'] = [params['references'][0], {'kind': 'coordinates', 'point': [0, 0, 0]}]
        with self.assertRaisesRegex(ValueError, 'associative point'):
            graph.replacing(replace(moved, parameters=params))
        self.assertEqual(graph.to_data(), before)
        suppressed = graph.with_suppression([point.id], True)
        for feature in (moved, profile, solid):
            self.assertIn(feature.id, suppressed.blocked)

    def test_exact_snapshot_version_covers_live_and_undo_only_records(self):
        (source, *_), graph = design()
        old = FeatureGraph([source])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'offset.fcad'
            save_snapshot(filename, None, [], [], feature_graph=old,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 43)
            self.assertTrue(has_v43_construction_manifest(manifest))
            result = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(result[-1]['undo'], [graph.to_data()])
            manifest['version'] = 42
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'associative construction'):
                load_snapshot(filename, include_feature_graph=True, include_graph_history=True)


class OffsetPlaneNativeTest(unittest.TestCase):
    def test_native_panel_previews_target_edits_formula_and_keeps_one_undo(self):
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
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: (
            owner.operation_content.layout().addWidget(dialog), owner.operation_panel.show())
        owner.panel_inputs = PanelInputs(owner)
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        (source, target_frame, point, *_), _ = design()
        baseline = FeatureGraph([source, target_frame, point], {'gap': -2., 'target_z': 26.})
        manager.install_parametric_graph(baseline)
        manager.show_browser_sketch(point.id)
        plotter.camera.position = (30., -30., 80.)
        plotter.camera.focal_point = (15., 3., 22.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 35.
        plotter.show(auto_close=False)
        camera = plotter.camera_position

        def screen(world):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            return np.asarray(renderer.GetDisplayPoint()[:2])

        def run(*, apply, editing=None, distance='gap'):
            errors, widgets = [], []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                widgets.append(dialog)
                try:
                    self.assertTrue(manager.interaction_locked)
                    self.assertIs(manager.parametric_graph, dialog.original)
                    if editing is None:
                        dialog.choose(dialog.base, {'kind': 'plane', 'feature_id': source.id}, 'Tilted')
                        dialog.extent.setCurrentIndex(1)
                        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                        dialog.pick_target.click()
                        cursor = screen((21., 3., 26.))
                        plotter.iren.interactor.SetEventPosition(*map(round, cursor))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        self.assertEqual(dialog.target.currentData(),
                                         {'kind': 'sketch_point', 'feature_id': point.id, 'name': 'mark'})
                        grip = dialog.badges.bounds('offset').center()
                        cursor = np.asarray([grip.x(), grip.y()])
                        plotter.iren.interactor.SetEventPosition(*map(round, cursor))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        origin = dialog.plane.origin
                        delta = screen(origin + dialog.plane.z_dir * 3.) - screen(origin)
                        plotter.iren.interactor.SetEventPosition(*map(round, cursor + delta))
                        manager.operation_scene_release()
                        self.assertAlmostEqual(dialog.distance.value(), 3., delta=.28)
                    else:
                        self.assertEqual(dialog.extent.currentData(), OFFSET_TO_OBJECT)
                        self.assertEqual(dialog.distance.stored_expression(), 'gap')
                    self.assertTrue(dialog.distance.apply_input(distance))
                    dialog.update_preview()
                    self.assertIsNotNone(dialog.preview)
                    self.assertFalse(dialog.preview.GetPickable())
                    self.assertFalse(dialog.preview.GetUseBounds())
                    self.assertEqual(plotter.camera_position, camera)
                    self.assertIs(manager.parametric_graph, dialog.original)
                    if apply:
                        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    else:
                        dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(drive)
            timer.start(0)
            result = owner.open_offset_plane(editing=editing)
            timer.stop()
            for dialog in widgets:
                dispose_viewport_test_widget(dialog)
            if errors:
                raise errors[0]
            self.assertEqual(result, apply)
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)
            self.assertIsNone(manager.operation_scene_hover)
            self.assertIsNone(manager.operation_scene_release)
            self.assertEqual(plotter.camera_position, camera)

        run(apply=False)
        self.assertIs(manager.parametric_graph, baseline)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.parameters['offset'], 'gap')
        self.assertEqual(len(manager.graph_undo), 1)
        run(apply=True, editing=feature, distance='gap + 3')
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['offset'], 'gap + 3')
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())
        owner.report_status.assert_not_called()
        app.processEvents()
