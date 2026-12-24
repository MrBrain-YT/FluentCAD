"""Actual native clicks place exactly one authored bend reference in the form."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.bezier_z_drag import camera_pose, project
from UI.main.sheet_line_bend_dialog import open_sheet_line_bend
from UI.main.sheet_line_scene_pick import BEND_LINE_GUIDES
from UI.model.document_mesh import MeshBody
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_ribbon import from_polydata
from test_sheet_line_bend import with_bend_line


class SheetLineBendViewportTest(unittest.TestCase):
    def test_selects_live_reference_with_overlap_occlusion_and_history(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        graph, base, first = with_bend_line(x=14., rotated=True)
        picked = replace(first, id=uuid4().hex, name='Selected precise reference',
                         parameters={**first.parameters, 'points': {'s': [25., 0.], 'e': [25., 20.]}})
        duplicate = replace(first, id=uuid4().hex, name='Overlapping authored reference')
        graph = graph.inserting(len(graph.features), [picked, duplicate])
        (edge_key, _), = graph.results[picked.id].projectable_curves
        plane = graph.results[base.input_id].plane
        normal = np.asarray(tuple(plane.z_dir))
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(), 'xcb')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work)/'preferences.ini'), QtCore.QSettings.IniFormat)
            window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, pane)
            window.setCentralWidget(pane)
            window.resize(1150, 760)
            window.show()
            window.activateWindow()
            view, manager, scene = owner.plotter, owner.action_manager, owner.mesh_scene
            manager.install_parametric_graph(graph, record=False)
            part = manager.current_part
            origin = np.asarray(tuple(plane.from_local_coords((20., 10., 0.))))

            def point(x, side):
                return np.asarray(tuple(plane.from_local_coords((x, 10., side))))

            blockers = tuple(MeshBody(uuid4().hex, f'Foreground {side}', from_polydata(
                pv.Cube(center=tuple(point(25., side)+normal*side*8.),
                        x_length=3., y_length=3., z_length=3.).triangulate())) for side in (-1., 1.))
            scene.install(blockers)
            unchanged, errors = scene.meshes, []

            def click(world):
                projected = project(view, world)
                self.assertIsNotNone(projected)
                x, y, _ = projected
                QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=QtCore.QPoint(round(x), round(y)))

            def drive(commit):
                dialog = owner.panel_inputs.active_dialog
                try:
                    selector = dialog.findChild(QtWidgets.QComboBox, 'sheetLineBendReference')
                    button = dialog.findChild(QtWidgets.QPushButton, 'sheetLineBendPickReference')
                    self.assertTrue(button.isVisible())
                    self.assertEqual(selector.count(), 3)
                    self.assertEqual(selector.currentData()[0], first.id)
                    side = -1. if commit else 1.
                    camera = origin + normal*side*110. + np.asarray(tuple(plane.x_dir))*6.
                    view.camera_position = [tuple(camera), tuple(origin), tuple(plane.y_dir)]
                    view.camera.parallel_projection = not commit
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    saved_pose = camera_pose(view)
                    selection = tuple(manager.selected_face_ids)
                    button.click()
                    guides = view.actors[BEND_LINE_GUIDES]
                    self.assertFalse(guides.GetPickable())
                    self.assertFalse(guides.GetUseBounds())
                    self.assertEqual(guides.GetMapper().GetInput().GetNumberOfLines(), 6)
                    click(point(14., side))
                    self.assertTrue(button.isChecked())
                    self.assertEqual(selector.currentData()[0], first.id)
                    cover = scene.actors[blockers[int(side > 0)].identity]
                    self.assertFalse(cover.GetPickable())
                    click(point(25., side))
                    self.assertTrue(button.isChecked())
                    self.assertEqual(selector.currentData()[0], first.id)
                    self.assertFalse(cover.GetPickable())
                    cover.SetVisibility(False)
                    view.render()
                    click(point(25., side))
                    self.assertFalse(button.isChecked())
                    self.assertNotIn(BEND_LINE_GUIDES, view.actors)
                    self.assertEqual(tuple(selector.currentData()), (picked.id, edge_key))
                    self.assertEqual(tuple(manager.selected_face_ids), selection)
                    self.assertEqual(camera_pose(view), saved_pose)
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertIs(manager.current_part, part)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    preview, = [b for b in buttons.buttons()
                                if buttons.buttonRole(b) == QtWidgets.QDialogButtonBox.ActionRole]
                    preview.click()
                    self.assertIn('sheet-line-bend-preview', view.actors)
                    self.assertIs(manager.parametric_graph, graph)
                    if not commit:
                        button.click()
                        self.assertNotIn('sheet-line-bend-preview', view.actors)
                        self.assertIn(BEND_LINE_GUIDES, view.actors)
                    action = QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    buttons.button(action).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False, True):
                    for cover in scene.actors.values():
                        cover.SetVisibility(True)
                    QtCore.QTimer.singleShot(100, lambda commit=commit: drive(commit))
                    changed = open_sheet_line_bend(owner)
                    if errors:
                        raise errors[0]
                    self.assertEqual(changed, commit)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertFalse(manager.interaction_locked)
                    self.assertNotIn(BEND_LINE_GUIDES, view.actors)
                    self.assertNotIn('sheet-line-bend-preview', view.actors)
                    self.assertIs(scene.meshes, unchanged)
                    if not commit:
                        self.assertIs(manager.parametric_graph, graph)
                result = manager.parametric_graph
                step = result.features[-1]
                self.assertEqual(step.input_id, base.id)
                self.assertEqual(step.parameters['line_sketch'], picked.id)
                self.assertEqual(step.parameters['line_edge'], edge_key)
                self.assertAlmostEqual(result.latest_solid.volume, part.volume)
                self.assertAlmostEqual(flat_pattern_input(result, step.id).develop(.5).bend_center, 25.)
                path = Path(work)/'Picked bend.fcad'
                save_snapshot(path, manager.current_part, [], [], feature_graph=result)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), result.to_data())
                moved = reopened.replacing(replace(picked, parameters={**picked.parameters,
                    'points': {'s': [23., 0.], 'e': [23., 20.]}}))
                self.assertAlmostEqual(flat_pattern_input(moved, step.id).develop(.5).bend_center, 23.)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
