"""A native click selects a stationary panel, not a transient face index."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.bezier_z_drag import camera_pose, project
from UI.main.sheet_unfold_dialog import open_sheet_unfold_operation
from UI.model.document_mesh import MeshBody
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_parallel_bends import stationary_panel_for_face
from UI.model.sheet_unfold import UNFOLD_KIND, sheet_source_frame, stationary_leg_for_face
from UI.model.snapshot import load_snapshot, save_snapshot
from test_mesh_ribbon import from_polydata
from test_sheet_unfold import append, flat
from test_zz_sheet_parallel_bends import fixture, tracked_spec


def ordinary():
    graph, base = flat('reverse', rotated=True, stock_location=(-60., -60., -60.))
    graph, bend = append(graph, EDGE_FLANGE_KIND, edge_flange_parameters(
        'x-min', 'negative', 'inside', 'straight', 'bend'))
    frame = sheet_source_frame(base, bend, graph.results, graph.values_for, .5)
    return graph, bend, 'base', 'flange', lambda face: stationary_leg_for_face(frame, face)


def parallel():
    _, _, _, graph, bend = fixture()
    spec = tracked_spec(graph, bend)
    return graph, bend, 1, 2, lambda face: stationary_panel_for_face(spec, face)


class StationaryWitnessTest(unittest.TestCase):
    def test_exact_native_skins_and_excludes_side_or_curved_faces(self):
        graph, _, base, target, witness = ordinary()
        faces = graph.latest_solid.solids()[-1].faces()
        classified = []
        rejected = []
        for face in faces:
            try:
                classified.append(witness(face))
            except ValueError:
                rejected.append(face)
        self.assertCountEqual(classified, [base, base, target, target])
        self.assertGreaterEqual(len(rejected), 4)


class SheetUnfoldViewportTest(unittest.TestCase):
    def test_single_negative_bend_causes_no_graph_mutation_until_confirmed(self):
        self.exercise(ordinary)

    def test_parallel_strip_uses_physical_panel_without_changing_bend_toggles(self):
        self.exercise(parallel)

    def exercise(self, source):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        graph, bend, default, target, identity = source()
        face = None
        for candidate in graph.latest_solid.solids()[-1].faces():
            try:
                if identity(candidate) == target:
                    face = candidate
                    break
            except ValueError:
                pass
        self.assertIsNotNone(face)
        point = np.asarray(tuple(face.center()))
        normal = np.asarray(tuple(face.normal_at()))
        up = np.asarray(tuple(face.edges()[0].tangent_at(.5)))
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
            blocker = MeshBody(uuid4().hex, 'Covered stationary panel', from_polydata(pv.Cube(
                center=tuple(point+normal*8.), x_length=3., y_length=3., z_length=3.).triangulate()))
            scene.install((blocker,))
            baseline, errors = scene.meshes, []

            def click_face():
                projected = project(view, point)
                self.assertIsNotNone(projected)
                x, y, _ = projected
                QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=QtCore.QPoint(round(x), round(y)))

            def drive(commit):
                dialog = owner.panel_inputs.active_dialog
                try:
                    pick = dialog.findChild(QtWidgets.QPushButton, 'sheetUnfoldPickStationary')
                    selector = dialog.findChild(QtWidgets.QComboBox, 'sheetUnfoldStationary')
                    bends = tuple(widget for widget in dialog.findChildren(QtWidgets.QCheckBox)
                                  if widget.objectName().startswith('selectParallelBend_'))
                    if bends:
                        bends[0].setChecked(False)
                    checks = tuple(widget.isChecked() for widget in bends)
                    self.assertTrue(pick.isVisible())
                    self.assertEqual(selector.currentData(), default)
                    view.camera_position = [tuple(point+normal*115.), tuple(point), tuple(up)]
                    view.camera.parallel_projection = True
                    view.camera.parallel_scale = 35.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    viewport_pose = camera_pose(view)
                    cover = scene.actors[blocker.identity]
                    self.assertFalse(cover.GetPickable())
                    selection = tuple(manager.selected_face_ids)
                    pick.click()
                    click_face()
                    self.assertTrue(pick.isChecked())
                    self.assertEqual(selector.currentData(), default)
                    self.assertFalse(cover.GetPickable())
                    cover.SetVisibility(False)
                    view.render()
                    click_face()
                    self.assertFalse(pick.isChecked())
                    self.assertEqual(selector.currentData(), target)
                    self.assertEqual(tuple(widget.isChecked() for widget in bends), checks)
                    self.assertEqual(tuple(manager.selected_face_ids), selection)
                    self.assertEqual(camera_pose(view), viewport_pose)
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertIs(manager.current_part, part)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    preview, = [button for button in buttons.buttons()
                                if buttons.buttonRole(button) == QtWidgets.QDialogButtonBox.ActionRole]
                    preview.click()
                    self.assertIn('sheet-development-preview', view.actors)
                    self.assertIs(manager.parametric_graph, graph)
                    if not commit:
                        pick.click()
                        self.assertNotIn('sheet-development-preview', view.actors)
                    role = QtWidgets.QDialogButtonBox.Ok if commit else QtWidgets.QDialogButtonBox.Cancel
                    buttons.button(role).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False, True):
                    scene.actors[blocker.identity].SetVisibility(True)
                    QtCore.QTimer.singleShot(100, lambda commit=commit: drive(commit))
                    changed = open_sheet_unfold_operation(owner, UNFOLD_KIND)
                    if errors:
                        raise errors[0]
                    self.assertEqual(changed, commit)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertFalse(manager.interaction_locked)
                    self.assertNotIn('sheet-development-preview', view.actors)
                    self.assertIs(scene.meshes, baseline)
                    if not commit:
                        self.assertIs(manager.parametric_graph, graph)
                result = manager.parametric_graph
                step = result.features[-1]
                self.assertEqual(step.parameters['stationary'], target)
                self.assertEqual(step.input_id, bend.id)
                if type(target) is int:
                    self.assertEqual(step.parameters['selected_bends'], [1])
                solid = manager.current_part.solids()[-1]
                self.assertTrue(solid.is_valid)
                self.assertTrue(any(new_face.geom_type == cad.GeomType.PLANE
                                    and abs(new_face.normal_at().dot(cad.Vector(*normal))) > 1.-1.e-8
                                    and new_face.distance_to(cad.Vertex(*point)) < 1.e-7
                                    for new_face in solid.faces()))

                path = Path(work)/'Stationary panel.fcad'
                save_snapshot(path, manager.current_part, [], [], feature_graph=result)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), result.to_data())
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                view.close()
                window.close()
