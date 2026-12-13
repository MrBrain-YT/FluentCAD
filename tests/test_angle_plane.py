"""Plane at Angle: a real hinge, signed normal offset and transactional editing."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.construction_geometry import ANGLE_PLANE
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    axis = Feature.create('Hinge', 'datum_axis', {'method': 'two_points', 'references': [
                          {'kind': 'coordinates', 'point': [-10., 0., 0.]},
                          {'kind': 'coordinates', 'point': [10., 0., 0.]}]})
    base = Feature.create('XY datum', 'datum_plane', {})
    graph = FeatureGraph([axis, base], {'turn': 90., 'gap': 4.})
    return axis, base, graph


class AnglePlaneTest(unittest.TestCase):
    def test_exact_rotation_and_offset_do_not_reinterpret_existing_angle_records(self):
        axis, base, initial = design()
        refs = [{'kind': 'datum_axis', 'feature_id': axis.id}, {'kind': 'plane', 'feature_id': base.id}]
        legacy = Feature.create('Old', 'datum_plane', {'method': 'angle', 'references': refs, 'angle': 'turn'})
        advanced = Feature.create('New', 'datum_plane', {'method': ANGLE_PLANE, 'references': refs,
                                                       'angle': 'turn', 'offset': 'gap'})
        graph = initial.inserting(2, [legacy, advanced])
        self.assertEqual(feature_dependencies(advanced), {axis.id, base.id})
        old, new = graph.results[legacy.id], graph.results[advanced.id]
        np.testing.assert_allclose(tuple(old.z_dir), (0., -1., 0.), atol=1e-10)
        np.testing.assert_allclose(tuple(new.z_dir), tuple(old.z_dir), atol=1e-10)
        self.assertAlmostEqual((new.origin - old.origin).dot(old.z_dir), 4.)
        self.assertAlmostEqual(new.x_dir.dot(graph.results[axis.id].direction), 1.)
        params = dict(advanced.parameters)
        crossing = Feature.create('Not containing axis', 'datum_plane', {'normal': [1., 0., 0.]})
        invalid_graph = initial.inserting(2, [crossing])
        params['references'] = [refs[0], {'kind': 'plane', 'feature_id': crossing.id}]
        with self.assertRaisesRegex(ValueError, 'must contain'):
            invalid_graph.inserting(3, [replace(advanced, parameters=params)])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'angle.fcad'
            for item, expected in ((initial.inserting(2, [legacy]), 1), (graph, 43)):
                save_snapshot(filename, None, [], [], feature_graph=item)
                with ZipFile(filename) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], expected)
                self.assertEqual(load_snapshot(filename, include_feature_graph=True)[-1].to_data(), item.to_data())


class AnglePlaneNativeTest(unittest.TestCase):
    def test_native_panel_drags_about_hinge_then_commit_and_edit_by_formula(self):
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
        axis, base, baseline = design()
        manager.install_parametric_graph(baseline, allow_empty=True)
        manager.set_datum_plane_visible(axis.id, True)
        plotter.camera.position = (70., -25., 38.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 21.
        plotter.show(auto_close=False)
        camera = plotter.camera_position

        def screen(world):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            return np.asarray(renderer.GetDisplayPoint()[:2], dtype=float)

        def run(*, apply, editing=None):
            errors, widgets = [], []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                widgets.append(dialog)
                try:
                    self.assertTrue(manager.interaction_locked)
                    if editing is None:
                        self.assertFalse(dialog.confirm.isEnabled())
                        dialog.pickers['axis'].click()
                        cursor = screen((0., 0., 0.))
                        plotter.iren.interactor.SetEventPosition(*map(round, cursor))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        self.assertEqual(dialog.axes.currentData()['feature_id'], axis.id)
                        by_xy = {'kind': 'plane', 'feature_id': base.id}
                        from UI.main.construction_pick import choose_reference
                        choose_reference(dialog.bases, by_xy, 'Base')
                        rect = dialog.badges.bounds('angle')
                        self.assertIsNotNone(rect)
                        handle = rect.center()
                        cursor = np.asarray([handle.x(), handle.y()])
                        plotter.iren.interactor.SetEventPosition(*map(round, cursor))
                        self.assertTrue(manager.operation_scene_click(), dialog.message.text())
                        used = dialog.drag[1]
                        hinge = dialog.drag[0]
                        turned = hinge.position + (used * 0.8660254037844386 + hinge.direction.cross(used) * .5)
                        plotter.iren.interactor.SetEventPosition(*map(round, screen(tuple(turned))))
                        manager.operation_scene_release()
                        self.assertAlmostEqual(dialog.angle.value(), 75., delta=2.2)
                        self.assertTrue(dialog.angle.apply_input('turn'))
                    else:
                        self.assertEqual(dialog.angle.stored_expression(), 'turn')
                        self.assertTrue(dialog.angle.apply_input('turn - 30'))
                    self.assertTrue(dialog.offset.apply_input('gap'))
                    dialog.update_preview()
                    self.assertIsNotNone(dialog.preview, dialog.message.text())
                    self.assertFalse(dialog.preview.GetPickable())
                    self.assertIs(manager.parametric_graph, dialog.original)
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
            result = owner.open_plane_at_angle(editing=editing)
            timer.stop()
            for dialog in widgets:
                dispose_viewport_test_widget(dialog)
            if errors:
                raise errors[0]
            self.assertEqual(result, apply)
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_release)
            self.assertEqual(plotter.camera_position, camera)

        run(apply=False)
        self.assertIs(manager.parametric_graph, baseline)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['angle'], 'turn')
        self.assertEqual(len(manager.graph_undo), 1)
        from unittest.mock import patch
        from UI.main.model_browser import ModelBrowser

        browser = owner.model_browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        menu = browser._object_menu(browser.object_rows[('datum', feature.id)])
        edit = next(action for action in menu.actions() if action.text() == 'Edit Feature')
        self.assertTrue(edit.isEnabled())
        with patch.object(owner, 'open_plane_at_angle', wraps=owner.open_plane_at_angle) as editor:
            # Exercise the actual browser route to the same editor without
            # leaving a second interactive panel open in this fixture.
            editor.side_effect = lambda *, editing: editing
            edit.trigger()
            self.assertEqual(editor.call_args.kwargs['editing'].id, feature.id)
        dispose_viewport_test_widget(menu)
        run(apply=True, editing=feature)
        updated = manager.parametric_graph.features[-1]
        self.assertEqual(updated.id, feature.id)
        self.assertEqual(updated.parameters['angle'], 'turn - 30')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['angle'], 'turn')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())
        owner.report_status.assert_not_called()
        app.processEvents()
