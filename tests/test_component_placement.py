"""Exact component translation rejects stale occurrence ancestry and ownership."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import numpy as np
from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.component_commands import TranslateComponentDialog
from UI.main.component_position_preview import ComponentPositionPreview
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.view_controls import cube_navigation_allowed
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.component_graph import new_component_parameters
from UI.model.canvas_image import CanvasImage
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.component_placement import PLACEMENT_KIND, placement_pose, prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import _write_shape, load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody, planar_face_reference
from UI.model.timeline_move import insert_timeline_move


def fixture():
    previous = None
    primitives = []
    for index, x in enumerate((-28, 0, 28)):
        item = Feature.create(f'Body {index}', 'primitive',
                              {'type': 'box', 'position': [x, 0, 0],
                               'dimensions': [8 + index, 8, 11]}, previous)
        previous = item.id
        primitives.append(item)
    graph = FeatureGraph(primitives)
    names = graph.body_names[previous]
    component = Feature.create('Create part', 'component_create', new_component_parameters('Fixture'))
    ownership = Feature.create('Ownership', 'component_assign',
                               {'destination': component.id, 'body_ids': [names[0], names[2]]}, previous)
    return graph.inserting(len(graph.features), (component, ownership)), component, ownership


def placed(graph, component, offset):
    source, args = prepare_placement(graph, component.id, offset)
    feature = Feature.create('Translate Component', PLACEMENT_KIND, args, source)
    return graph.inserting(len(graph.features), (feature,)), feature


class ComponentPlacementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_dialog_moves_exact_aggregate_body_ids_picks_and_undo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True, window_size=(640, 420))
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        baseline, component, _ = fixture()
        manager.install_parametric_graph(baseline)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.command_requested.connect(owner.run_browser_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        original = list(baseline.latest_solid.solids())
        initial_source = scene.actors['main_part']
        initial_clip = scene.camera.GetClippingRange()
        undo_count = len(manager.graph_undo)
        names = baseline.body_names[baseline.latest_solid_id]
        translation = (5, 23, 3)
        errors = []

        def accept():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, TranslateComponentDialog)
                self.assertEqual(dialog.capture.text(), 'Capture Position')
                self.assertFalse(dialog.capture.isEnabled())
                dialog.fields[0].setValue(12)
                first_actor = dialog.preview.display.actors['moving']
                first_mesh = first_actor.GetMapper().GetInput()
                self.assertFalse(first_actor.GetPickable())
                self.assertFalse(initial_source.GetVisibility())
                dialog.fields[1].setValue(9)
                self.assertIs(first_actor, dialog.preview.display.actors['moving'])
                self.assertIs(first_mesh, first_actor.GetMapper().GetInput())
                np.testing.assert_allclose(first_actor.GetMatrix().MultiplyPoint((0., 0., 0., 1.))[:3],
                                           (12., 9., 0.), atol=1.e-8)
                self.assertIs(manager.parametric_graph, baseline)
                self.assertIs(manager.current_part, baseline.latest_solid)
                self.assertEqual(len(manager.graph_undo), undo_count)
                dialog.revert.click()
                self.assertEqual(dialog.offsets(), (0., 0., 0.))
                self.assertFalse(dialog.capture.isEnabled())
                self.assertTrue(initial_source.GetVisibility())
                self.assertEqual(scene.camera.GetClippingRange(), initial_clip)
                self.assertFalse(any(name.startswith('fluent_component_position_') for name in scene.actors))
                for field, value in zip(dialog.fields, translation, strict=True):
                    field.setValue(value)
                self.assertIn('5, 23, 3', dialog.preview_position.text())
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        row = browser.groups['Components'].child(0)
        menu = browser._component_placement_menu(row)
        action = next(action for action in menu.actions() if action.text() == 'Translate Component…')
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, accept)
            action.trigger()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        moved = manager.parametric_graph
        self.assertEqual(moved.features[-1].name, 'Capture Position')
        self.assertNotEqual(moved.latest_solid_id, baseline.latest_solid_id)
        self.assertEqual(moved.body_names[moved.latest_solid_id], names)
        result = list(manager.current_part.solids())
        self.assertAlmostEqual(manager.current_part.volume, baseline.latest_solid.volume)
        self.assertTrue(result[1].is_same(original[1]))
        self.assertEqual(_write_shape(result[1]), _write_shape(original[1]))
        for index, body in enumerate(result):
            vector = translation if index in (0, 2) else (0, 0, 0)
            np.testing.assert_allclose(tuple(body.center()), np.array(tuple(original[index].center())) + vector,
                                       atol=1.e-8)
        scene.camera.position = (0, 13, 120)
        scene.camera.focal_point = (0, 13, 0)
        scene.camera.up = (0, 1, 0)
        scene.camera.parallel_projection = True
        scene.camera.parallel_scale = 31
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        actor = scene.actors['main_part']
        owners = manager._cached_solid_topology()[1]
        face_ids = actor.GetMapper().GetInputDataObject(0, 0).GetCellData().GetArray('face_id')
        picker = vtkCellPicker()
        picker.SetTolerance(.000001)
        picker.PickFromListOn()
        picker.AddPickList(actor)

        def pick(point):
            scene.renderer.SetWorldPoint(*point, 1)
            scene.renderer.WorldToDisplay()
            x, y, _ = scene.renderer.GetDisplayPoint()
            if picker.Pick(x, y, 0, scene.renderer):
                return names[owners[face_ids.GetValue(picker.GetCellId())]]

        for index, body in enumerate(result):
            self.assertEqual(pick(tuple(body.center())), names[index])
        self.assertIsNone(pick(tuple(original[0].center())))
        self.assertIsNone(pick(tuple(original[2].center())))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual([tuple(body.center()) for body in manager.current_part.solids()],
                         [tuple(body.center()) for body in original])
        self.assertTrue(manager.redo_solid())
        self.assertEqual([tuple(body.center()) for body in manager.current_part.solids()],
                         [tuple(body.center()) for body in result])

    def test_modal_preview_cancel_in_inches_preserves_existing_captured_pose(self):
        baseline, component, _ = fixture()
        captured, _ = placed(baseline, component, (25.4, 0., 0.))
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        manager = owner.action_manager = ActionManager(scene)
        manager.install_parametric_graph(captured, reset_history=True)
        manager.document_units = 'in'
        source_actor = scene.actors['main_part']
        old_clip = scene.camera.GetClippingRange()
        old_data = captured.to_data()
        occurrence = captured.results[component.id].occurrence.identity
        seen = []

        def place_and_cancel(dialog):
            dialog.fields[1].setValue(.5)
            self.assertEqual(dialog.offsets(), (0., 12.7, 0.))
            self.assertEqual(dialog.preview_position.text(), 'Preview placement offset XYZ: (1, 0.5, 0) in')
            self.assertFalse(source_actor.GetVisibility())
            self.assertTrue(dialog.capture.isEnabled())
            self.assertIs(manager.current_part, captured.latest_solid)
            seen.append(True)
            dialog.reject()
            return QtWidgets.QDialog.Rejected

        with patch.object(TranslateComponentDialog, 'exec', place_and_cancel):
            self.assertFalse(owner.run_browser_command('translate_component:' + occurrence))
        self.assertEqual(seen, [True])
        self.assertTrue(source_actor.GetVisibility())
        self.assertEqual(scene.camera.GetClippingRange(), old_clip)
        self.assertFalse(any(name.startswith('fluent_component_position_') for name in scene.actors))
        self.assertEqual(captured.to_data(), old_data)
        self.assertFalse(manager.graph_undo or manager.graph_redo)

    def test_preview_cannot_capture_hidden_or_stale_target(self):
        baseline, component, _ = fixture()
        newer, _ = placed(baseline, component, (0., 4., 0.))
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(baseline, reset_history=True)
        original = scene.actors['main_part']
        original.SetVisibility(False)
        preview = ComponentPositionPreview(manager, baseline, (0, 2))
        dialog = TranslateComponentDialog('Fixture', 'mm', (0., 0., 0.), preview=preview)
        self.addCleanup(dialog.deleteLater)
        dialog.fields[0].setValue(10.)
        self.assertFalse(dialog.capture.isEnabled())
        self.assertIn('Show the component', dialog.preview_position.text())
        self.assertFalse(original.GetVisibility())
        original.SetVisibility(True)
        dialog.refresh()
        self.assertTrue(dialog.capture.isEnabled())
        manager.install_parametric_graph(newer, preserve_camera=True)
        dialog.accept()
        self.assertFalse(dialog.capture.isEnabled())
        self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        self.assertIs(manager.parametric_graph, newer)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(any(name.startswith('fluent_component_position_') for name in scene.actors))

    def test_contact_preview_stops_without_changing_the_requested_offsets(self):
        from UI.model.component_contact import ContactMotion

        preview = Mock()
        preview.current.return_value = True
        preview.update.return_value = True
        contact = Mock()
        contact.resolve.return_value = ContactMotion((2., 0., 0.), 'fixture')
        dialog = TranslateComponentDialog('Fixture', 'mm', (0., 0., 0.), preview=preview, contact=contact)
        self.addCleanup(dialog.deleteLater)
        dialog.fields[0].setValue(10.)
        self.assertEqual(dialog.entered_offsets(), (10., 0., 0.))
        self.assertEqual(dialog.displayed_offset, (2., 0., 0.))
        self.assertIn('Position limited by contact XYZ: (2, 0, 0)', dialog.preview_position.text())
        preview.update.assert_called_with((2., 0., 0.), render=True)
        self.assertTrue(dialog.capture.isEnabled())
        contact.resolve.return_value = ContactMotion((0., 0., 0.), 'fixture')
        dialog.refresh()
        self.assertFalse(dialog.capture.isEnabled())
        self.assertTrue(dialog.revert.isEnabled())

    def test_embedded_local_axes_drag_uses_prior_rotation_and_rebuilds_after_reopen(self):
        from UI.model.component_placement import (
            RIGID_POSITION_SET_KIND, placement_world_transform, prepare_position_set, rigid_arguments,
        )
        from UI.model.component_rigid_motion import RootRigidMotion
        from test_parts_list import host_viewport_forms

        graph, component, _ = fixture()
        occurrence = graph.results[component.id].occurrence.identity
        plan = prepare_position_set(graph, [occurrence], allow_single=True)
        args = rigid_arguments(plan, [RootRigidMotion(rotation=(0, 0, 90))])
        turn = Feature.create('Rotate Fixture', RIGID_POSITION_SET_KIND, args, plan.source)
        rotated = graph.inserting(len(graph.features), [turn])
        class View(QtWidgets.QWidget):
            def __getattr__(self, name):
                return getattr(self.__dict__.get('native'), name)

            def render(self):
                self.native.render()

        scene = View()
        scene.resize(640, 500)
        ratio = scene.devicePixelRatioF()
        scene.native = pv.Plotter(off_screen=True, window_size=(round(640 * ratio), round(500 * ratio)))
        self.addCleanup(scene.native.close)
        self.addCleanup(scene.close)
        scene.show()
        self.app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        owner.action_manager = manager = ActionManager(scene)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.update_tool_state = Mock()
        owner.report_status = Mock()
        owner.shortcuts = []
        manager.install_parametric_graph(rotated, reset_history=True)
        manager.move_increments = {'enabled': True, 'distance_mm': 1., 'angle_deg': 5.}
        scene.native.camera_position = [(0., 0., 150.), (0., 0., 0.), (0., 1., 0.)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(47.)
        scene.native.show(auto_close=False)
        browser = owner.model_browser = ModelBrowser()
        self.addCleanup(browser.close)
        browser.command_requested.connect(owner.run_browser_command)
        browser.refresh(manager)
        row = browser.groups['Components'].child(0)
        menu = browser._component_placement_menu(row)
        action = next(a for a in menu.actions() if a.text() == 'Translate Component…')
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            action.trigger()
            dialog = owner.active_operation_dialog
            self.assertIsInstance(dialog, TranslateComponentDialog)
            self.assertFalse(dialog.isWindow())
            self.assertTrue(manager.interaction_locked)
            dialog.fields[1].setValue(5.)
            dialog.axes.setCurrentIndex(dialog.axes.findData(True))
            self.assertIsNotNone(dialog.handles)
            np.testing.assert_allclose(dialog.entered_offsets(), (5., 0., 0.), atol=1e-8)
            np.testing.assert_allclose(dialog.offsets(), (0., 5., 0.), atol=1e-8)
            hit = dialog.handles.native.hit_filter
            np.testing.assert_allclose(dialog.handles.native.basis[0], (0., 1., 0.), atol=1e-8)

            def screen(point):
                x, y = hit.project(point)
                return QtCore.QPoint(round(x / ratio), round(scene.height() - y / ratio))

            def drag(key, start, delta):
                QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=screen(start))
                self.assertEqual(hit.active, key)
                QtTest.QTest.mouseMove(scene, screen(start + delta))
                QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=screen(start + delta))
                self.assertIsNone(hit.active)

            dialog.revert.click()
            drag('X', np.mean(hit.segments['X'], axis=0), np.asarray([0., 8., 0.]))
            np.testing.assert_allclose(dialog.entered_offsets(), (8., 0., 0.), atol=1e-8)
            drag('XY', hit.quads['XY'].mean(axis=0), np.asarray([-3., 2., 0.]))
            np.testing.assert_allclose(dialog.entered_offsets(), (10., 3., 0.), atol=1e-8)
            np.testing.assert_allclose(dialog.offsets(), (-3., 10., 0.), atol=1e-8)
            # Back in the root frame the very same staged placement is retained.
            dialog.axes.setCurrentIndex(dialog.axes.findData(False))
            np.testing.assert_allclose(dialog.entered_offsets(), (-3., 10., 0.), atol=1e-8)
            dialog.axes.setCurrentIndex(dialog.axes.findData(True))
            hit = dialog.handles.native.hit_filter
            dialog.revert.click()
            drag('X', np.mean(hit.segments['X'], axis=0), np.asarray([0., 8., 0.]))
            self.assertIn(', 8, 0', dialog.preview_position.text())
            moving = dialog.preview.display.actors['moving']
            np.testing.assert_allclose(moving.GetMatrix().MultiplyPoint((0., 0., 0., 1.))[:3],
                                       (0., 8., 0.), atol=1e-8)
            self.assertIs(manager.parametric_graph, rotated)
            dialog.capture.click()
            warning.assert_not_called()
        moved = manager.parametric_graph
        self.assertEqual(moved.features[-1].parameters['space'], 'component')
        self.assertEqual(moved.features[-1].parameters['translation'], [8., 0., 0.])
        for i, (a, b) in enumerate(zip(rotated.latest_solid.solids(), moved.latest_solid.solids(), strict=True)):
            if i in plan.members[0].indices:
                np.testing.assert_allclose(tuple(b.center() - a.center()), (0., 8., 0.), atol=1e-7)
            else:
                self.assertTrue(a.is_same(b))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), rotated.to_data())
        self.assertTrue(manager.redo_solid())
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'Local.fcad'
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 97)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            with ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = 74
            with ZipFile(path, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else data)
            with self.assertRaisesRegex(ValueError, 'component-axis translation'):
                load_snapshot(path, include_feature_graph=True)
        restored.edit(turn.id, parameters=rigid_arguments(plan, [RootRigidMotion(rotation=(0, 0, 180))]))
        _, frame = placement_world_transform(restored.features, restored.results, restored.latest_solid_id, occurrence)
        np.testing.assert_allclose(tuple(frame.position), (-8., 0., 0.), atol=1e-7)

    def test_embedded_component_move_uses_native_axis_and_plane_drags_in_inches(self):
        class View(QtWidgets.QWidget):
            def __getattr__(self, name):
                return getattr(self.__dict__.get('native'), name)

            def render(self):
                self.native.render()

        scene = View()
        scene.resize(640, 500)
        ratio = scene.devicePixelRatioF()
        scene.native = pv.Plotter(off_screen=True, window_size=(round(640 * ratio), round(500 * ratio)))
        self.addCleanup(scene.native.close)
        self.addCleanup(scene.close)
        scene.show()
        self.app.processEvents()
        manager = ActionManager(scene)
        graph, component, _ = fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.document_units = 'in'
        # One pointer increment equals .1 inch in the fields.
        manager.move_increments = {'enabled': True, 'distance_mm': 2.54, 'angle_deg': 5.}
        scene.native.camera_position = [(0., 0., 150.), (0., 0., 0.), (0., 1., 0.)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(47.)
        scene.native.show(auto_close=False)

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_panel).addWidget(owner.operation_content)
        QtWidgets.QVBoxLayout(owner.operation_content)
        def show_panel(dialog):
            dialog.setParent(owner.operation_content, QtCore.Qt.Widget)
            owner.operation_content.layout().addWidget(dialog)
            owner.window.show()
            dialog.show()
        owner.show_operation_panel = show_panel
        owner.update_tool_state = Mock()
        owner.report_status = Mock()
        owner.shortcuts = []
        occurrence = graph.results[component.id].occurrence.identity
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.assertTrue(owner.run_browser_command('translate_component:' + occurrence))
            dialog = owner.active_operation_dialog
            self.assertFalse(dialog.isWindow())
            self.assertTrue(manager.interaction_locked)
            self.assertTrue(cube_navigation_allowed(owner))
            self.assertFalse(dialog.capture.isEnabled())
            handle = dialog.handles.native
            hit = handle.hit_filter

            def ui(point):
                x, y = hit.project(point)
                return QtCore.QPoint(round(x / ratio), round(scene.height() - y / ratio))

            def drag(key, start, delta):
                QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=ui(start))
                self.assertEqual(hit.active, key)
                QtTest.QTest.mouseMove(scene, ui(start + delta))
                QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(start + delta))
                self.assertIsNone(hit.active)

            drag('X', np.mean(hit.segments['X'], axis=0), np.asarray([5.08, 0., 0.]))
            self.assertAlmostEqual(dialog.fields[0].value(), .2)
            self.assertEqual(dialog.fields[1].value(), 0.)
            moving_actor = dialog.preview.display.actors['moving']
            drag('XY', hit.quads['XY'].mean(axis=0), np.asarray([2.54, 5.08, 0.]))
            self.assertAlmostEqual(dialog.fields[0].value(), .3)
            self.assertAlmostEqual(dialog.fields[1].value(), .2)
            self.assertEqual(dialog.fields[2].value(), 0.)
            self.assertIs(dialog.preview.display.actors['moving'], moving_actor)
            self.assertIs(manager.parametric_graph, graph)
            self.assertFalse(manager.graph_undo)
            dialog.capture.click()
            warning.assert_not_called()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertFalse(manager.interaction_locked)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertNotIn('move_axis_X', getattr(scene, '_fluent_arrow_actors', {}))
        new = manager.current_part.solids()
        old = graph.latest_solid.solids()
        for index in (0, 2):
            np.testing.assert_allclose(tuple(new[index].center() - old[index].center()), (7.62, 5.08, 0.), atol=1.e-8)
        self.assertTrue(new[1].is_same(old[1]))
        captured = manager.parametric_graph
        self.assertTrue(owner.run_browser_command('translate_component:' + occurrence))
        dialog = owner.active_operation_dialog
        dialog.fields[2].setValue(.25)
        dialog.finish_move_drag()
        self.assertTrue(dialog.capture.isEnabled())
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIs(manager.parametric_graph, captured)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(scene.actors['main_part'].GetVisibility())

    def test_stale_pose_ownership_history_and_unsupported_ancestry(self):
        graph, component, ownership = fixture()
        occurrence = graph.results[component.id].occurrence.identity
        first, event = placed(graph, component, (0, 18, 0))
        second, next_event = placed(first, component, (2, 0, 0))
        self.assertEqual(next_event.parameters['prior'], event.id)
        self.assertEqual(placement_pose(second.features, second.results, second.latest_solid_id, occurrence),
                         (next_event.id, (2., 18., 0.)))

        # A later, successful solid-producing branch consumes the exact old
        # input. Earlier placement still exists, but it is not on this branch.
        source = graph.latest_solid_id
        names = graph.body_names[source]
        root = solid_body_reference(list(graph.latest_solid.solids()), names, 1)
        alternate = Feature.create('Alternative', 'move', {'translation': [0, -6, 0], 'body_targets': [root]}, source)
        branch = first.inserting(len(first.features), (alternate,))
        self.assertIn(event.id, branch.results)
        self.assertEqual(placement_pose(branch.features, branch.results, alternate.id, occurrence), (None, (0., 0., 0.)))
        _, fields = prepare_placement(branch, component.id, (0., 5., 0.))
        stale = Feature.create('Stale origin', PLACEMENT_KIND, {**fields, 'prior': event.id}, alternate.id)
        rejected = branch.inserting(len(branch.features), (stale,))
        self.assertIn('no longer on this aggregate branch', rejected.blocked[stale.id])
        self.assertIs(rejected.latest_solid, branch.latest_solid)
        wrong_source = Feature.create('Stale source', PLACEMENT_KIND, fields, source)
        rejected = branch.inserting(len(branch.features), (wrong_source,))
        self.assertIn('current solid aggregate', rejected.blocked[wrong_source.id])
        correct, last = placed(branch, component, (0., 5., 0.))
        self.assertEqual(placement_pose(correct.features, correct.results, last.id, occurrence), (last.id, (0., 5., 0.)))

        altered = replace(ownership, parameters={**ownership.parameters, 'body_ids': [names[0]]})
        ownership_changed = first.replacing(altered)
        self.assertIn('ownership changed', ownership_changed.blocked[event.id])
        self.assertIs(ownership_changed.latest_solid, graph.latest_solid)
        with self.assertRaisesRegex(ValueError, 'reorder'):
            first.reorder(event.id, len(first.features) - 2)
        with self.assertRaisesRegex(ValueError, 'before a component placement'):
            insert_timeline_move(first, 3, (0, 2, 0))

        scale = Feature.create('Unaudited ancestry', 'scale', {'factor': 2}, source)
        unsupported = graph.inserting(len(graph.features), (scale,))
        with self.assertRaisesRegex(ValueError, 'does not yet support scale'):
            prepare_placement(unsupported, component.id, (2., 0., 0.))

    def test_v6_roundtrip_including_redo_only_and_rejected_downgrade(self):
        graph, component, _ = fixture()
        moved, step = placed(graph, component, (3, 4, 5))
        with tempfile.TemporaryDirectory() as directory:
            name = Path(directory) / 'Placed.fcad'
            save_snapshot(name, moved.latest_solid, [], [], feature_graph=moved)
            with ZipFile(name) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 6)
                broken = Path(directory) / 'Wrong-Version.fcad'
                with ZipFile(broken, 'w') as altered:
                    for key in archive.namelist():
                        altered.writestr(key, json.dumps({**manifest, 'version': 4}) if key == 'manifest.json'
                                         else archive.read(key))
            with self.assertRaisesRegex(ValueError, 'placement data version'):
                load_snapshot(broken, include_feature_graph=True)
            exact, _, _, loaded = load_snapshot(name, include_feature_graph=True)
            self.assertEqual(loaded.body_names[step.id], moved.body_names[step.id])
            self.assertEqual([tuple(item.center()) for item in exact.solids()],
                             [tuple(item.center()) for item in moved.latest_solid.solids()])
            save_snapshot(name, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [moved.to_data()]})
            with ZipFile(name) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 6)
            _, _, _, base, history = load_snapshot(name, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(base.latest_solid_id, graph.latest_solid_id)
            self.assertEqual(FeatureGraph.from_data(history['redo'][0]).latest_solid_id, step.id)

    def test_v6_preserves_exact_surface_mesh_and_canvas(self):
        graph, component, _ = fixture()
        moved, step = placed(graph, component, (3, 4, 5))
        solid = moved.latest_solid
        face_index = next(index for index, face in enumerate(solid.faces()) if face.normal_at().Z > .9)
        source, reference = planar_face_reference(moved, face_index)
        skin = Feature.create('Surface', 'offset_surface', {'face': reference, 'distance': 2}, source)
        project = moved.inserting(len(moved.features), (skin,))
        mesh = MeshBody('b' * 32, 'Scan', TriangleGeometry(
            np.asarray([(0, 1, 2), (3, 1, 2), (0, 4, 2)], dtype='<f8').tobytes(),
            np.asarray([(0, 1, 2)], dtype='<u4').tobytes()))
        with tempfile.TemporaryDirectory() as directory:
            raster = Path(directory) / 'reference.png'
            Image.new('RGB', (12, 8)).save(raster)
            canvas = CanvasImage.from_path(raster)
            name = Path(directory) / 'Mixed.fcad'
            save_snapshot(name, project.latest_solid, [], [], feature_graph=project, meshes=(mesh,), canvas_image=canvas)
            with ZipFile(name) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 6)
            shape, _, _, result, meshes, image = load_snapshot(
                name, include_feature_graph=True, include_meshes=True, include_canvas_image=True)
            self.assertEqual(result.latest_solid_id, step.id)
            self.assertAlmostEqual(shape.volume, solid.volume)
            self.assertIsInstance(result.results[skin.id], SurfaceBody)
            self.assertEqual((meshes, image), ((mesh,), canvas))
