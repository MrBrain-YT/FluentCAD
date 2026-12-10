"""Recompute the current model without an edit, even when a step fails."""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.document_tabs import Document, Documents
from UI.main.model_browser import ModelBrowser
from UI.main.timeline_widget import ERROR_ROLE
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError


class ComputeAllTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        viewport = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(viewport)
        owner.main_layout = QtWidgets.QVBoxLayout(viewport)
        owner.tool_tabs = QtWidgets.QTabWidget(viewport)
        owner.model_commands = QtWidgets.QWidget(viewport)
        owner.timeline_preview = None
        owner.timeline_groups = []
        owner.panel_inputs = SimpleNamespace(active_dialog=None)
        owner.model_browser = ModelBrowser(viewport)
        owner.shortcuts, owner.shortcut_registry, owner.command_actions = [], {}, {}
        owner.escape_shortcut = None
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        owner.settings = QtCore.QSettings(str(Path(directory.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': ['w', 3, 4]})
        datum = Feature.create('Construction', 'datum_plane', {'origin': [0, 0, 1]})
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0, 0], 'radius': 1},
        ]}, datum.id)
        muted = Feature('muted', 'Off', 'datum_plane', {}, suppressed=True)
        graph = FeatureGraph([box, datum, sketch, muted], {'w': '2'})
        manager.install_parametric_graph(graph)
        owner.add_timeline()
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        document = Document('test.fcad', 'Example', baseline=owner.document_fingerprint())
        tabs = QtWidgets.QTabBar(viewport)
        tabs.addTab(document.title)
        owner.documents = SimpleNamespace(owner=owner, tabs=tabs, index=0, switching=False,
                                          start=QtWidgets.QWidget(), current=document)
        owner.documents.refresh = lambda: Documents.refresh(owner.documents)
        owner.recovery = SimpleNamespace(last=document.baseline)
        return owner, box, sketch, datum

    def test_ctrl_b_and_menu_rebuild_geometry_preserving_history_view_and_dirty_state(self):
        owner, box, sketch, datum = self.layout()
        manager = owner.action_manager
        browser = owner.model_browser
        plotter = manager.plotter
        initial_graph = manager.parametric_graph
        original = initial_graph.to_data()
        browser.set_object_visibility({('body', 0): False, ('datum', datum.id): True, ('sketch', sketch.id): True})
        manager.graph_undo.append(original)
        manager.graph_redo.append(original)
        camera = plotter.camera
        camera.SetPosition(12, -9, 15)
        camera.SetFocalPoint(1, 2, 3)
        camera.SetViewUp(0, 0, 1)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(7)
        pose = lambda: (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(),
                        camera.GetParallelProjection(), camera.GetParallelScale())
        camera_before, visibility_before = pose(), browser.export_visibility()
        doc = owner.documents.current
        doc.baseline = owner.recovery.last = owner.document_fingerprint()
        menu = QtWidgets.QMenu('Modify', owner.window)
        owner.add_menu_commands(menu, [('compute_all', 'Compute All', owner.compute_all)])
        owner.register_compute_shortcut()
        owner.window.show()
        owner.window.activateWindow()
        self.app.processEvents()
        QtTest.QTest.keyClick(owner.window, QtCore.Qt.Key_B, QtCore.Qt.ControlModifier)
        recalculated = manager.parametric_graph
        self.assertIsNot(recalculated.results[box.id], initial_graph.results[box.id])
        self.assertAlmostEqual(manager.current_part.volume, 24.0)
        self.assertEqual(recalculated.to_data(), original)
        self.assertEqual(manager.graph_undo, [original])
        self.assertEqual(manager.graph_redo, [original])
        self.assertEqual(pose(), camera_before)
        self.assertEqual(browser.export_visibility(), visibility_before)
        self.assertEqual(browser.hidden_bodies, {0})
        self.assertFalse(plotter.actors['main_part'].GetVisibility())
        self.assertTrue(any(actor.GetVisibility() for actor in browser._sketch_actors(manager, sketch.id)))
        self.assertEqual(owner.document_fingerprint(), doc.baseline)
        self.assertFalse(doc.dirty)
        self.assertEqual(owner.documents.tabs.tabText(0), 'Example')
        self.assertEqual(owner.recovery.last, doc.baseline)

        manager.document_units = 'cm'
        menu.actions()[0].trigger()
        self.assertTrue(doc.dirty)
        self.assertEqual(owner.documents.tabs.tabText(0), 'Example *')
        self.assertNotEqual(owner.recovery.last, owner.document_fingerprint())
        self.assertIn('finished', owner.window.statusBar().currentMessage())

    def test_rebuild_failure_keeps_graph_actors_and_history_and_marks_feature(self):
        owner, box, _, _ = self.layout()
        manager = owner.action_manager
        graph, part = manager.parametric_graph, manager.current_part
        actor = manager.plotter.actors['main_part']
        commands = graph.to_data()
        manager.graph_redo.append(commands)
        with patch.object(FeatureGraph, '_build', side_effect=RebuildError('Invalid dimension', box.id)):
            self.assertFalse(owner.compute_all())
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(manager.current_part, part)
        self.assertIs(manager.plotter.actors['main_part'], actor)
        self.assertEqual(manager.graph_redo, [commands])
        self.assertTrue(owner.timeline_widget.item(1).data(ERROR_ROLE))
        self.assertIn('Invalid dimension', owner.timeline_widget.item(1).toolTip())
        self.assertIn('Invalid dimension', owner.window.statusBar().currentMessage())
        self.assertTrue(owner.compute_all())
        self.assertFalse(owner.timeline_widget.item(1).data(ERROR_ROLE))

    def test_failed_mesh_preparation_keeps_visible_datum(self):
        owner, _, _, datum = self.layout()
        manager = owner.action_manager
        manager.set_datum_plane_visible(datum.id, True)
        graph, part, fingerprint = manager.parametric_graph, manager.current_part, owner.document_fingerprint()
        with patch('UI.model.ActionManager.b123d_to_pro_mesh', side_effect=RuntimeError('No display mesh')):
            self.assertFalse(owner.compute_all())
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(manager.current_part, part)
        self.assertIn(datum.id, manager.visible_datum_planes)
        self.assertEqual(owner.document_fingerprint(), fingerprint)
        self.assertIn('No display mesh', owner.window.statusBar().currentMessage())

    def test_no_compute_while_editing_or_in_legacy(self):
        owner, _, _, _ = self.layout()
        manager = owner.action_manager
        owner.report_status = Mock()
        with patch.object(FeatureGraph, 'from_data') as rebuild:
            for field in ('sketch_editing', 'pending_sketch', 'selecting_sketch_plane', 'interaction_locked'):
                setattr(manager, field, True)
                self.assertFalse(owner.compute_all())
                setattr(manager, field, False)
            owner.panel_inputs.active_dialog = object()
            self.assertFalse(owner.compute_all())
            owner.panel_inputs.active_dialog = None
            manager.parametric_graph = None
            self.assertFalse(owner.compute_all())
            self.assertIn('parametric', owner.report_status.call_args.args[0])
            rebuild.assert_not_called()


if __name__ == '__main__':
    unittest.main()
