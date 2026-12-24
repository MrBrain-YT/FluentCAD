"""Export the selected saved sketch without editing it or moving the view."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import ezdxf
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class SketchDXFContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.owner = LayoutManager.__new__(LayoutManager)
        self.owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.owner.window.close)
        manager = self.manager = self.owner.action_manager = ActionManager(Mock(actors={}))
        manager.refresh_camera_clipping = Mock()
        manager.document_units = 'in'
        plane = Feature.create('Vertical plane', 'datum_plane',
                               {'origin': [40, 50, 60], 'x_dir': [0, 1, 0], 'normal': [1, 0, 0]})
        selected = self.selected = Feature.create('Profile: flange', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [11, 7], 'radius': 10},
            {'type': 'circle', 'center': [11, 7], 'radius': 4},
            {'type': 'line', 'points': [[1, 2], [4, 6]], 'construction': True},
        ]}, plane.id)
        other = self.other = Feature.create('Other sketch', 'rectangle_sketch', {'width': 25, 'height': 15},
                                            plane.id)
        self.graph = FeatureGraph([plane, selected, other])
        manager.install_parametric_graph(self.graph)
        manager.plotter.reset_mock()
        browser = self.browser = self.owner.model_browser = ModelBrowser()
        self.owner.window.setCentralWidget(browser)
        browser.object_command_requested.connect(self.owner.run_browser_object_command)
        browser.refresh(manager)
        browser.object_rows[('sketch', selected.id)].parent().setExpanded(True)
        self.owner.window.resize(620, 510)
        self.owner.window.show()
        self.app.processEvents()
        review = patch('UI.main.sketch_dxf_export.run_viewport_tool', side_effect=self.approve_review)
        review.start()
        self.addCleanup(review.stop)

    def approve_review(self, _owner, dialog):
        self.assertEqual(dialog.objectName(), 'sketchDXFExportReview')
        self.assertTrue(dialog.include_construction.isChecked())
        self.assertGreater(dialog.variant().entity_count, 0)
        dialog.accept()
        return dialog.result()

    def menu_action(self, menu):
        return next(action for action in menu.actions() if action.text() == 'Save As DXF…')

    def test_browser_context_exports_exact_mm_contours_to_local_xy(self):
        row = self.browser.object_rows[('sketch', self.selected.id)]
        self.browser.setCurrentItem(row)
        before = (self.graph.to_data(), self.browser.export_visibility(), self.manager.graph_undo.copy())
        path = self.directory / 'flange.dxf'

        clicked = []

        def click():
            popup = self.app.activePopupWidget()
            if isinstance(popup, QtWidgets.QMenu):
                try:
                    action = self.menu_action(popup)
                    if action.isEnabled():
                        action.trigger()
                        clicked.append(True)
                finally:
                    popup.close()

        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'DXF drawing (*.dxf)')) as save, \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            def close_stuck_menu():
                for widget in self.app.topLevelWidgets():
                    if isinstance(widget, QtWidgets.QMenu) and widget.isVisible():
                        widget.close()

            deadline = QtCore.QTimer()
            deadline.setSingleShot(True)
            deadline.timeout.connect(close_stuck_menu)
            deadline.start(2000)
            QtCore.QTimer.singleShot(0, click)
            try:
                self.browser.customContextMenuRequested.emit(self.browser.visualItemRect(row).center())
            finally:
                deadline.stop()
            self.assertEqual(clicked, [True])
            warning.assert_not_called()
            self.assertEqual(save.call_args.args[2], 'Profile_ flange.dxf')

        drawing = ezdxf.readfile(path)
        self.assertEqual(drawing.units, ezdxf.units.MM)
        space = drawing.modelspace()
        self.assertEqual(sorted(entity.dxf.radius for entity in space.query('CIRCLE')), [4, 10])
        self.assertEqual([tuple(entity.dxf.center) for entity in space.query('CIRCLE')], [(11, 7, 0)] * 2)
        line, = space.query('LINE')
        self.assertEqual(line.dxf.layer, 'Construction')
        self.assertEqual(tuple(line.dxf.start), (1, 2, 0))
        self.assertEqual(tuple(line.dxf.end), (4, 6, 0))
        self.assertEqual((self.graph.to_data(), self.browser.export_visibility(), self.manager.graph_undo), before)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.sketch_editing)
        self.assertEqual(self.browser.selected_object_keys(), [('sketch', self.selected.id)])
        self.manager.plotter.reset_camera.assert_not_called()

    def test_timeline_context_uses_same_saved_rectangle_source(self):
        self.owner.timeline_widget = QtWidgets.QListWidget(self.owner.window)
        self.owner.timeline_groups = []
        self.owner.timeline_widget.addItems(['Start', *[feature.name for feature in self.graph.features]])
        self.owner.execute_timeline_menu = lambda menu, _position: self.menu_action(menu)
        path = self.directory / 'rectangle'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'DXF drawing (*.dxf)')), \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            self.owner.parametric_context_menu(2, QtCore.QPoint())
            warning.assert_not_called()
        drawing = ezdxf.readfile(path.with_suffix('.dxf'))
        lines = drawing.modelspace().query('LINE')
        self.assertEqual(len(lines), 4)
        self.assertEqual(sorted(line.dxf.start.distance(line.dxf.end) for line in lines), [15, 15, 25, 25])
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_browser_context_handles_cancel_and_hides_action_for_blocked_sketch(self):
        row = self.browser.object_rows[('sketch', self.selected.id)]
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.menu_action(self.browser._object_menu(row)).trigger()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.manager.install_parametric_graph(self.graph.with_suppression([self.selected.id], True))
        self.browser.refresh(self.manager)
        row = self.browser.object_rows[('sketch', self.selected.id)]
        self.assertNotIn('Save As DXF…', [action.text() for action in self.browser._object_menu(row).actions()])
