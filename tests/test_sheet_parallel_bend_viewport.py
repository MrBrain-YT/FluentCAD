"""Parallel rows can be added from certified visible saved bend lines."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.bezier_z_drag import camera_pose, project
from UI.main.sheet_line_scene_pick import BEND_LINE_GUIDES
from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
from UI.model.sheet_parallel_bends import parallel_spec_from_history
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_edge_flange import flat
from test_zz_sheet_parallel_bends import lines_for


class ParallelBendViewportTest(unittest.TestCase):
    def test_selects_parallel_rows_and_filters_incompatible_guides_without_mutation(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        graph, base = flat('reverse', rotated=True, stock_location=(-70., -55., 30.))
        graph, refs, _ = lines_for(graph, base, (13., 28.))
        graph, _, _ = lines_for(graph, base, (8.,), axis=1, span=(0., 40.))
        plane = graph.results[base.input_id].plane
        normal = np.asarray(tuple(plane.z_dir))
        center = np.asarray(tuple(plane.from_local_coords((20., 10., 0.))))
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(), 'xcb')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work)/'preferences.ini'), QtCore.QSettings.IniFormat)
            window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, pane)
            window.setCentralWidget(pane)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            view, manager = owner.plotter, owner.action_manager
            manager.install_parametric_graph(graph, record=False)
            part = manager.current_part
            errors = []

            def click(x, y):
                world = tuple(plane.from_local_coords((x, y, 0.)))
                projected = project(view, world)
                self.assertIsNotNone(projected)
                px, py, _ = projected
                QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=QtCore.QPoint(round(px), round(py)))

            def drive(commit):
                dialog = owner.panel_inputs.active_dialog
                try:
                    view.camera_position = [tuple(center+normal*100.), tuple(center), tuple(plane.y_dir)]
                    view.camera.parallel_projection = True
                    view.camera.parallel_scale = 35.
                    view.reset_camera_clipping_range()
                    view.render()
                    QtTest.QTest.qWait(120)
                    saved_pose = camera_pose(view)
                    selected = tuple(manager.selected_face_ids)
                    button = dialog.add_in_view
                    self.assertTrue(button.isVisible())
                    button.click()
                    guides = view.actors[BEND_LINE_GUIDES]
                    self.assertEqual(guides.GetMapper().GetInput().GetNumberOfLines(), 6)
                    self.assertFalse(guides.GetPickable())
                    click(28., 8.)  # ambiguous perpendicular crossing until one axis is chosen
                    self.assertEqual(len(dialog.rows), 0)
                    self.assertTrue(button.isChecked())
                    click(28., 13.)
                    self.assertEqual([row.pick.station for row in dialog.rows], [28.])
                    self.assertFalse(button.isChecked())
                    self.assertNotIn(BEND_LINE_GUIDES, view.actors)
                    button.click()
                    self.assertEqual(view.actors[BEND_LINE_GUIDES].GetMapper().GetInput().GetNumberOfLines(), 2)
                    click(28., 13.)  # already accepted
                    click(20., 8.)  # perpendicular
                    self.assertTrue(button.isChecked())
                    self.assertEqual(len(dialog.rows), 1)
                    click(13., 8.)  # crosses only the ineligible guide; one remaining eligible line
                    self.assertEqual([row.pick.station for row in dialog.rows], [13., 28.])
                    self.assertEqual([row.pick.sketch for row in dialog.rows], [ref.id for ref in refs])
                    self.assertFalse(button.isChecked())
                    self.assertFalse(button.isEnabled())
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertIs(manager.current_part, part)
                    self.assertEqual(tuple(manager.selected_face_ids), selected)
                    self.assertEqual(camera_pose(view), saved_pose)
                    dialog.rows[0].angle.setText('60 + 10')
                    dialog.rows[1].angle.setText('80')
                    dialog.rows[1].direction.setCurrentIndex(dialog.rows[1].direction.findData('negative'))
                    dialog.stationary.setCurrentIndex(1)
                    dialog.preview.click()
                    self.assertIsNotNone(dialog.candidate, dialog.message.text())
                    self.assertIn('sheet-parallel-bend-preview', view.actors)
                    self.assertIs(manager.parametric_graph, graph)
                    if commit:
                        dialog.apply.click()
                        self.assertIsNotNone(dialog.candidate, dialog.message.text())
                    else:
                        dialog.reject()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                for commit in (False, True):
                    QtCore.QTimer.singleShot(100, lambda commit=commit: drive(commit))
                    changed = open_parallel_bend(owner)
                    if errors:
                        raise errors[0]
                    self.assertEqual(changed, commit)
                    self.assertFalse(manager.interaction_locked)
                    self.assertIsNone(manager.operation_scene_click)
                    self.assertNotIn(BEND_LINE_GUIDES, view.actors)
                    self.assertNotIn('sheet-parallel-bend-preview', view.actors)
                    if not commit:
                        self.assertIs(manager.parametric_graph, graph)
                result = manager.parametric_graph
                step = result.features[-1]
                self.assertEqual([row['line_sketch'] for row in step.parameters['lines']], [ref.id for ref in refs])
                self.assertEqual(step.parameters['lines'][0]['angle'], '60 + 10')
                spec = parallel_spec_from_history(base, step, result.results, result.values_for)
                self.assertEqual([item.angle for item in spec.bends], [70.,80.])
                self.assertEqual(spec.stationary, 1)
                self.assertAlmostEqual(result.latest_solid.volume, part.volume)
                self.assertTrue(result.latest_solid.solids()[0].is_same(part.solids()[0]))
                path = Path(work)/'Picked parallel bends.fcad'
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
