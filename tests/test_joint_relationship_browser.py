"""Relationship row identity, true participant selection and durable glyph visibility."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import test_revolute_joint as revolute
import test_rigid_group as group
import test_slider_joint as slider
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowserPanel
from UI.main.joint_symbols import symbol_mesh
from UI.main.joint_animation import NativeJointPlayback
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.joint_relationships import describe_joint_relationships
from UI.model.rigid_joint import drive_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot


class JointRelationshipBrowserTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        raw, moving, fixed, sibling = slider.fixture(tilt=(21., -27., 31.))
        self.graph, self.joint = slider.with_slider(raw, moving, fixed, distance=5.)
        self.graph, self.peer = revolute.with_rigid(self.graph, sibling)
        window = QtWidgets.QMainWindow()
        window.resize(650, 470)
        window.show()
        self.addCleanup(window.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = window
        owner.plotter = QtWidgets.QWidget(window)
        window.setCentralWidget(owner.plotter)
        self.panel = ModelBrowserPanel(owner.plotter)
        self.browser = owner.model_browser = self.panel.tree
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        owner.timeline_widget = QtWidgets.QListWidget(window)
        owner.timeline_groups = []
        owner.update_timeline_controls = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.manager = owner.action_manager = ActionManager(scene)
        self.manager.timeline_callback = self.refresh
        self.browser.object_command_requested.connect(owner.run_browser_object_command)
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.row_key = ('joint', self.joint.id)
        self.actor_name = f'assembly-joint-symbol-{self.joint.id}'

    def refresh(self):
        self.browser.refresh(self.manager)
        self.owner.timeline_widget.clear()
        self.owner.timeline_widget.addItem('Initial state')
        for feature in self.manager.parametric_graph.features:
            item = QtWidgets.QListWidgetItem(feature.name, self.owner.timeline_widget)
            item.setData(QtCore.Qt.UserRole, feature.id)

    def item(self):
        return self.browser.object_rows[self.row_key]

    def action(self, name):
        menu = self.browser._object_menu(self.item())
        self.addCleanup(menu.deleteLater)
        return next(action for action in menu.actions() if action.text() == name)

    def test_relationship_has_exact_bodies_separate_from_sibling_and_routes_commands(self):
        rows = self.browser.joint_symbols.rows
        self.assertEqual(set(rows), {self.joint.id, self.peer.id})
        self.assertEqual(rows[self.joint.id].bodies, (0, 1, 2))
        self.assertEqual(rows[self.peer.id].bodies, (3, 4))
        self.assertIs(self.item().parent(), self.browser.joint_group)
        self.assertIs(self.item().parent().parent(), self.browser.groups['Relationships'])
        self.assertIn('Participants:', self.item().toolTip(0))
        self.browser.filter_objects('not a joint')
        self.assertTrue(self.item().isHidden())
        self.browser.groups['Relationships'].setExpanded(False)
        self.browser.joint_group.setExpanded(False)
        self.assertTrue(self.panel.reveal_object(self.row_key))
        self.assertFalse(self.item().isHidden())
        self.assertTrue(self.browser.groups['Relationships'].isExpanded())
        self.assertTrue(self.browser.joint_group.isExpanded())
        self.action('Show in Timeline').trigger()
        timeline = self.owner.timeline_widget
        self.assertEqual(timeline.currentItem().data(QtCore.Qt.UserRole), self.joint.id)
        self.action('Select Components').trigger()
        self.assertEqual(self.manager.project_selection.keys(), {('body', i) for i in (0, 1, 2)})
        self.owner.edit_feature_settings = Mock()
        self.owner.animate_revolute_joint = Mock()
        self.action('Edit Joint…').trigger()
        self.owner.edit_feature_settings.assert_called_once()
        self.assertEqual(self.owner.edit_feature_settings.call_args.args[0].id, self.joint.id)
        self.action('Animate Joint…').trigger()
        self.owner.animate_revolute_joint.assert_called_once_with(self.joint.id)
        self.assertFalse(self.manager.graph_undo or self.manager.graph_redo)

    def test_visibility_is_not_suppression_and_markers_follow_rebuild_undo_and_restore(self):
        manager = self.manager
        scene = manager.plotter
        initial = self.graph.to_data()
        self.assertNotIn(self.actor_name, scene.actors)
        self.item().setCheckState(0, QtCore.Qt.Checked)
        visible = scene.actors[self.actor_name]
        self.assertFalse(visible.GetPickable())
        self.assertFalse(visible.GetUseBounds())
        points = visible.GetMapper().GetInput().GetPoints()
        src = np.asarray([points.GetPoint(i) for i in range(points.GetNumberOfPoints())])
        self.browser._highlight_joint(self.joint.id)
        self.assertEqual(visible.GetProperty().GetLineWidth(), 4.)
        self.browser._highlight_joint(None)
        self.assertAlmostEqual(visible.GetProperty().GetLineWidth(), 2.5)
        self.assertNotIn(self.joint.parameters['moving'], manager.visible_datum_planes)
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(self.browser.export_visibility()['visible_joint_symbols'], [self.joint.id])

        driven = drive_slider_joint(self.graph, self.joint.id, -4.)
        manager.install_parametric_graph(driven, preserve_camera=True)
        rebuilt = scene.actors[self.actor_name]
        self.assertIsNot(rebuilt, visible)
        poly = rebuilt.GetMapper().GetInput().GetPoints()
        dst = np.asarray([poly.GetPoint(i) for i in range(poly.GetNumberOfPoints())])
        self.assertGreater(np.max(np.abs(src - dst)), 1.)
        self.action('Suppress Joint').trigger()
        self.assertTrue(manager.parametric_graph.feature_step(self.joint.id).suppressed)
        self.assertNotIn(self.actor_name, scene.actors)
        self.assertIsNone(self.item().data(0, QtCore.Qt.CheckStateRole))
        self.assertIn(self.peer.id, manager.parametric_graph.results)
        self.assertTrue(manager.undo_solid())
        self.assertIn(self.actor_name, scene.actors)
        self.assertFalse(manager.parametric_graph.feature_step(self.joint.id).suppressed)
        self.assertEqual(self.item().checkState(0), QtCore.Qt.Checked)

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Relationship visibility.fcad'
            settings = self.browser.export_visibility()
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph, visibility=settings)
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], 71)
            reopened, settings = load_snapshot(path, include_feature_graph=True, include_visibility=True)[-2:]
            self.browser.reset_visibility()
            self.assertNotIn(self.actor_name, scene.actors)
            manager.install_parametric_graph(reopened, reset_history=True)
            self.browser.restore_visibility(manager, settings)
            self.assertIn(self.actor_name, scene.actors)
            self.assertEqual(self.item().checkState(0), QtCore.Qt.Checked)
            manifest['version'] = 70
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'joint visibility version'):
                load_snapshot(path)

    def test_timeline_and_joint_playback_do_not_show_saved_symbols_on_preview_geometry(self):
        self.item().setCheckState(0, QtCore.Qt.Checked)
        manager = self.manager
        symbol = manager.plotter.actors[self.actor_name]
        preview = TimelinePreview(manager)
        try:
            self.assertFalse(symbol.GetVisibility())
        finally:
            preview.close()
        self.assertTrue(symbol.GetVisibility())
        playback = NativeJointPlayback(manager, self.graph, self.joint)
        try:
            self.assertTrue(playback.play())
            self.assertFalse(symbol.GetVisibility())
        finally:
            playback.stop()
        self.assertTrue(symbol.GetVisibility())
        self.assertEqual(self.browser.export_visibility()['visible_joint_symbols'], [self.joint.id])
        self.item().setCheckState(0, QtCore.Qt.Unchecked)
        self.assertNotIn('visible_joint_symbols', self.browser.export_visibility())

    def test_project_group_rows_are_distinct_reviewed_owners(self):
        base, anchor, movers, _, _ = group.fixture()
        graph, feature = group.joined(base, anchor, movers)
        row = describe_joint_relationships(graph)[feature.id]
        self.assertEqual(row.state, 'solved')
        self.assertEqual([endpoint.bodies for endpoint in row.endpoints], [(0,), (1, 2), (3, 4)])
        self.assertEqual(row.bodies, (0, 1, 2, 3, 4))
        markers = symbol_mesh(row, 2.)
        self.assertGreater(markers.n_lines, 7)
        self.assertTrue(np.isfinite(markers.points).all())
        suppressed = graph.with_suppression([feature.id], True)
        parked = describe_joint_relationships(suppressed)[feature.id]
        self.assertEqual(parked.state, 'suppressed')
        self.assertFalse(parked.bodies)

    def test_shift_j_registered_canvas_shortcut_and_gated_during_other_tools(self):
        with TemporaryDirectory() as tmp:
            owner = self.owner
            owner.settings = QtCore.QSettings(str(Path(tmp) / 'settings.ini'), QtCore.QSettings.IniFormat)
            owner.shortcuts = []
            owner.shortcut_registry = {}
            owner.command_actions = {key: QtGui.QAction(key, owner.window)
                                     for key in ('extrude', 'hole', 'press_pull', 'inspect', 'fit',
                                                 'fillet_selected', 'appearance')}
            owner.move_commands = Mock(return_value=[])
            owner.create_as_built_joint = Mock(return_value=True)
            owner.register_design_shortcuts()
            shortcut = owner.shortcut_registry['As-Built Rigid Joint'][0]
            self.assertEqual(shortcut.key().toString(QtGui.QKeySequence.PortableText), 'Shift+J')
            self.assertEqual(shortcut.context(), QtCore.Qt.WidgetWithChildrenShortcut)
            owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
            owner.window.activateWindow()
            owner.plotter.setFocus()
            self.app.processEvents()
            QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_J, QtCore.Qt.ShiftModifier)
            owner.create_as_built_joint.assert_called_once()
            self.manager.interaction_locked = True
            QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_J, QtCore.Qt.ShiftModifier)
            owner.create_as_built_joint.assert_called_once()
