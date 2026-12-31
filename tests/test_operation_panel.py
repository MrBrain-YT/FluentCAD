import os
import sys
import unittest
import tempfile
import gc
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtWidgets
from UI.main.content import LayoutManager
from UI.main.panel_inputs import PanelInputs
from UI.main.operation_panel import OperationPanel
from UI.main.model_browser import ModelBrowser, ModelBrowserPanel
from UI.main.navigation_cube import NavigationCube, REGIONS
from UI.main.camera_transition import CameraTransition
from UI.main.mouse_navigation import MouseNavigation
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.extrude_dialog import ExtrudeDialog, RevolveDialog
from UI.main.scene_value_editor import SceneValueEditor
from UI.main.arrow_hit_filter import ArrowHitFilter, segment_distance
from PySide6 import QtTest
from UI.main.extrude_handle import observe_arrow_camera, schedule_handle_sync, stop_handle_sync, finish_handle_drag
from UI.model.ActionManager import ActionManager
import vtk


class OperationPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_browser_overlay_collapses_and_origin_eye_toggles_planes(self):
        import pyvista as pv
        from UI.main.theme import apply_theme

        viewport = QtWidgets.QWidget()
        viewport.resize(940, 620)
        self.addCleanup(viewport.close)
        panel = ModelBrowserPanel(viewport)
        browser = panel.tree
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        browser.refresh(manager)
        browser.set_document_name('Bracket', 'Bracket.fcad')
        self.addCleanup(self.app.setPalette, self.app.palette())
        apply_theme(viewport, dark=True)
        viewport.show()
        self.app.processEvents()

        self.assertEqual(browser.topLevelItem(0).text(0), 'Bracket')
        origin = browser.groups['Origin']
        self.assertEqual(origin.checkState(0), QtCore.Qt.Unchecked)
        index = browser.indexFromItem(origin)
        option = QtWidgets.QStyleOptionViewItem()
        browser.initViewItemOption(option)
        option.widget = browser
        option.rect = browser.visualRect(index)
        browser.itemDelegate().initStyleOption(option, index)
        eye = browser.style().subElementRect(QtWidgets.QStyle.SE_ItemViewItemCheckIndicator, option, browser)
        QtTest.QTest.mouseClick(browser.viewport(), QtCore.Qt.LeftButton, pos=eye.center())
        self.assertEqual(origin.checkState(0), QtCore.Qt.Checked)
        self.assertEqual(len(manager.start_helper_planes), 3)
        self.assertTrue(all(plotter.actors[name].GetVisibility() for name in manager.start_helper_planes))
        origin.child(0).setCheckState(0, QtCore.Qt.Unchecked)
        self.assertEqual(origin.checkState(0), QtCore.Qt.PartiallyChecked)
        self.assertFalse(plotter.actors['helper_XY'].GetVisibility())

        opened_height = panel.height()
        panel.title.click()
        self.assertTrue(browser.isHidden())
        self.assertLess(panel.height(), opened_height)
        panel.title.click()
        self.assertEqual(panel.height(), opened_height)
        views = browser.groups['Named Views']
        views.setExpanded(True)
        browser.setCurrentItem(views.child(1))
        run_command = Mock()
        browser.command_requested.connect(run_command)
        QtTest.QTest.keyClick(browser, QtCore.Qt.Key_Return)
        run_command.assert_called_once_with('top')

    def test_browser_and_scene_share_object_selection_without_changing_visibility(self):
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph

        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 6]})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(FeatureGraph([box, plane, sketch]))
        manager.show_parametric_profiles(sketch.id)
        browser.refresh(manager)
        body_row = browser.object_rows['body', 0]
        sketch_row = browser.object_rows['sketch', sketch.id]
        plane_row = browser.object_rows['datum', plane.id]

        browser.setCurrentItem(body_row)
        self.assertEqual(manager.selected_body_index(), 0)
        self.assertEqual(len(manager.selected_face_ids), 6)
        self.assertIsNotNone(manager.highlight_actor)

        sketch_row.setCheckState(0, QtCore.Qt.Unchecked)
        browser.setCurrentItem(sketch_row)
        self.assertEqual(manager.project_selection.keys(), {('sketch', sketch.id)})
        self.assertFalse(manager.project_selection.outlines['sketch', sketch.id].GetPickable())
        self.assertEqual(sketch_row.checkState(0), QtCore.Qt.Unchecked)
        self.assertFalse(plotter.actors[manager.profiles[0]['name']].GetVisibility())
        browser.setCurrentItem(plane_row)
        self.assertEqual(manager.project_selection.keys(), {('datum', plane.id)})
        self.assertNotIn(manager.datum_actor_name(plane.id), plotter.actors)
        plane_row.setCheckState(0, QtCore.Qt.Checked)
        sketch_row.setCheckState(0, QtCore.Qt.Checked)

        for kind, target, row in (
                ('edge', 0, body_row),
                ('profile', 0, sketch_row),
                ('actor', next(iter(manager.sketch_spatial_by_feature[sketch.id])), sketch_row),
                ('actor', plotter.actors[manager.datum_actor_name(plane.id)], plane_row)):
            manager.clear_scene_selection()
            row.parent().setExpanded(False)
            with patch.object(manager, '_pick_scene_target', return_value=(kind, target)):
                manager._on_click()
            self.assertTrue(row.parent().isExpanded())
            self.assertEqual(browser.selectedItems(), [row])
        self.assertTrue(manager.cancel_pending_selection())
        self.assertEqual(browser.selectedItems(), [])

    def test_browser_context_actions_edit_sketch_and_roundtrip_object_names(self):
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': ['width', 3, 4]})
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 6]})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.model_browser = browser = ModelBrowser(owner.window)
        owner.action_manager = manager = ActionManager(plotter)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.action_manager_ui = SimpleNamespace(activate_scetch_mode=Mock())
        owner.panel_inputs = SimpleNamespace(getText=Mock(side_effect=[
            ('Housing', True), ('Section', True), ('Main profile', True), ('Fixture plane', True)]))
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(FeatureGraph([box, plane, sketch], {'width': 2}))
        offset = manager.create_offset_plane('XY', 8)

        def action(key, title):
            menu = browser._object_menu(browser.object_rows[key])
            self.addCleanup(menu.deleteLater)
            result = next(item for item in menu.actions() if item.text() == title)
            self.assertTrue(result.isEnabled())
            return result

        for key in (('body', 0), ('datum', plane.id), ('sketch', sketch.id), ('construction', offset['name'])):
            action(key, 'Rename…').trigger()
        action(('body', 0), 'Hide').trigger()
        self.assertFalse(plotter.actors['main_part'].GetVisibility())
        action(('body', 0), 'Show').trigger()
        action(('datum', plane.id), 'Show').trigger()
        action(('sketch', sketch.id), 'Show').trigger()
        action(('sketch', sketch.id), 'Edit Sketch').trigger()
        self.assertEqual(manager.history_edit_id, sketch.id)
        owner.action_manager_ui.activate_scetch_mode.assert_called_once_with(owner.tool_tabs, 'sketch')
        self.assertTrue(manager.cancel_history_sketch())

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.fcad'
            save_snapshot(path, manager.current_part, [], [], manager.construction_planes,
                          feature_graph=manager.parametric_graph, visibility=browser.export_visibility())
            _, _, _, planes, graph, visibility = load_snapshot(
                path, include_planes=True, include_feature_graph=True, include_visibility=True)
        graph.set_parameters({'width': 5})
        manager.install_parametric_graph(graph, reset_history=True)
        manager.clear_construction_planes()
        plane_settings = planes[0]
        restored = manager.create_offset_plane(plane_settings['base'], plane_settings['offset'], label=plane_settings['label'])
        browser.restore_visibility(manager, visibility)
        for key, name in ((('body', 0), 'Housing'), (('datum', plane.id), 'Section'),
                          (('sketch', sketch.id), 'Main profile'), (('construction', restored['name']), 'Fixture plane')):
            self.assertEqual(browser.object_rows[key].text(0), name)
        self.assertEqual(browser.object_rows['datum', plane.id].checkState(0), QtCore.Qt.Checked)

    def test_browser_delete_lists_transitive_dependencies_and_undo_restores_links(self):
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph

        plane = Feature.create('Sketch plane', 'datum_plane', {})
        target = Feature.create('Limit plane', 'datum_plane', {'origin': [0, 0, 6]})
        sketch = Feature.create('Profile', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        extrude = Feature.create('Extrude to limit', 'extrude', {'extent': 'to_object', 'along_sketch_normal': True,
            'target': {'kind': 'plane', 'feature_id': target.id}}, sketch.id)
        move = Feature.create('Move extrusion', 'move', {'translation': [2, 0, 0]}, extrude.id)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.model_browser = browser = ModelBrowser(owner.window)
        owner.action_manager = manager = ActionManager(plotter)
        owner.confirm_browser_deletion = Mock(side_effect=[False, True, True])
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        original = FeatureGraph([plane, target, sketch, extrude, move])
        manager.install_parametric_graph(original)

        def delete(key):
            menu = browser._object_menu(browser.object_rows[key])
            self.addCleanup(menu.deleteLater)
            next(action for action in menu.actions() if action.text() == 'Delete…').trigger()

        delete(('datum', target.id))
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        owner.confirm_browser_deletion.assert_called_with('Limit plane', ['Extrude to limit', 'Move extrusion'],
                                                           'These dependent steps will also be deleted.')
        delete(('datum', target.id))
        self.assertEqual([feature.id for feature in manager.parametric_graph.features], [plane.id, sketch.id])
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        self.assertAlmostEqual(manager.current_part.volume, original.latest_solid.volume)
        self.assertTrue(manager.redo_solid())
        self.assertIsNone(manager.current_part)
        self.assertTrue(manager.undo_solid())
        delete(('sketch', sketch.id))
        self.assertEqual([feature.id for feature in manager.parametric_graph.features], [plane.id, target.id])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        manager.parametric_graph.edit(target.id, parameters={'origin': [0, 0, 8]})
        self.assertAlmostEqual(manager.parametric_graph.results[move.id].volume / original.latest_solid.volume, 8 / 6)

    def test_remove_one_body_and_restores_an_empty_project_from_history(self):
        import pyvista as pv
        from UI.main.remove_objects import remove_from_model
        from UI.main.timeline_preview import TimelinePreview
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 2, 2]})
        copy = Feature.create('Copy', 'move', {'translation': [5, 0, 0], 'copy': True}, box.id)
        pattern = FeatureGraph([box, copy])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager = ActionManager(plotter)
        manager.install_parametric_graph(pattern)
        index = next(i for i, body in enumerate(manager.current_part.solids()) if body.center().X > 2.)
        self.assertTrue(remove_from_model(owner, indices=[index]))
        self.assertEqual(manager.parametric_graph.features[:-1], pattern.features)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'remove_objects')
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertAlmostEqual(manager.current_part.center().X, 0.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), pattern.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertTrue(remove_from_model(owner, indices=[0]))
        self.assertIsNone(manager.current_part)
        self.assertIsNone(manager.parametric_graph.latest_solid)
        preview = TimelinePreview(manager)
        preview.show(len(manager.parametric_graph.features) - 1)
        self.assertIsNotNone(preview.actor)
        preview.show(len(manager.parametric_graph.features))
        self.assertIsNone(preview.actor)
        preview.close()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'empty.fcad'
            save_snapshot(path, None, [], [], feature_graph=manager.parametric_graph,
                          graph_history={'undo': manager.graph_undo, 'redo': manager.graph_redo})
            _, _, _, graph, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.graph_undo, manager.graph_redo = history['undo'], history['redo']
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 1)

    def test_browser_offset_plane_deletion_is_reversible_after_reopening(self):
        import pyvista as pv
        from UI.model.feature_graph import FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.install_parametric_graph(FeatureGraph())
        plane = manager.create_offset_plane('XY', 7, label='Fixture')
        key = 'construction', plane['name']
        manager.delete_auxiliary_project_object(key, visible=True)
        self.assertNotIn(key, browser.object_rows)
        self.assertFalse(plotter.actors[key[1]].GetVisibility())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'planes.fcad'
            save_snapshot(path, None, [], [], manager.construction_planes, feature_graph=manager.parametric_graph,
                          graph_history={'undo': manager.graph_undo, 'redo': manager.graph_redo})
            _, _, _, planes, graph, history = load_snapshot(
                path, include_planes=True, include_feature_graph=True, include_graph_history=True)
        manager.clear_construction_planes()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.graph_undo, manager.graph_redo = history['undo'], history['redo']
        saved = planes[0]
        manager.create_offset_plane(saved['base'], saved['offset'], label=saved['label'], identity=saved['id'])
        self.assertNotIn(key, browser.object_rows)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(browser.object_rows[key].text(0), 'Fixture')
        self.assertTrue(plotter.actors[key[1]].GetVisibility())
        self.assertTrue(manager.redo_solid())
        self.assertNotIn(key, browser.object_rows)

    def test_sketch_constraint_menu_passes_the_constraint_kind(self):
        from UI.model.scene_constraint_rules import SCENE_CONSTRAINTS

        owner = LayoutManager.__new__(LayoutManager)
        owner.command_actions = {}
        owner.tool_tabs_widgets = {}
        owner.action_manager = ActionManager(None)
        owner.disable_active_tool = Mock()
        owner.action_manager.start_sketch_constraint = Mock()
        ribbon = owner.create_scetch_tab()
        self.addCleanup(ribbon.close)
        for kind in SCENE_CONSTRAINTS:
            with self.subTest(kind=kind):
                owner.command_actions['constraint_' + kind].trigger()
                owner.action_manager.start_sketch_constraint.assert_called_with(kind)

    def test_sketch_guide_tracks_drawing_steps_and_escape_stops_the_tool_first(self):
        from UI.main.sketch_guide import SketchGuide

        viewport = QtWidgets.QWidget()
        viewport.resize(880, 580)
        self.addCleanup(viewport.close)
        finish, cancel = Mock(), Mock()
        guide = SketchGuide(viewport, finish, cancel)
        manager = SimpleNamespace(active_tool=None, sketch_modifier=None, sketch_editing=True,
                                  selecting_sketch_plane=False, history_selection_items=[])
        viewport.show()
        guide.refresh(manager)
        self.assertIn('Drag a box', guide.hint.text())
        tool = SimpleNamespace(type='line', points=[], is_drawing=True, numeric_input=lambda: None)
        manager.active_tool = tool
        guide.set_command(tool, 'line', 'Line')
        guide.refresh(manager)
        self.assertEqual(guide.title.text(), 'Line')
        self.assertEqual(guide.hint.text(), 'Click the start point. Hold Shift to snap to a segment midpoint.')
        self.assertTrue(guide.finish.isHidden())
        tool.points.extend([(0, 0, 0), (1, 0, 0)])
        guide.refresh(manager)
        self.assertIn('continue the line', guide.hint.text())
        self.assertFalse(guide.finish.isHidden())
        guide.finish.click()
        finish.assert_called_once_with()

        owner = LayoutManager.__new__(LayoutManager)
        owner.timeline_preview = None
        owner.stop_sketch_modifier = Mock(return_value=False)
        owner.disable_active_tool = Mock()
        owner.action_manager = manager
        manager.cancel_pending_selection = Mock(return_value=True)
        manager.status_callback = Mock()
        owner.cancel_selection()
        owner.disable_active_tool.assert_called_once_with(cancel_drawing=True)
        manager.cancel_pending_selection.assert_not_called()

    def test_straight_shape_preview_uses_the_snapped_cursor_and_clears_on_stop(self):
        import numpy as np
        import pyvista as pv
        from UI.model.tools.StraightShape import StraightShape

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = SimpleNamespace(active_center=np.zeros(3), u_axis=np.array([1, 0, 0]), v_axis=np.array([0, 1, 0]),
                                  _screen_to_sketch_plane=lambda: (2.8, 1.8, 0),
                                  get_snapped_pos=lambda point: (np.round(point), None))
        shape = StraightShape(plotter, {}, manager, 'rectangle')
        shape.is_drawing = True
        shape.clicks.append(np.zeros(3))
        shape.draw_preview()
        preview = plotter.actors['straight_shape_preview']
        np.testing.assert_allclose(preview.GetBounds(), (0, 3, 0, 2, 0, 0))
        self.assertFalse(preview.GetPickable())
        with patch.object(plotter, 'render', wraps=plotter.render) as render:
            shape.draw_preview(position=(3.1, 2.2, 0))
            render.assert_not_called()
            shape.draw_preview(position=(5.1, 3.9, 0))
            render.assert_called_once()
        self.assertIs(plotter.actors['straight_shape_preview'], preview)
        np.testing.assert_allclose(preview.GetBounds(), (0, 5, 0, 4, 0, 0))
        shape.draw_preview(position=(0, 0, 0))
        self.assertFalse(preview.GetVisibility())
        shape.draw_preview(position=(5.1, 3.9, 0))
        self.assertTrue(preview.GetVisibility())
        shape.stop_drawing()
        self.assertNotIn('straight_shape_preview', plotter.actors)

    def test_curved_sketch_previews_match_placed_geometry_on_a_rotated_plane(self):
        import build123d as cad
        import numpy as np
        import pyvista as pv
        from UI.model.profiles import native_sketch_edges
        from UI.model.tools.ArcTools import CenterArc, EllipseArc
        from UI.model.tools.Curve import Curve
        from UI.model.tools.Ellipse import Ellipse
        from UI.model.tools.PointCircle import PointCircle
        from UI.model.tools.SketchPoint import SketchPoint
        from UI.model.tools.Slot import Slot
        from UI.model.tools.Spline import Spline

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        origin = np.array([3., 7., -4.])
        u, v = np.array([1., 0., 0.]), np.array([0., 0., 1.])
        normal = np.cross(u, v)
        manager = SimpleNamespace(u_axis=u, v_axis=v, active_normal=normal,
                                  get_snapped_pos=lambda p: (p, None), redraw_sketch_geometry=Mock(),
                                  status_callback=Mock())
        args = plotter, {}, manager
        circles = [
            (PointCircle(*args, 'diameter'), [(0, 0), (4, 0)]),
            (PointCircle(*args, 'three_point'), [(0, 0), (4, 0), (2, 3)]),
        ]
        arcs = [
            (CenterArc(*args), [(0, 0), (4, 0), (0, -3)]),
            (Curve(*args), [(0, 0), (4, 0), (2, 3)]),
            (Ellipse(*args), [(0, 0), (5, 0), (1, 2)]),
            (EllipseArc(*args), [(0, 0), (5, 0), (1, 2), (0, -3), (0, 4)]),
        ]
        slots = [(Slot(*args, mode), [(0, 0), (6, 0), (3, 1)])
                 for mode in ('center_to_center', 'overall', 'center_point')]
        splines = [(Spline(*args, kind), [(0, 0), (2, 2), (4, -1), (6, 1)])
                   for kind in ('spline', 'fit_spline', 'nurbs', 'periodic_nurbs')]
        for tool, clicks in circles + arcs + slots + splines:
            with self.subTest(tool=type(tool).__name__, mode=getattr(tool, 'mode', tool.type)):
                draw = tool.draw_preview_line if isinstance(tool, Curve) else tool.draw_preview
                tool.is_drawing = True
                points = [origin + x * u + y * v for x, y in clicks]
                tool.on_click(points[0])
                draw(position=points[1])
                actor = tool._preview.actor
                for point in points[1:-1]:
                    tool.on_click(point)
                draw(position=points[-1])
                self.assertIs(tool._preview.actor, actor)
                self.assertFalse(actor.GetPickable())
                samples = np.asarray(actor.mapper.dataset.points).copy()
                self.assertGreater(len(samples), 10)
                tool.on_click(points[-1])
                tool.stop_drawing()
                self.assertNotIn(actor, plotter.actors.values())
                edges = native_sketch_edges([tool], normal)
                self.assertTrue(edges)
                for position in samples[::7]:
                    vertex = cad.Vertex(*position)
                    self.assertLess(min(edge.distance_to(vertex) for edge in edges), 1e-6)

        point_tool = SketchPoint(*args)
        point_tool.is_drawing = True
        point_tool.draw_preview(position=origin)
        actor = point_tool._preview.actor
        point_tool.draw_preview(position=origin + u)
        np.testing.assert_allclose(actor.mapper.dataset.points, [origin + u])
        point_tool.on_click(origin + u)
        self.assertNotIn(actor, plotter.actors.values())

    def test_line_cursor_hints_commit_constraints_and_rebuild_an_extrusion(self):
        import numpy as np
        import pyvista as pv
        from UI.main.sketch_precision_editor import SketchSnapHint
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import move_sketch_point

        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (2, 4, 0)
        plotter.camera.position = (2, 4, 15)
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)
        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(600, 450)
        view.renderer, view.ren_win = plotter.renderer, plotter.ren_win
        hint = SketchSnapHint(view)
        view.show()
        manager = ActionManager(plotter)
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_snap_hint_callback = hint.show_snap
        plane = Feature.create('Plane', 'datum_plane', {})
        a, b = 'L1.P1', 'L1.P2'
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {a: [0, 0], b: [0, 8]},
            'entities': [{'type': 'line', 'points': [a, b]}],
            'constraints': [{'kind': 'fixed', 'entities': [a], 'value': [0, 0]}],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activate_line_mode()
        line = manager.active_tool

        def place(cursor, position, label):
            line.draw_preview(position=np.asarray(cursor, dtype=float))
            self.assertTrue(hint.isVisible())
            self.assertEqual(hint.text(), label)
            self.assertTrue(hint.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
            self.assertTrue(line.place_sketch_point(np.asarray(cursor, dtype=float)))
            np.testing.assert_allclose(line.points[-1], position)
            self.assertTrue(hint.isHidden())

        place((.08, 4.05, 0), (0, 4, 0), 'Midpoint')
        line.precision_values['Length'] = 5
        place((5.1, 4.09, 0), (5, 4, 0), 'Horizontal')
        place((5.08, 8, 0), (5, 8, 0), 'Vertical')
        place((.1, 8.02, 0), (0, 8, 0), 'Endpoint')
        line.stop_drawing()

        merged = manager.merged_history_graph()
        params = merged.features[1].parameters
        start, right, top, end = params['entities'][1]['points']
        self.assertIn({'kind': 'coincident', 'entities': [end, b]}, params['constraints'])
        self.assertIn({'kind': 'midpoint', 'entities': [start, [a, b]]}, params['constraints'])
        self.assertIn({'kind': 'horizontal', 'entities': [[start, right]]}, params['constraints'])
        self.assertIn({'kind': 'vertical', 'entities': [[right, top]]}, params['constraints'])
        self.assertEqual(len(params['constraints']), 6)
        key, = merged.results[sketch.id].profile_keys
        extrude = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph.from_data(FeatureGraph([*merged.features, extrude]).to_data())
        self.assertAlmostEqual(graph.results[extrude.id].volume, 40)
        graph = move_sketch_point(graph, sketch.id, b, (0, 10))
        solved = graph.results[sketch.id].constraint_status.points
        np.testing.assert_allclose(solved[start], (solved[a] + solved[b]) / 2, atol=1e-7)
        np.testing.assert_allclose(solved[end], solved[b], atol=1e-7)
        self.assertAlmostEqual(solved[start][1], solved[right][1])
        self.assertAlmostEqual(solved[right][0], solved[top][0])
        self.assertAlmostEqual(graph.results[extrude.id].bounding_box().max.Y, 10)

    def test_manual_constraint_cursor_shows_a_pictogram_and_restores_snap_label(self):
        from UI.main.sketch_precision_editor import SketchSnapHint

        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(400, 300)
        view.renderer = SimpleNamespace(SetWorldPoint=lambda *_: None, WorldToDisplay=lambda: None,
                                        GetDisplayPoint=lambda: (200, 150, .5))
        view.ren_win = SimpleNamespace(GetSize=lambda: (400, 300))
        hint = SketchSnapHint(view)
        view.show()
        hint.show_snap((0, 0, 0), 'constraint_fixed')
        self.assertTrue(hint.isVisible())
        self.assertFalse(hint.pixmap().isNull())
        self.assertEqual(hint.accessibleName(), 'Fix / Unfix')
        hint.show_snap((0, 0, 0), 'horizontal')
        self.assertEqual(hint.text(), 'Horizontal')
        hint.show_snap(None, None)
        self.assertTrue(hint.isHidden())

    def test_relative_line_hints_keep_their_references_after_a_source_edit(self):
        import numpy as np
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import move_sketch_point

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = ActionManager(plotter)
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_snap_hint_callback = Mock()
        plane = Feature.create('Plane', 'datum_plane', {})
        a, b = 'L1.P1', 'L1.P2'
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {a: [0, 0], b: [6, 3]},
            'entities': [{'type': 'line', 'points': [a, b]}],
            'constraints': [{'kind': 'fixed', 'entities': [a], 'value': [0, 0]}],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activate_line_mode()
        line = manager.active_tool
        self.assertTrue(line.place_sketch_point((0, 5, 0)))

        line.precision_values['Length'] = 4
        line.draw_preview(position=(4, 7.08, 0))
        guide = plotter.actors['sketch_line_reference']
        self.assertFalse(guide.GetPickable())
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'parallel')
        np.testing.assert_allclose(guide.mapper.dataset.points, ((0, 0, 0), (6, 3, 0)))
        preview = plotter.actors['preview_line_actor'].mapper.dataset.points.copy()
        self.assertTrue(line.place_sketch_point((4, 7.08, 0)))
        np.testing.assert_allclose(line.points, preview)

        cursor = line.points[-1] + np.array([-1.48, 3.05, 0])
        line.draw_preview(position=cursor)
        self.assertIs(plotter.actors['sketch_line_reference'], guide)
        np.testing.assert_allclose(guide.mapper.dataset.points, line.points)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'perpendicular')
        self.assertTrue(line.place_sketch_point(cursor))
        self.assertFalse(guide.GetVisibility())
        line.stop_drawing()
        self.assertNotIn('sketch_line_reference', plotter.actors)

        graph = FeatureGraph.from_data(manager.merged_history_graph().to_data())
        params = graph.features[1].parameters
        start, joint, end = params['entities'][1]['points']
        self.assertIn({'kind': 'parallel', 'entities': [[start, joint], [a, b]]}, params['constraints'])
        self.assertIn({'kind': 'perpendicular', 'entities': [[joint, end], [start, joint]]}, params['constraints'])
        graph = move_sketch_point(graph, sketch.id, b, (3, 6))
        points = graph.results[sketch.id].constraint_status.points
        side = points[joint] - points[start]
        support = points[b] - points[a]
        self.assertAlmostEqual(np.linalg.det([side, support]), 0.)
        self.assertAlmostEqual(np.dot(side, points[end] - points[joint]), 0.)
        self.assertAlmostEqual(np.linalg.norm(side), 4.)
        self.assertAlmostEqual(abs(side[1] / side[0]), 2.)

    def test_tangent_line_hint_attaches_to_a_draft_circle_and_follows_its_radius(self):
        import numpy as np
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import add_sketch_constraint, set_circle_radius

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = ActionManager(plotter)
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketch_snap_hint_callback = Mock()
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'other': [20, 0]},
            'entities': [{'type': 'circle', 'center': 'other', 'radius': 1}],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.sketchs_data[1] = {'sketch_func': [
            SimpleNamespace(type='point', points=[(-12, 10, 0)]),
            SimpleNamespace(type='circle', points=[(0, 0, 0), (3, 0, 0)], center=np.zeros(3), radius=3.),
        ]}
        manager.activate_line_mode()
        line = manager.active_tool
        self.assertTrue(line.place_sketch_point((6, 0, 0)))

        point = np.array([1.5, 1.5 * np.sqrt(3), 0])
        cursor = point + (.05, -.04, 0)
        line.draw_preview(position=cursor)
        guide = plotter.actors['sketch_line_reference']
        self.assertFalse(guide.GetPickable())
        self.assertTrue(guide.GetVisibility())
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_line_circle')
        np.testing.assert_allclose(np.linalg.norm(guide.mapper.dataset.points, axis=1), 3.)
        np.testing.assert_allclose(plotter.actors['preview_line_actor'].mapper.dataset.points[-1], point)
        self.assertFalse(line.point_snaps)

        line.precision_values['Length'] = 1.
        line.draw_preview(position=cursor)
        self.assertFalse(guide.GetVisibility())
        self.assertNotEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_line_circle')
        line.precision_values.clear()
        line.draw_preview(position=cursor)
        self.assertTrue(guide.GetVisibility())
        self.assertTrue(line.place_sketch_point(cursor))
        np.testing.assert_allclose(line.points[-1], point)
        self.assertFalse(guide.GetVisibility())
        line.stop_drawing()

        graph = FeatureGraph.from_data(manager.merged_history_graph().to_data())
        params = graph.features[1].parameters
        center = params['entities'][1]['center']
        start, end = params['entities'][2]['points']
        self.assertIn({'kind': 'tangent_line_circle', 'entities': [[start, end], [center, '@circle:1'], end]},
                      params['constraints'])
        for name, position in ((center, [0, 0]), (start, [6, 0])):
            graph = add_sketch_constraint(graph, sketch.id, {'kind': 'fixed', 'entities': [name], 'value': position})
        graph = set_circle_radius(graph, sketch.id, 1, 4.)
        state = graph.results[sketch.id].constraint_status
        radial = state.points[end] - state.points[center]
        self.assertAlmostEqual(np.linalg.norm(radial), state.radii['@circle:1'])
        self.assertAlmostEqual(np.dot(radial, state.points[end] - state.points[start]), 0.)
        self.assertGreater(np.linalg.norm(state.points[end] - point[:2]), .5)

    def test_tangent_line_hint_uses_the_bounded_arc_and_follows_an_arc_edit(self):
        import numpy as np
        import pyvista as pv
        from UI.model.constraints import arc_center_radius
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import move_sketch_point

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = ActionManager(plotter)
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_snap_hint_callback = Mock()
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-4, 0], 'b': [4, 0], 'm': [0, 4]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
            'constraints': [
                {'kind': 'fixed', 'entities': ['a'], 'value': [-4, 0]},
                {'kind': 'fixed', 'entities': ['b'], 'value': [4, 0]},
            ],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activate_line_mode()
        line = manager.active_tool
        self.assertTrue(line.place_sketch_point((7, 0, 0)))

        point = np.array([16 / 7, 4 * np.sqrt(1 - (4 / 7)**2), 0])
        line.draw_preview(position=point * (1, -1, 1))
        self.assertNotEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_line_arc')
        self.assertNotIn('sketch_line_reference', plotter.actors)
        cursor = point + (.04, .03, 0)
        line.draw_preview(position=cursor)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_line_arc')
        guide = plotter.actors['sketch_line_reference']
        samples = guide.mapper.dataset.points
        self.assertTrue(np.all(samples[:, 1] >= -1e-7))
        np.testing.assert_allclose(np.linalg.norm(samples, axis=1), 4.)
        self.assertTrue(line.place_sketch_point(cursor))
        np.testing.assert_allclose(line.points[-1], point)
        line.stop_drawing()
        self.assertNotIn('sketch_line_reference', plotter.actors)

        graph = FeatureGraph.from_data(manager.merged_history_graph().to_data())
        params = graph.features[1].parameters
        start, end = params['entities'][1]['points']
        self.assertIn({'kind': 'tangent_line_arc', 'entities': [[start, end], ['a', 'b', 'm'], end]},
                      params['constraints'])
        graph = move_sketch_point(graph, sketch.id, 'm', (0., 5.))
        solved = graph.results[sketch.id].constraint_status.points
        center, radius = arc_center_radius(*(solved[name] for name in ('a', 'b', 'm')))
        radial = solved[end] - center
        self.assertAlmostEqual(np.linalg.norm(radial), radius)
        self.assertAlmostEqual(np.dot(radial, solved[end] - solved[start]), 0.)
        self.assertGreater(solved[end][1], 0.)
        self.assertGreater(np.linalg.norm(solved[end] - point[:2]), .25)

    def test_arc_tangent_from_a_line_endpoint_keeps_its_joint_after_editing_the_line(self):
        import numpy as np
        import pyvista as pv
        from UI.model.constraints import arc_center_radius
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import move_sketch_point

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = ActionManager(plotter)
        manager.sketch_editing = True
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_snap_hint_callback = Mock()
        plane = Feature.create('Plane', 'datum_plane', {})
        joint, other = 'A1.P1', 'A1.P2'
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {joint: [0, 0], other: [-5, 0]},
            'entities': [{'type': 'line', 'points': [other, joint]}],
            'constraints': [{'kind': 'fixed', 'entities': [other], 'value': [-5, 0]}],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activate_curve_mode()
        arc = manager.active_tool
        start_cursor = (.06, .04, 0)
        arc.draw_preview_line(position=start_cursor)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'coincident')
        guide = plotter.actors['sketch_arc_reference']
        self.assertFalse(guide.GetPickable())
        np.testing.assert_allclose(guide.mapper.dataset.points, ((-5, 0, 0), (0, 0, 0)))
        self.assertTrue(arc.place_sketch_point(start_cursor))
        np.testing.assert_allclose(arc.points[0], (0, 0, 0))
        self.assertTrue(arc.place_sketch_point((4, 4, 0)))

        arc.draw_preview_line(position=(1.5, 2.5, 0))
        self.assertIsNone(manager.sketch_snap_hint_callback.call_args.args[1])
        self.assertFalse(guide.GetVisibility())
        cursor = (2.86, 1.21, 0)
        arc.draw_preview_line(position=cursor)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_line_arc')
        self.assertIs(plotter.actors['sketch_arc_reference'], guide)
        samples = plotter.actors['preview_line_actor'].mapper.dataset.points.copy()
        np.testing.assert_allclose(np.linalg.norm(samples - (0, 4, 0), axis=1), 4.)
        self.assertTrue(arc.place_sketch_point(cursor))
        np.testing.assert_allclose(arc.center, (0, 4, 0), atol=1e-8)
        self.assertNotIn('sketch_arc_reference', plotter.actors)

        graph = FeatureGraph.from_data(manager.history_edit_graph.to_data())
        params = graph.features[1].parameters
        names = params['entities'][1]['points']
        self.assertIn({'kind': 'coincident', 'entities': [names[0], joint]}, params['constraints'])
        self.assertIn({'kind': 'tangent_line_arc', 'entities': [[other, joint], names, names[0]]},
                      params['constraints'])
        graph = move_sketch_point(graph, sketch.id, joint, (0., 1.5))
        solved = graph.results[sketch.id].constraint_status.points
        center, _ = arc_center_radius(*(solved[name] for name in names))
        np.testing.assert_allclose(solved[names[0]], solved[joint], atol=1e-7)
        self.assertAlmostEqual(np.dot(solved[names[0]] - center, solved[joint] - solved[other]), 0.)
        self.assertGreater(np.linalg.norm(solved[names[0]]), 1.)

    def test_arc_tangent_from_a_draft_arc_endpoint_rebuilds_after_editing_the_support(self):
        import numpy as np
        import pyvista as pv
        from UI.model.constraints import arc_center_radius
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_drag import move_sketch_point

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = ActionManager(plotter)
        manager.sketch_editing = True
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketch_snap_hint_callback = Mock()
        manager.sketchs_data[1] = {'sketch_func': [
            SimpleNamespace(type='curve', points=[(-8, 0, 0), (0, 0, 0), (-4, -4, 0)], render_obj={'points': []}),
        ]}
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': []}, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activate_curve_mode()
        arc = manager.active_tool
        self.assertTrue(arc.place_sketch_point((.04, -.04, 0)))
        self.assertTrue(arc.place_sketch_point((4, 4, 0)))
        cursor = (1.21, 2.86, 0)
        arc.draw_preview_line(position=cursor)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'tangent_arc_arc')
        samples = plotter.actors['sketch_arc_reference'].mapper.dataset.points
        np.testing.assert_allclose(np.linalg.norm(samples + (4, 0, 0), axis=1), 4.)
        self.assertTrue(np.all(samples[:, 1] <= 1e-7))
        self.assertTrue(arc.place_sketch_point(cursor))
        np.testing.assert_allclose(arc.center, (4, 0, 0), atol=1e-8)

        graph = FeatureGraph.from_data(manager.history_edit_graph.to_data())
        params = graph.features[1].parameters
        source, target = (item['points'] for item in params['entities'])
        self.assertEqual(params['constraints'], [
            {'kind': 'tangent_arc_arc', 'entities': [target, target[0], source, source[1]]},
        ])
        graph = move_sketch_point(graph, sketch.id, source[2], (-4, -5))
        solved = graph.results[sketch.id].constraint_status.points
        first, _ = arc_center_radius(*(solved[name] for name in source))
        second, _ = arc_center_radius(*(solved[name] for name in target))
        np.testing.assert_allclose(solved[source[1]], solved[target[0]], atol=1e-7)
        self.assertAlmostEqual(np.linalg.det([solved[source[1]] - first, solved[target[0]] - second]), 0.)
        np.testing.assert_allclose(solved[source[2]], (-4, -5), atol=1e-7)
        self.assertGreater(np.linalg.norm(second - (4, 0)), .05)

    def test_exact_angle_overrides_an_incompatible_snap_to_a_draft_line(self):
        import numpy as np
        from UI.model.sketch_capture import capture_sketch

        plotter = SimpleNamespace(camera=SimpleNamespace(parallel_scale=10),
                                  track_click_position=Mock(), add_points=Mock(),
                                  add_mesh=Mock(), remove_actor=Mock(), render=Mock(), disable_picking=Mock())
        manager = ActionManager(plotter)
        manager.snap_to_grid = False
        manager.redraw_sketch_geometry = Mock()
        manager.sketch_snap_hint_callback = Mock()
        manager.activated_sketch_id = 1
        draft = {'sketch_func': [SimpleNamespace(type='line', points=[(0, 0, 0), (8, 0, 0)])]}
        manager.sketchs_data[1] = draft
        manager.activate_line_mode()
        line = manager.active_tool
        line.draw_preview(position=(4, .08, 0))
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'midpoint')
        self.assertTrue(line.place_sketch_point((4, .08, 0)))

        # A first point of an unfinished tool cannot add a dangling constraint.
        def capture():
            return capture_sketch(draft, manager.active_center, manager.u_axis, manager.v_axis)

        self.assertEqual(capture()['constraints'], [])
        cursor = (8, 0, 0)
        line.draw_preview(position=cursor)
        self.assertEqual(manager.sketch_snap_hint_callback.call_args.args[1], 'coincident')
        line.precision_values['Angle'] = 90
        line.draw_preview(position=cursor)
        self.assertIsNone(manager.sketch_snap_hint_callback.call_args.args[1])
        self.assertTrue(line.place_sketch_point(cursor))
        np.testing.assert_allclose(line.points[-1], (4, 4, 0))
        self.assertEqual(capture()['constraints'], [
            {'kind': 'midpoint', 'entities': ['L2.P1', ['L1.P1', 'L1.P2']]},
            {'kind': 'line_angle', 'entities': [['L2.P1', 'L2.P2']], 'value': 90},
        ])

    def test_tangent_arc_inline_radius_previews_and_reopens_as_a_driving_dimension(self):
        import numpy as np
        import pyvista as pv
        from UI.main.sketch_precision_editor import SketchPrecisionEditor
        from UI.model.constraints import arc_center_radius
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.sketch_dimensions import update_sketch_dimension
        from UI.model.snapshot import load_snapshot, save_snapshot

        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(600, 450)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12.
        view.renderer, view.ren_win = plotter.renderer, plotter.ren_win
        view.show()
        manager = ActionManager(plotter)
        manager.sketch_editing = True
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'other': [-5, 0], 'joint': [0, 0], 'end': [4, 4], 'far': [4, 9]},
            'entities': [{'type': 'line', 'points': ['other', 'joint']},
                         {'type': 'line', 'points': ['end', 'far']}],
            'constraints': [
                {'kind': 'fixed', 'entities': [name], 'value': point}
                for name, point in [('other', [-5, 0]), ('joint', [0, 0]), ('end', [4, 4]), ('far', [4, 9])]
            ],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        def cancel():
            layout = SimpleNamespace(action_manager=manager, update_tool_state=lambda: editor.set_tool(None))
            LayoutManager.disable_active_tool(layout, cancel_drawing=True)

        editor = SketchPrecisionEditor(view, Mock(), cancel)
        manager.sketch_pointer_callback = editor.cursor_changed
        redraw = manager.sketch_input_changed

        def sync(tool):
            redraw(tool)
            editor.set_tool(manager.active_tool)

        manager.sketch_input_changed = sync
        cursor = np.array([4.04, 4.02, 0.])
        manager._screen_to_sketch_plane = lambda: cursor
        manager.activate_curve_mode(tangent=True)
        arc = manager.active_tool
        editor.set_tool(arc)
        self.assertTrue(editor.isHidden())
        self.assertTrue(arc.place_sketch_point((0, 0, 0)))
        self.app.processEvents()
        field = editor.fields[0]
        self.assertTrue(field.isVisible())
        arc.draw_preview(position=cursor)
        self.assertEqual(field.text(), '4')

        field.selectAll()
        QtTest.QTest.keyClicks(field, '-1')
        self.assertTrue(field.property('invalidSketchValue'))
        self.assertFalse(arc.place_sketch_point(cursor))
        self.assertEqual(len(arc.points), 1)
        self.assertFalse(plotter.actors['preview_line_actor'].GetVisibility())
        field.selectAll()
        QtTest.QTest.keyClicks(field, '4')
        self.assertTrue(arc.placement(cursor)[2], 'A compatible end snap should be retained.')
        field.selectAll()
        QtTest.QTest.keyClicks(field, '3+3')
        self.assertFalse(field.property('invalidSketchValue'))
        self.assertFalse(arc.placement(cursor)[2], 'An incompatible end snap must not constrain the arc.')
        samples = plotter.actors['preview_line_actor'].mapper.dataset.points.copy()
        np.testing.assert_allclose(np.linalg.norm(samples - (0, 6, 0), axis=1), 6., atol=1e-7)
        np.testing.assert_allclose(samples[-1], (6, 6, 0.), atol=1e-7)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.isHidden())
        self.assertFalse(arc.is_drawing)
        np.testing.assert_allclose(arc.points[1], samples[-1], atol=1e-7)

        graph = manager.history_edit_graph
        params = graph.features[1].parameters
        refs = params['entities'][-1]['points']
        index, dimension = next((index, item) for index, item in enumerate(params['constraints'])
                                if item['kind'] == 'arc_radius')
        self.assertEqual(dimension, {'kind': 'arc_radius', 'entities': [refs], 'value': '3+3'})
        self.assertIn({'kind': 'tangent_line_arc', 'entities': [['other', 'joint'], refs, refs[0]]},
                      params['constraints'])
        self.assertFalse(any(refs[1] in item['entities'] for item in params['constraints']))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'TangentArc.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), graph.to_data())
        edited = update_sketch_dimension(reopened, sketch.id, dimension, '8', index)
        solved = edited.results[sketch.id].constraint_status.points
        center, radius = arc_center_radius(*(solved[name] for name in refs))
        self.assertAlmostEqual(radius, 8.)
        np.testing.assert_allclose(solved[refs[0]], solved['joint'], atol=1e-7)
        self.assertAlmostEqual(np.dot(solved[refs[0]] - center, solved['joint'] - solved['other']), 0.)

        manager.activate_curve_mode(tangent=True)
        cancelled = manager.active_tool
        before = graph.to_data()
        self.assertTrue(cancelled.place_sketch_point((0, 0, 0)))
        self.app.processEvents()
        field.selectAll()
        QtTest.QTest.keyClicks(field, '12')
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
        self.assertTrue(editor.isHidden())
        self.assertIsNone(manager.active_tool)
        self.assertFalse(any(tool is cancelled for tool in manager.get_current_sketch_data()['sketch_func']))
        self.assertNotIn('preview_line_actor', plotter.actors)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_exact_sketch_input_cycles_fields_and_matches_preview_to_placement(self):
        import numpy as np
        import pyvista as pv
        from UI.main.sketch_precision_editor import SketchPrecisionEditor
        from UI.model.tools.Circle import Circle
        from UI.model.tools.Line import Line
        from UI.model.tools.StraightShape import StraightShape

        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(600, 450)
        view.renderer, view.ren_win = plotter.renderer, plotter.ren_win
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        view.show()
        editor = SketchPrecisionEditor(view, Mock(), Mock())
        raw = np.array([3., 2., 0.])
        manager = SimpleNamespace(active_center=np.zeros(3), u_axis=np.array([1., 0., 0.]),
                                  v_axis=np.array([0., 1., 0.]), get_snapped_pos=lambda p: (np.asarray(p), None),
                                  _screen_to_sketch_plane=lambda: raw, redraw_sketch_geometry=Mock(),
                                  sketch_pointer_callback=editor.cursor_changed)
        manager.sketch_input_changed = lambda tool: editor.set_tool(tool if tool.is_drawing else None)

        def start(tool):
            tool.is_drawing = True
            tool.place_sketch_point(np.zeros(3))
            self.app.processEvents()
            self.assertTrue(editor.isVisible())
            tool.draw_preview(position=raw)

        def type_value(index, value):
            field = editor.fields[index]
            field.selectAll()
            QtTest.QTest.keyClicks(field, value)

        line = Line(plotter, {}, manager)
        start(line)
        type_value(0, '2+3')
        QtTest.QTest.keyClick(editor.fields[0], QtCore.Qt.Key_Tab)
        self.assertTrue(editor.fields[1].hasFocus())
        type_value(1, '90')
        QtTest.QTest.keyClick(editor.fields[1], QtCore.Qt.Key_Tab, QtCore.Qt.ShiftModifier)
        self.assertTrue(editor.fields[0].hasFocus())
        np.testing.assert_allclose(plotter.actors['preview_line_actor'].GetBounds(), (0, 0, 0, 5, 0, 0), atol=1e-7)
        QtTest.QTest.keyClick(editor.fields[0], QtCore.Qt.Key_Return)
        np.testing.assert_allclose(line.points[-1], [0, 5, 0], atol=1e-7)
        self.assertFalse(line.precision_values)
        line.stop_drawing()
        editor.set_tool(None)

        rectangle = StraightShape(plotter, {}, manager, 'center_rectangle')
        start(rectangle)
        type_value(0, '4')
        type_value(1, '6')
        bounds = (-2, 2, -3, 3, 0, 0)
        np.testing.assert_allclose(plotter.actors['straight_shape_preview'].GetBounds(), bounds)
        rectangle.place_sketch_point(raw)
        corners = np.asarray(rectangle.points)
        np.testing.assert_allclose(corners.min(axis=0), [-2, -3, 0])
        np.testing.assert_allclose(corners.max(axis=0), [2, 3, 0])
        self.assertTrue(editor.isHidden())

        circle = Circle(plotter, {}, manager)
        start(circle)
        type_value(0, '-2')
        self.assertTrue(editor.fields[0].property('invalidSketchValue'))
        self.assertFalse(circle.place_sketch_point(raw))
        type_value(0, '2.5')
        np.testing.assert_allclose(plotter.actors['preview_line_actor'].GetBounds(), [-2.5, 2.5, -2.5, 2.5, 0, 0])
        self.assertTrue(editor.confirm())
        self.assertAlmostEqual(circle.radius, 2.5)

    def test_parametric_timeline_preview_restores_the_current_model(self):
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph

        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 1]})
        scale = Feature.create('Scale', 'scale', {'factor': 2}, box.id)
        graph = FeatureGraph([box, plane, scale])
        manager = ActionManager(plotter)
        manager.install_parametric_graph(FeatureGraph([box]))
        manager.install_parametric_graph(graph)
        last_plane = Feature.create('Another plane', 'datum_plane', {'origin': [0, 0, 2]})
        manager.install_parametric_graph(FeatureGraph([box, plane, scale, last_plane]))
        self.assertTrue(manager.undo_solid())
        graph = manager.parametric_graph
        saved = graph.to_data()
        undo_before, redo_before = manager.graph_undo.copy(), manager.graph_redo.copy()
        self.assertTrue(undo_before and redo_before)
        main_actor = plotter.actors['main_part']
        current_shape = manager.current_part

        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.timeline_preview = None
        owner.main_layout = QtWidgets.QVBoxLayout(viewport)
        owner.tool_tabs = QtWidgets.QTabWidget(viewport)
        owner.model_commands = QtWidgets.QWidget(viewport)
        owner.model_browser = ModelBrowser(viewport)
        owner.escape_shortcut = QtGui.QShortcut(QtGui.QKeySequence('Escape'), viewport)
        owner.escape_shortcut.activated.connect(owner.cancel_selection)
        owner.shortcuts = [owner.escape_shortcut]
        owner.add_timeline()
        owner.refresh_timeline()
        owner.history_preview_action.trigger()
        self.assertTrue(manager.interaction_locked)
        self.assertFalse(main_actor.GetVisibility())
        self.assertFalse(owner.tool_tabs.isEnabled())
        self.assertEqual(owner.timeline_preview.solid_id, scale.id)
        slider = owner.history_slider
        self.assertEqual((slider.minimum(), slider.maximum(), slider.value()), (0, 3, 3))

        owner.timeline_controls[1].click()
        self.assertEqual(owner.timeline_widget.currentRow(), 2)
        self.assertEqual(slider.value(), 2)
        self.assertEqual(owner.timeline_preview.solid_id, box.id)
        bounds = owner.timeline_preview.actor.GetBounds()
        self.assertAlmostEqual(bounds[1] - bounds[0], 2.)
        actor = owner.timeline_preview.actor
        owner.timeline_controls[1].click()
        self.assertIs(owner.timeline_preview.actor, actor)
        owner.timeline_controls[0].click()
        self.assertIsNone(owner.timeline_preview.actor)
        self.assertIs(manager.current_part, current_shape)

        owner.history_preview_action.trigger()
        self.assertIsNone(owner.timeline_preview)
        self.assertTrue(main_actor.GetVisibility())
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(owner.tool_tabs.isEnabled())
        self.assertEqual(owner.timeline_widget.currentRow(), 3)

        owner.history_preview_action.trigger()
        owner.history_play_button.click()
        timer = owner.history_playback_timer
        self.assertTrue(timer.isActive())
        self.assertEqual(owner.timeline_widget.currentRow(), 0)
        self.assertEqual(owner.history_play_button.text(), 'Pause')
        owner.history_speed.setCurrentIndex(2)
        self.assertEqual(timer.interval(), 500)
        timer.timeout.emit()
        self.assertEqual(owner.timeline_preview.solid_id, box.id)
        self.assertEqual(slider.value(), 1)
        owner.history_play_button.click()
        self.assertFalse(timer.isActive())
        timer.timeout.emit()
        self.assertEqual(owner.timeline_widget.currentRow(), 1)
        owner.history_play_button.click()
        timer.timeout.emit()
        self.assertEqual(owner.timeline_widget.currentRow(), 2)
        timer.timeout.emit()
        self.assertEqual(owner.timeline_preview.solid_id, scale.id)
        self.assertFalse(timer.isActive())
        self.assertEqual(owner.history_play_button.text(), 'Play')

        slider.setSliderDown(True)
        slider.setSliderPosition(1)
        self.assertEqual(owner.timeline_widget.currentRow(), 1)
        self.assertEqual(owner.timeline_preview.solid_id, box.id)
        slider.setSliderPosition(0)
        self.assertEqual(owner.timeline_widget.currentRow(), 0)
        self.assertIsNone(owner.timeline_preview.actor)
        slider.setSliderDown(False)
        self.assertFalse(timer.isActive())

        owner.history_play_button.click()
        timer.timeout.emit()
        self.assertEqual(owner.timeline_widget.currentRow(), 1)
        slider.setSliderDown(True)
        self.assertFalse(timer.isActive())
        slider.setSliderPosition(2)
        timer.timeout.emit()
        self.assertEqual(owner.timeline_widget.currentRow(), 2)
        self.assertEqual(owner.timeline_preview.solid_id, box.id)
        slider.setSliderDown(False)
        self.assertTrue(timer.isActive())
        timer.timeout.emit()
        self.assertEqual(slider.value(), 3)
        self.assertFalse(timer.isActive())

        owner.history_play_button.click()
        slider.setSliderDown(True)
        slider.setSliderPosition(1)
        self.assertTrue(owner.history_resume_after_scrub)
        owner.escape_shortcut.activated.emit()
        slider.sliderReleased.emit()
        timer.timeout.emit()
        self.assertFalse(timer.isActive())
        self.assertFalse(slider.isSliderDown())
        self.assertIsNone(owner.timeline_preview)
        self.assertTrue(main_actor.GetVisibility())
        self.assertIs(manager.current_part, current_shape)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(owner.timeline_widget.currentRow(), 3)
        self.assertEqual(graph.to_data(), saved)
        self.assertEqual(manager.graph_undo, undo_before)
        self.assertEqual(manager.graph_redo, redo_before)

    def tearDown(self):
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()
        gc.collect()

    def test_dark_theme_keeps_operation_fields_and_status_text_readable(self):
        from PySide6 import QtGui
        from UI.main.theme import apply_theme

        def luminance(color):
            channels = [color.redF(), color.greenF(), color.blueF()]
            linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                      for value in channels]
            return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))

        def check_contrast(widget, foreground, background):
            palette = widget.palette()
            a, b = sorted(luminance(palette.color(role)) for role in (foreground, background))
            self.assertGreaterEqual((b + .05) / (a + .05), 4.5)

        original = self.app.palette()
        window = QtWidgets.QMainWindow()
        panel = QtWidgets.QFrame(window)
        panel.setObjectName('operationPanel')
        window.setCentralWidget(panel)
        layout = QtWidgets.QVBoxLayout(panel)
        field = QtWidgets.QLineEdit('12.5', panel)
        warning = QtWidgets.QLabel('Invalid extrusion', panel)
        warning.setProperty('role', 'error')
        layout.addWidget(field)
        layout.addWidget(warning)
        window.statusBar().showMessage('Select a face')
        try:
            apply_theme(window, dark=True)
            window.show()
            self.app.processEvents()
            roles = QtGui.QPalette.ColorRole
            check_contrast(field, roles.Text, roles.Base)
            check_contrast(field, roles.HighlightedText, roles.Highlight)
            check_contrast(warning, roles.WindowText, roles.Window)
            check_contrast(window.statusBar(), roles.WindowText, roles.Window)
            self.assertLess(luminance(field.palette().color(roles.Base)), .1)
            apply_theme(window, dark=False)
            self.app.processEvents()
            check_contrast(field, roles.Text, roles.Base)
            self.assertGreater(luminance(field.palette().color(roles.Base)), .7)
        finally:
            window.close()
            self.app.setPalette(original)

    def test_embedded_dialog_can_collapse_and_accept(self):
        panel = QtWidgets.QFrame()
        layout = QtWidgets.QVBoxLayout(panel)
        title = QtWidgets.QToolButton()
        title.setCheckable(True)
        scroll = QtWidgets.QScrollArea()
        content = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(title)
        layout.addWidget(scroll)
        title.toggled.connect(scroll.setVisible)
        owner = SimpleNamespace(operation_title=title, operation_content=content,
                                operation_panel=panel, operation_scroll=scroll)
        dialog = QtWidgets.QDialog()
        dialog.setWindowTitle('Extrude')
        finished = Mock()
        dialog.finished.connect(finished)
        LayoutManager.show_operation_panel(owner, dialog)
        self.app.processEvents()
        self.assertFalse(dialog.isWindow())
        self.assertEqual(dialog.parentWidget(), content)
        title.setChecked(False)
        self.assertTrue(scroll.isHidden())
        finished.assert_not_called()
        title.setChecked(True)
        dialog.accept()
        finished.assert_called_once_with(QtWidgets.QDialog.Accepted)
        panel.close()

    def test_perspective_clipping_preserves_depth_precision_and_nearby_geometry(self):
        for camera_z, expected_near in ((10., 1.), (1.01, .009), (.5, .001)):
            with self.subTest(camera_z=camera_z):
                camera = SimpleNamespace(GetParallelProjection=lambda: False,
                                         GetClippingRange=lambda: (1., 100.),
                                         GetPosition=lambda: (0., 0., camera_z),
                                         GetDirectionOfProjection=lambda: (0., 0., -1.),
                                         SetClippingRange=Mock())
                renderer = SimpleNamespace(ComputeVisiblePropBounds=lambda: (-1, 1, -1, 1, -1, 1),
                                           ResetCameraClippingRange=Mock())
                manager = ActionManager(None)
                manager.plotter = SimpleNamespace(camera=camera, renderer=renderer)
                manager.refresh_camera_clipping()
                (near, far), _ = camera.SetClippingRange.call_args
                self.assertAlmostEqual(near, expected_near)
                self.assertEqual(far, 120.)

    def test_origin_planes_fit_depth_with_the_empty_scene_camera(self):
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(500, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        camera = plotter.camera
        camera.position = (.25, .25, .25)
        camera.focal_point = (0, 0, 0)
        camera.up = (0, 0, 1)
        camera.ParallelProjectionOn()
        camera.parallel_scale = 7
        observer = camera.AddObserver('ModifiedEvent', manager.refresh_camera_clipping)
        self.addCleanup(camera.RemoveObserver, observer)

        def screen_point():
            plotter.renderer.SetWorldPoint(2., 1., 0., 1.)
            plotter.renderer.WorldToDisplay()
            return plotter.renderer.GetDisplayPoint()[:2]

        before = screen_point()
        initial_distance = camera.GetDistance()
        manager.show_origin_planes()
        np.testing.assert_allclose(screen_point(), before, atol=1e-6)
        self.assertLess(camera.clipping_range[0], 0.)
        self.assertAlmostEqual(camera.GetDistance(), initial_distance)
        vertices = np.concatenate([pv.wrap(plotter.actors[name].GetMapper().GetInput()).points
                                   for name in manager.start_helper_planes])
        for yaw, pitch in ((0, 0), (30, 20), (55, -42), (-73, 28)):
            camera.Azimuth(yaw)
            camera.Elevation(pitch)
            camera.OrthogonalizeViewUp()
            depths = (vertices - np.asarray(camera.position)) @ camera.GetDirectionOfProjection()
            near, far = camera.clipping_range
            self.assertTrue(np.all((near < depths) & (depths < far)))
            self.assertEqual(camera.parallel_scale, 7)
            self.assertEqual(camera.focal_point, (0., 0., 0.))

    def test_origin_plane_pads_follow_zoom_and_pick_the_actual_zero(self):
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plotter.view_isometric()
        plotter.enable_parallel_projection()
        camera = plotter.camera
        camera.parallel_scale = 1.7
        manager.show_origin_planes()
        plotter.show(auto_close=False)

        corners = {}
        for plane, normal_axis in (('XY', 2), ('XZ', 1), ('YZ', 0)):
            points = pv.wrap(plotter.actors[f'helper_{plane}'].GetMapper().GetInput()).points
            np.testing.assert_array_equal(points, manager.project_plane_mesh(('origin', plane)).points)
            np.testing.assert_allclose(points[:, normal_axis], 0, atol=1e-7)
            along = np.delete(points, normal_axis, axis=1)
            self.assertTrue(np.all(along > 0) and np.all(along < 1))
            corners[plane] = points.copy()

        def display(point):
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            return np.asarray(plotter.renderer.GetDisplayPoint()[:2])

        def width():
            return np.ptp([display(point)[0] for point in corners['XY']])

        original_width = width()
        self.assertGreater(original_width, 30)
        self.assertLess(original_width, 140)
        camera.parallel_scale /= 2
        self.assertAlmostEqual(width(), 2 * original_width)
        camera.parallel_scale *= 4
        self.assertAlmostEqual(width(), original_width / 2)

        manager._start_sketch = Mock()
        for plane, normal in (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0))):
            x, y = display(corners[plane].mean(axis=0))
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._select_sketch_plane()
            actual_normal, origin = manager._start_sketch.call_args.args
            np.testing.assert_array_equal(actual_normal, normal)
            np.testing.assert_array_equal(origin, (0, 0, 0))

        camera.ParallelProjectionOff()
        perspective_width = width()
        camera.Dolly(2.)
        self.assertGreater(width(), perspective_width)
        camera.Dolly(.5)
        self.assertAlmostEqual(width(), perspective_width)

    def test_preview_mesh_preserves_outward_normals_and_bore_winding(self):
        import build123d as cad
        import numpy as np
        from UI.model.ModelConverter import b123d_to_pro_mesh

        part = cad.Box(10, 8, 14) - cad.Cylinder(2.5, 14)
        mesh = b123d_to_pro_mesh(part)
        centers = mesh.cell_centers().points
        for index, face in enumerate(part.faces()):
            selected = mesh.cell_data['face_id'] == index
            normals = mesh.cell_normals[selected]
            if face.geom_type == cad.GeomType.PLANE:
                np.testing.assert_allclose(normals @ np.asarray(tuple(face.normal_at())), 1., atol=1e-6)
            else:
                radial = centers[selected, :2]
                unit = radial / np.linalg.norm(radial, axis=1, keepdims=True)
                self.assertTrue(np.all(np.sum(normals[:, :2] * unit, axis=1) < -.99))

    def test_origin_plane_outline_follows_plane_visibility_and_cleanup(self):
        import pyvista as pv

        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.show_origin_planes()
        name = 'helper_XY'
        plane = plotter.actors[name]
        outline = manager.origin_plane_outlines[name]
        overlay = plotter._fluent_overlay_renderer
        self.assertEqual(plane.GetMapper().GetInput().GetNumberOfCells(), 1)
        self.assertFalse(outline.GetPickable())
        self.assertFalse(plotter.renderer.HasViewProp(outline))
        self.assertTrue(overlay.HasViewProp(outline))
        self.assertTrue(outline.IsA('vtkActor2D'))
        browser = ModelBrowser(viewport)
        browser.refresh(manager)
        origin_xy = browser.groups['Origin'].child(0)
        origin_xy.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(plane.GetVisibility() or outline.GetVisibility())
        origin_xy.setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(plane.GetVisibility() and outline.GetVisibility())
        manager._clear_origin_planes()
        manager.activate_sketch_mode()
        outline = manager.origin_plane_outlines[name]
        self.assertTrue(manager.cancel_pending_selection())
        self.assertNotIn(name, plotter.actors)
        self.assertFalse(overlay.HasViewProp(outline))
        self.assertFalse(manager.origin_plane_outlines)

    def test_origin_plane_fills_do_not_cover_outlines_when_rotated(self):
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(500, 440))
        self.addCleanup(plotter.close)
        plotter.ren_win.SetAlphaBitPlanes(1)
        plotter.ren_win.SetMultiSamples(0)
        plotter.renderer.SetUseDepthPeeling(True)
        plotter.set_background('#293544')
        manager = ActionManager(plotter)
        manager.show_origin_planes()
        fills = [plotter.actors[name] for name in manager.start_helper_planes]
        outlines = list(manager.origin_plane_outlines.values())
        colors = [np.rint(np.asarray(actor.GetProperty().GetColor()) * 255).astype(int) for actor in outlines]
        edges = [pv.wrap(fill.GetMapper().GetInput()).extract_feature_edges(
            boundary_edges=True, feature_edges=False, manifold_edges=False, non_manifold_edges=False)
            for fill in fills]
        for parallel in (False, True):
            plotter.camera.SetParallelProjection(parallel)
            plotter.camera.SetParallelScale(1.6)
            for position in ((2.6, 3, 2.5), (-2.9, 2.3, 1.9), (.2, -3.6, 1.2)):
                with self.subTest(parallel=parallel, position=position):
                    plotter.camera.position = position
                    plotter.camera.focal_point = (0, 0, 0)
                    plotter.camera.up = (0, 0, 1)
                    plotter.reset_camera_clipping_range()
                    plotter.render()
                    with_fills = plotter.screenshot(return_img=True)[..., :3]
                    for fill, outline in zip(fills, outlines):
                        fill.SetVisibility(False)
                        outline.SetVisibility(True)
                    plotter.render()
                    outlines_only = plotter.screenshot(return_img=True)[..., :3]
                    for fill in fills:
                        fill.SetVisibility(True)
                    self.assertGreater(np.count_nonzero(np.any(with_fills != outlines_only, axis=-1)), 500)
                    for color in colors:
                        stroke = np.all(outlines_only == color, axis=-1)
                        self.assertGreater(np.count_nonzero(stroke), 70)
                        np.testing.assert_array_equal(with_fills[stroke], outlines_only[stroke])
                    height, width = with_fills.shape[:2]
                    # Near-coincident outlines can occupy the same pixel.
                    outline_pixels = np.zeros((height, width), dtype=bool)
                    for color in colors:
                        outline_pixels |= np.all(abs(with_fills.astype(int) - color) <= 4, axis=-1)
                    for border in edges:
                        for cell in border.cell:
                            start, end = cell.points
                            samples = 0
                            visible_samples = 0
                            for fraction in np.linspace(.07, .93, 12):
                                point = start + (end - start) * fraction
                                plotter.renderer.SetWorldPoint(*point, 1.)
                                plotter.renderer.WorldToDisplay()
                                x, y, depth = plotter.renderer.GetDisplayPoint()
                                x, y = round(x), height - 1 - round(y)
                                if 2 <= x < width - 2 and 2 <= y < height - 2 and 0 <= depth <= 1:
                                    samples += 1
                                    visible_samples += np.any(outline_pixels[y-2:y+3, x-2:x+3])
                            self.assertGreaterEqual(visible_samples, samples - 1)

    def panel_owner(self):
        panel = QtWidgets.QFrame()
        panel_layout = QtWidgets.QVBoxLayout(panel)
        title = QtWidgets.QToolButton()
        title.setCheckable(True)
        scroll = QtWidgets.QScrollArea()
        content = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(content)
        scroll.setWidget(content)
        panel_layout.addWidget(title)
        panel_layout.addWidget(scroll)
        title.toggled.connect(scroll.setVisible)
        panel.hide()
        owner = SimpleNamespace(operation_title=title, operation_content=content,
                                operation_panel=panel, operation_scroll=scroll)
        owner.show_operation_panel = lambda dialog: LayoutManager.show_operation_panel(owner, dialog)
        return owner

    def test_input_selection_is_embedded_and_cancel_cleans_panel(self):
        owner = self.panel_owner()
        inputs = PanelInputs(owner)
        def accept():
            dialog = owner.operation_content.findChild(QtWidgets.QInputDialog)
            self.assertFalse(dialog.isWindow())
            dialog.setTextValue('second')
            dialog.accept()
        QtCore.QTimer.singleShot(0, accept)
        self.assertEqual(inputs.getItem(None, 'Curve', 'Select:', ['first', 'second'], 0, False), ('second', True))
        self.assertTrue(owner.operation_panel.isHidden())
        QtCore.QTimer.singleShot(0, lambda: owner.operation_content.findChild(QtWidgets.QInputDialog).reject())
        self.assertEqual(inputs.getInt(None, 'Polygon', 'Sides:', 6, 3, 128), (6, False))
        self.assertTrue(owner.operation_panel.isHidden())

    def test_nested_prompt_restores_previous_editor(self):
        owner = self.panel_owner()
        inputs = PanelInputs(owner)
        editor = QtWidgets.QDialog()
        editor.setWindowTitle('Sketch')
        owner.show_operation_panel(editor)
        def accept():
            prompt = owner.operation_content.findChild(QtWidgets.QInputDialog)
            self.assertTrue(editor.isHidden())
            prompt.accept()
        QtCore.QTimer.singleShot(0, accept)
        self.assertEqual(inputs.getText(None, 'NURBS', 'Weight:', text='2'), ('2', True))
        self.assertFalse(editor.isHidden())
        self.assertEqual(owner.operation_title.text(), 'Sketch')
        owner.operation_panel.close()

    def test_ordinary_model_panels_dock_under_cube_and_restore_nested_editor(self):
        from UI.main.offset_surface_dialog import OffsetSurfaceDialog

        owner = LayoutManager.__new__(LayoutManager)
        frame = QtWidgets.QFrame()
        owner.render_container = frame
        self.addCleanup(frame.close)
        owner.show_scene_context_menu = Mock()
        owner.browser_toggle = QtWidgets.QToolButton(frame)
        owner.view_menu = QtWidgets.QMenu(frame)
        owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **kw: QtWidgets.QWidget(parent)):
            owner.add_3d_viewport()
        frame.resize(960, 720)
        frame.show()
        frame.activateWindow()
        panel = owner.operation_panel
        footprint = [146, 152]
        panel.navigation_size = lambda: tuple(footprint)
        outer = QtWidgets.QDialog()
        outer.setWindowTitle('Modeling tool')
        form = QtWidgets.QFormLayout(outer)
        fields = []
        for i in range(32):
            field = QtWidgets.QLineEdit(str(i), outer)
            fields.append(field)
            form.addRow(f'Parameter {i + 1}', field)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(buttons)
        owner.show_operation_panel(outer)
        panel.host_buttons(outer)
        self.app.processEvents()
        panel.queue_reposition()
        fields[17].setFocus()
        self.app.processEvents()
        scrollbar = owner.operation_scroll.verticalScrollBar()
        self.assertGreater(scrollbar.maximum(), 0)
        self.assertIs(self.app.focusWidget(), fields[17])
        scrollbar.setValue(scrollbar.maximum() // 2)
        scroll_position = scrollbar.value()
        self.assertGreater(scroll_position, 0)
        self.assertEqual(panel.geometry().top(), 12 + footprint[1])
        self.assertEqual(panel.geometry().right(), owner.viewport.width() - 13)

        owner.panel_inputs = PanelInputs(owner)
        build = Mock()
        nested = OffsetSurfaceDialog(build, 'mm', 'Source name', .4)
        self.addCleanup(nested.close)
        seen = {}
        def review():
            try:
                seen['parent'] = nested.parentWidget()
                seen['outer_hidden'] = outer.isHidden()
                seen['footer'] = nested.buttons.parentWidget()
                seen['top'] = panel.geometry().top()
            finally:
                nested.reject()
        QtCore.QTimer.singleShot(0, review)
        self.assertEqual(owner.exec_viewport_tool(nested), QtWidgets.QDialog.Rejected)
        build.assert_not_called()
        self.assertEqual(seen, {'parent': owner.operation_content, 'outer_hidden': True,
                                'footer': panel.footer, 'top': 12 + footprint[1]})
        self.assertEqual(owner.operation_title.text(), 'Modeling tool')
        self.assertIs(buttons.parentWidget(), panel.footer)
        self.assertEqual(scrollbar.value(), scroll_position)
        self.assertIs(self.app.focusWidget(), fields[17])

        footprint[:] = [112, 118]
        panel.queue_reposition()
        self.assertEqual(panel.geometry().top(), 12 + footprint[1])
        owner.operation_title.click()
        self.assertTrue(owner.operation_scroll.isHidden())
        self.assertEqual(panel.geometry().top(), 12 + footprint[1])
        frame.resize(960, 160)
        owner.operation_title.click()
        self.app.processEvents()
        panel.queue_reposition()
        self.assertLess(panel.geometry().right(), owner.viewport.width() - footprint[0])
        self.assertTrue(owner.viewport.rect().contains(panel.geometry()))
        self.assertIs(buttons.parentWidget(), panel.footer)
        self.assertTrue(panel.footer.isVisible())
        panel.return_buttons(outer)

    def test_overlay_tracks_right_edge_and_collapses_to_header(self):
        viewport = QtWidgets.QWidget()
        viewport.resize(800, 600)
        panel = OperationPanel(viewport)
        layout = QtWidgets.QVBoxLayout(panel)
        title = QtWidgets.QToolButton()
        title.setCheckable(True)
        title.setChecked(True)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.addWidget(QtWidgets.QLabel('Parameters'))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(content)
        layout.addWidget(title)
        layout.addWidget(scroll)
        panel.title, panel.content, panel.scroll = title, content, scroll
        panel.reposition()
        self.assertEqual(panel.geometry().right(), 787)
        self.assertLess(panel.height(), viewport.height())
        expanded_height = panel.height()
        title.setChecked(False)
        panel.reposition()
        self.assertLess(panel.height(), expanded_height)
        viewport.resize(600, 450)
        panel.reposition()
        self.assertEqual(panel.geometry().right(), 587)

    def test_navigation_widget_remains_uncovered_even_when_collapsed(self):
        viewport = QtWidgets.QWidget()
        viewport.resize(800, 600)
        panel = OperationPanel(viewport)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(1, 1, 1, 1)
        title = QtWidgets.QToolButton()
        title.setCheckable(True)
        title.setChecked(True)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.addWidget(QtWidgets.QLabel('Parameters'))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(content)
        layout.addWidget(title)
        layout.addWidget(scroll)
        title.toggled.connect(scroll.setVisible)
        panel.title, panel.content, panel.scroll = title, content, scroll
        panel.navigation_size = lambda: (140, 140)
        navigation = QtCore.QRect(660, 0, 140, 140)
        panel.reposition()
        self.assertFalse(panel.geometry().intersects(navigation))
        title.setChecked(False)
        panel.reposition()
        self.assertFalse(panel.geometry().intersects(navigation))
        self.assertLessEqual(panel.height(), max(24, title.sizeHint().height()) + 2)
        viewport.resize(800, 180)
        panel.reposition()
        self.assertFalse(panel.geometry().intersects(navigation))

    def test_overlay_reacts_to_content_size_changes(self):
        viewport = QtWidgets.QWidget()
        viewport.resize(800, 600)
        panel = OperationPanel(viewport)
        layout = QtWidgets.QVBoxLayout(panel)
        title = QtWidgets.QToolButton()
        title.setCheckable(True)
        title.setChecked(True)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        label = QtWidgets.QLabel('Details')
        label.setFixedHeight(20)
        content_layout.addWidget(label)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        layout.addWidget(title)
        layout.addWidget(scroll)
        panel.title, panel.content, panel.scroll = title, content, scroll
        content.installEventFilter(panel)
        viewport.show()
        panel.show()
        panel.reposition()
        self.app.processEvents()
        before = panel.height()
        label.setFixedHeight(120)
        for _ in range(4):
            self.app.processEvents()
        self.assertGreater(panel.height(), before)
        viewport.close()

    def test_preview_draws_model_and_handles_in_one_render(self):
        dialog = ExtrudeDialog.__new__(ExtrudeDialog)
        QtWidgets.QDialog.__init__(dialog)
        dialog.handle = SimpleNamespace(sync=Mock())
        dialog.manager = SimpleNamespace(plotter=SimpleNamespace(render=Mock()))
        dialog._finish_preview()
        dialog.handle.sync.assert_called_once_with(render=False)
        dialog.manager.plotter.render.assert_called_once()

    def test_scene_value_editor_synchronizes_and_keeps_offset(self):
        viewport = QtWidgets.QWidget()
        viewport.resize(500, 400)
        viewport.renderer = SimpleNamespace(SetWorldPoint=Mock(), WorldToDisplay=Mock(),
                                            GetDisplayPoint=lambda: (200., 200., .5))
        field = ExtrudeDialog.number(5., -100., 100.)
        editor = SceneValueEditor(viewport, field)
        editor.set_point((1, 2, 3))
        self.assertEqual(editor.editor.value(), 5.)
        field.setValue(12.)
        self.assertEqual(editor.editor.value(), 12.)
        editor.editor.setValue(7.)
        self.assertEqual(field.value(), 7.)
        before = editor.pos()
        editor.offset += QtCore.QPoint(20, 10)
        editor.reposition()
        self.assertEqual(editor.pos() - before, QtCore.QPoint(20, 10))
        editor.dispose()
        viewport.close()

    def test_browser_hides_one_body_without_changing_model(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.ModelConverter import b123d_to_pro_mesh
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 2, 2]})
        pattern = Feature.create('Pattern', 'rectangular_pattern', {'count_x': 2, 'count_y': 1, 'spacing_x': 5, 'spacing_y': 5}, box.id)
        graph = FeatureGraph([box, pattern])
        shape = graph.results[pattern.id]
        mesh = b123d_to_pro_mesh(shape)
        mapper = SimpleNamespace(dataset=mesh, SetInputData=Mock())
        actor = SimpleNamespace(mapper=mapper, SetVisibility=Mock())
        manager = ActionManager(SimpleNamespace(actors={'main_part': actor}, render=Mock()))
        manager.current_part, manager.parametric_graph = shape, graph
        manager.clear_body_selection = Mock()
        viewport = QtWidgets.QWidget()
        browser = ModelBrowser(viewport)
        browser.refresh(manager)
        bodies = browser.groups['Bodies']
        bodies.child(0).setCheckState(0, QtCore.Qt.Unchecked)
        displayed = mapper.SetInputData.call_args.args[0]
        self.assertLess(displayed.n_cells, mesh.n_cells)
        self.assertEqual(len(shape.solids()), 2)
        bodies.child(0).setCheckState(0, QtCore.Qt.Checked)
        self.assertIs(mapper.SetInputData.call_args.args[0], mesh)
        viewport.close()

    def test_body_visibility_tracks_reordering_and_new_bodies(self):
        import build123d as cad
        from UI.model.ModelConverter import b123d_to_pro_mesh
        bodies = [cad.Box(2, 2, 2).moved(cad.Pos(x, 0, 0)) for x in (0, 5, 10)]
        shape = cad.Part(bodies[:2])
        def actor_for(model):
            return SimpleNamespace(mapper=SimpleNamespace(dataset=b123d_to_pro_mesh(model), SetInputData=Mock()), SetVisibility=Mock())
        plotter = SimpleNamespace(actors={'main_part': actor_for(shape)}, render=Mock())
        manager = ActionManager(plotter)
        manager.current_part = shape
        manager.clear_body_selection = Mock()
        manager.status_callback = Mock()
        viewport = QtWidgets.QWidget()
        browser = ModelBrowser(viewport)
        browser.refresh(manager)
        browser.groups['Bodies'].child(0).setCheckState(0, QtCore.Qt.Unchecked)
        settings = browser.export_visibility()
        manager.current_part = cad.Part([bodies[2], bodies[1], bodies[0]])
        plotter.actors['main_part'] = actor_for(manager.current_part)
        browser.refresh(manager)
        self.assertEqual(browser.hidden_bodies, {2})
        browser.reset_visibility()
        browser.restore_visibility(manager, settings)
        self.assertEqual(browser.hidden_bodies, {2})
        viewport.close()

    def test_parametric_body_visibility_survives_resize_and_pattern_growth(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.ModelConverter import b123d_to_pro_mesh
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': ['w', 2, 2]})
        pattern = Feature.create('Pattern', 'rectangular_pattern', {'count_x': 'n', 'count_y': 1, 'spacing_x': 8, 'spacing_y': 8}, box.id)
        graph = FeatureGraph([box, pattern], {'w': 2, 'n': 2})
        def actor_for(shape):
            return SimpleNamespace(mapper=SimpleNamespace(dataset=b123d_to_pro_mesh(shape), SetInputData=Mock()), SetVisibility=Mock())
        shape = graph.results[pattern.id]
        plotter = SimpleNamespace(actors={'main_part': actor_for(shape)}, render=Mock())
        manager = ActionManager(plotter)
        manager.current_part, manager.parametric_graph = shape, graph
        manager.clear_body_selection = Mock()
        manager.status_callback = Mock()
        viewport = QtWidgets.QWidget()
        browser = ModelBrowser(viewport)
        browser.refresh(manager)
        browser.groups['Bodies'].child(1).setCheckState(0, QtCore.Qt.Unchecked)
        settings = browser.export_visibility()
        self.assertEqual(len(settings['hidden_body_ids']), 1)
        graph.set_parameters({'w': 3, 'n': 3})
        manager.current_part = graph.results[pattern.id]
        plotter.actors['main_part'] = actor_for(manager.current_part)
        browser.refresh(manager)
        self.assertEqual(len(browser.hidden_bodies), 1)
        index = next(iter(browser.hidden_bodies))
        self.assertAlmostEqual(list(manager.current_part.solids())[index].center().X, 8.)
        from UI.model.snapshot import save_snapshot, load_snapshot
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'model.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=graph, visibility=browser.export_visibility())
            _, _, _, restored_graph, visibility = load_snapshot(path, include_feature_graph=True, include_visibility=True)
            manager.parametric_graph = restored_graph
            manager.current_part = restored_graph.results[pattern.id]
            plotter.actors['main_part'] = actor_for(manager.current_part)
            browser.reset_visibility()
            browser.restore_visibility(manager, visibility)
            self.assertEqual(len(browser.hidden_bodies), 1)
            self.assertAlmostEqual(list(manager.current_part.solids())[next(iter(browser.hidden_bodies))].center().X, 8.)

    def test_browser_restores_visible_sketch_without_solid(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 2}],
        }, plane.id)
        manager = ActionManager(SimpleNamespace(actors={}, render=Mock()))
        manager.parametric_graph = FeatureGraph([plane, sketch])
        manager.show_parametric_profiles = Mock()
        viewport = QtWidgets.QWidget()
        browser = ModelBrowser(viewport)
        browser.restore_visibility(manager, {
            'hidden_bodies': [], 'visible_planes': [], 'visible_sketch': sketch.id,
        })
        self.assertTrue(browser.groups['Bodies'].isHidden())
        self.assertEqual(browser.groups['Sketches'].child(0).text(0), 'Sketch')
        manager.show_parametric_profiles.assert_called_once_with(sketch.id, append=True)
        viewport.close()

    def test_browser_toggles_and_saves_spatial_only_sketch_visibility(self):
        from UI.model.feature_graph import Feature, FeatureGraph
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Spatial sketch', 'planar_sketch', {'entities': []}, plane.id)
        actor = vtk.vtkActor()
        manager = ActionManager(SimpleNamespace(actors={}, render=Mock()))
        manager.parametric_graph = FeatureGraph([plane, sketch])
        manager.sketch_spatial_by_feature = {sketch.id: [actor]}
        viewport = QtWidgets.QWidget()
        browser = ModelBrowser(viewport)
        browser.refresh(manager)
        item = browser.groups['Sketches'].child(0)
        self.assertEqual(item.checkState(0), QtCore.Qt.Checked)
        self.assertEqual(browser.export_visibility()['visible_sketch'], sketch.id)
        item.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(actor.GetVisibility())
        self.assertIsNone(browser.export_visibility()['visible_sketch'])
        viewport.close()

    def test_arrow_shaft_can_be_dragged(self):
        self.assertAlmostEqual(segment_distance((50, 4), (0, 0), (100, 0)), 4.)
        viewport = QtWidgets.QWidget()
        viewport.resize(200, 200)
        renderer = SimpleNamespace(SetWorldPoint=Mock(), WorldToDisplay=Mock())
        renderer.GetDisplayPoint = lambda: renderer.SetWorldPoint.call_args.args[:3]
        viewport.renderer = renderer
        handle = SimpleNamespace(plotter=viewport, start_drag=Mock(), drag=Mock(), end_drag=Mock())
        hit = ArrowHitFilter(handle)
        ratio = viewport.devicePixelRatioF()
        hit.segments['primary'] = ((20 * ratio, 100 * ratio, 0), (180 * ratio, 100 * ratio, 0))
        QtTest.QTest.mousePress(viewport, QtCore.Qt.LeftButton, pos=QtCore.QPoint(80, 100))
        QtTest.QTest.mouseMove(viewport, QtCore.QPoint(100, 100))
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=QtCore.QPoint(100, 100))
        handle.start_drag.assert_called_once_with('primary')
        self.assertGreaterEqual(handle.drag.call_count, 1)
        handle.end_drag.assert_called_once()
        hit.dispose()

    def test_cube_paints_and_picks_all_regions_without_an_opengl_frame(self):
        import numpy as np
        from UI.main.navigation_cube import CubeScene

        scene = CubeScene()
        renderer = scene.renderer
        for dark, size in ((False, (84, 66)), (True, (192, 180))):
            for direction, vertices, name in REGIONS:
                with self.subTest(dark=dark, region=name):
                    normal = np.asarray(direction, dtype=float)
                    forward = tuple(-normal / np.linalg.norm(normal))
                    up = (0, 0, 1) if direction[0] or direction[1] else (0, 1, 0)
                    image = scene.render(size, forward, up, dark, direction)
                    renderer.SetWorldPoint(*vertices.mean(axis=0), 1.)
                    renderer.WorldToDisplay()
                    x, y, _ = renderer.GetDisplayPoint()
                    self.assertEqual(scene.pick(x, y), (direction, name))
                    self.assertEqual(image.pixelColor(round(x), size[1] - 1 - round(y)).alpha(), 255)
                    self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                    self.assertTrue(scene.window.GetNeverRendered())

    def test_navigation_cube_selects_face_edge_corner_and_home(self):
        import math
        import numpy as np
        import pyvista as pv

        viewport = QtWidgets.QWidget()
        viewport.resize(650, 460)
        self.addCleanup(viewport.close)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Cube())
        plotter.enable_parallel_projection()
        plotter.view_isometric()
        camera = plotter.camera
        home_direction = tuple(camera.GetDirectionOfProjection())
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter = plotter
        owner.action_manager = ActionManager(None)
        owner.action_manager.plotter = plotter
        transition = CameraTransition(viewport, plotter, owner.action_manager)
        cube = NavigationCube(viewport, camera, transition.home)
        cube.viewRequested.connect(transition.orient)
        cube.dragRequested.connect(transition.drag)
        cube.gestureStarted.connect(transition.stop)
        cube.rollRequested.connect(transition.roll)
        cube.faceStepRequested.connect(transition.step_face)
        viewport.show()
        self.app.processEvents()
        self.assertEqual(cube.geometry().right(), viewport.width() - 13)
        mesh = cube.scene.actor.GetMapper().GetInput()
        self.assertEqual((mesh.GetNumberOfPoints(), mesh.GetNumberOfPolys()), (24, 26))
        open_edges = vtk.vtkFeatureEdges()
        open_edges.SetInputData(mesh)
        open_edges.FeatureEdgesOff()
        open_edges.ManifoldEdgesOff()
        open_edges.Update()
        self.assertEqual(open_edges.GetOutput().GetNumberOfCells(), 0)
        self.assertEqual(cube._image().pixelColor(0, 0).alpha(), 0)
        self.assertFalse(cube.mask().contains(QtCore.QPoint(1, 1)))
        self.assertTrue(cube.testAttribute(QtCore.Qt.WA_NativeWindow))
        self.assertFalse(cube.testAttribute(QtCore.Qt.WA_TranslucentBackground))
        self.assertTrue(cube.mask().contains(cube.home.geometry().center()))
        self.assertFalse(cube.mask().contains(cube.home.geometry().topLeft()))
        for button in cube.roll_buttons:
            point = button.pos() + QtCore.QPoint(13, 11)
            self.assertTrue(button.isHidden())
            self.assertFalse(cube.mask().contains(point))

        def set_front():
            camera.SetFocalPoint(2, 3, 4)
            camera.SetPosition(2, -7, 4)
            camera.SetViewUp(0, 0, 1)
            camera.SetParallelScale(6)

        def click(direction):
            image = cube._image()
            vertices = next(vertices for target, vertices, _name in REGIONS if target == direction)
            renderer = cube.scene.renderer
            renderer.SetWorldPoint(*vertices.mean(axis=0), 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            point = QtCore.QPoint(
                round(cube.canvas.x() + x * cube.canvas.width() / image.width()),
                round(cube.canvas.y() + (image.height() - 1 - y) * cube.canvas.height() / image.height()),
            )
            self.assertEqual(cube._target_at(QtCore.QPointF(point))[0], direction)
            start = camera.GetDirectionOfProjection()
            scale = math.sqrt(sum(value * value for value in direction))
            final = -np.asarray(direction) / scale
            QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=point)
            np.testing.assert_allclose(camera.GetDirectionOfProjection(), start, rtol=0, atol=1e-12)
            self.assertEqual(transition.animation.state(), QtCore.QAbstractAnimation.Running)
            transition.animation.setCurrentTime(transition.animation.duration() // 2)
            if not np.allclose(start, final):
                self.assertFalse(np.allclose(camera.GetDirectionOfProjection(), start))
                self.assertFalse(np.allclose(camera.GetDirectionOfProjection(), final))
            transition.animation.setCurrentTime(transition.animation.duration())
            for actual, expected in zip(camera.GetDirectionOfProjection(), direction):
                self.assertAlmostEqual(actual, -expected / scale)
            self.assertEqual(camera.GetFocalPoint(), (2., 3., 4.))
            self.assertAlmostEqual(camera.GetDistance(), 10.)
            self.assertAlmostEqual(camera.GetParallelScale(), 6.)

        set_front()
        # Cube rendering is independent of the model viewport's GL context.
        self.assertIsInstance(cube.scene.window, vtk.vtkGenericOpenGLRenderWindow)
        self.assertTrue(cube.scene.window.GetNeverRendered())
        image = cube._image()
        self.assertEqual(image.pixelColor(image.width() // 2, image.height() // 2).alpha(), 255)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertTrue(cube.scene.window.GetNeverRendered())
        self.app.processEvents()
        for button in cube.face_buttons.values():
            self.assertTrue(button.isVisible())
            self.assertTrue(cube.mask().contains(button.geometry().topLeft() + QtCore.QPoint(2, 3)))
        self.assertTrue(cube.mask().contains(cube.canvas.center()))
        click((0, -1, 1))
        set_front()
        click((1, -1, 1))
        click((0, -1, 0))
        # An external camera orbit changes the targets shown by the cube.
        camera.SetPosition(12, 3, 4)
        camera.SetViewUp(0, 0, 1)
        right_face = QtCore.QPointF(71, 85)
        self.assertEqual(cube._target_at(right_face)[0], (1, 0, 0))
        click((1, 0, 0))

        set_front()
        self.app.processEvents()
        for button in cube.roll_buttons:
            self.assertTrue(button.isVisible())
            self.assertTrue(cube.mask().contains(button.pos() + QtCore.QPoint(13, 11)))
        for button, up in zip(cube.roll_buttons, ((1., 0., 0.), (0., 0., 1.))):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, pos=QtCore.QPoint(13, 11))
            self.assertEqual(transition.animation.state(), QtCore.QAbstractAnimation.Running)
            transition.animation.setCurrentTime(transition.animation.duration())
            np.testing.assert_allclose(camera.GetViewUp(), up, atol=1e-8)
            np.testing.assert_allclose(camera.GetPosition(), (2., -7., 4.), atol=1e-8)
            self.assertAlmostEqual(camera.GetParallelScale(), 6.)
        camera.SetPosition(12, 3, 4)

        def drag():
            start, end = QtCore.QPointF(71, 85), QtCore.QPointF(110, 54)
            for kind, point, changed, held in (
                    (QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
                    (QtCore.QEvent.MouseMove, end, QtCore.Qt.NoButton, QtCore.Qt.LeftButton),
                    (QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.LeftButton, QtCore.Qt.NoButton)):
                self.app.sendEvent(cube, QtGui.QMouseEvent(kind, point, point, changed, held, QtCore.Qt.NoModifier))

        drag()
        dragged = camera.GetDirectionOfProjection()
        self.assertFalse(np.allclose(dragged, (-1., 0., 0.)))
        self.assertEqual(transition.animation.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(camera.GetFocalPoint(), (2., 3., 4.))
        self.assertAlmostEqual(camera.GetDistance(), 10.)
        self.assertAlmostEqual(camera.GetParallelScale(), 6.)

        transition.orient((0, 1, 0))
        transition.animation.setCurrentTime(70)
        camera.SetParallelScale(7)
        self.assertEqual(transition.animation.state(), QtCore.QAbstractAnimation.Stopped)
        set_front()
        owner.action_manager.sketch_editing = True
        drag()
        cube.roll_buttons[0].click()
        QtTest.QTest.mouseClick(cube, QtCore.Qt.LeftButton, pos=QtCore.QPoint(71, 52))
        cube.home.click()
        self.assertEqual(camera.GetDirectionOfProjection(), (0., 1., 0.))
        self.assertEqual(transition.animation.state(), QtCore.QAbstractAnimation.Stopped)
        owner.action_manager.sketch_editing = False
        cube.home.click()
        self.assertEqual(camera.GetDirectionOfProjection(), (0., 1., 0.))
        transition.animation.setCurrentTime(transition.animation.duration())
        np.testing.assert_allclose(camera.GetDirectionOfProjection(), home_direction)
        viewport.resize(500, 380)
        self.app.processEvents()
        self.assertEqual(cube.geometry().right(), viewport.width() - 13)

    def test_scene_picks_geometry_without_a_selection_mode(self):
        import build123d as cad
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(None)
        manager.update_plotter(plotter)
        manager.display_result(cad.Box(10, 10, 10))
        plotter.enable_parallel_projection()
        plotter.view_vector((0, -1, 0), viewup=(0, 0, 1))
        plotter.show(auto_close=False)

        def move_cursor(point, ctrl=False, double=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            interactor = plotter.iren.interactor
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(int(ctrl))
            interactor.SetRepeatCount(int(double))

        def select(point, ctrl=False, double=False):
            move_cursor(point, ctrl, double)
            manager._on_click()

        select((0, -5, 0))
        self.assertEqual(len(manager.selected_face_ids), 1)
        face_highlight = manager.highlight_actor
        move_cursor((4.9, -5, 0))
        manager._on_hover()
        self.assertEqual(manager.hover_target[0], 'edge')
        self.assertIsNotNone(manager.hover_actor)
        self.assertIs(manager.highlight_actor, face_highlight)
        select((4.9, -5, 0), ctrl=True)
        self.assertEqual(len(manager.selected_edge_indices), 1)
        self.assertEqual(len(manager.selected_face_ids), 1)
        selected_edge = manager.edge_selection_actors[0].GetProperty()
        self.assertEqual(selected_edge.GetColor(), face_highlight.GetProperty().GetColor())
        self.assertFalse(selected_edge.GetLighting())
        self.assertIsNone(manager.hover_actor)
        select((4.9, -5, 0), ctrl=True)
        self.assertFalse(manager.selected_edge_indices)
        select((4.9, -5, 4.9))
        self.assertEqual(set(manager.selected_vertices), {(5., -5., 5.)})
        select((0, -5, 0), double=True)
        self.assertEqual(len(manager.selected_face_ids), 6)
        self.assertFalse(manager.selected_vertices)

        browser = ModelBrowser()
        self.addCleanup(browser.close)
        browser.refresh(manager)
        select((4.9, -5, 4.9))
        select((4.9, -5, 0), ctrl=True)
        browser.groups['Bodies'].child(0).setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(manager.selected_edge_indices)
        self.assertFalse(manager.selected_vertices)
        browser.groups['Bodies'].child(0).setCheckState(0, QtCore.Qt.Checked)

        plane_info = manager.create_offset_plane('XZ', -8)
        plane = plotter.actors[plane_info['name']]
        curve = plotter.add_mesh(pv.Line((1., -8., 2.), (4., -8., 2.)), reset_camera=False)
        point = plotter.add_points(np.array([2., -8., 2.]), point_size=10, reset_camera=False)
        behind_body = plotter.add_points(np.array([0., -3., 0.]), point_size=10, reset_camera=False)
        manager.sketch_spatial_actors.extend((curve, point, behind_body))
        manager.sketch_point_actors.extend((point, behind_body))
        select((0, -8, 0))
        self.assertEqual(set(manager.selected_scene_actors), {plane})
        self.assertFalse(manager.selected_face_ids)
        select((2, -8, 2), ctrl=True)
        self.assertEqual(set(manager.selected_scene_actors), {point, plane})
        move_cursor((3, -8, 2))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('actor', curve))
        self.assertIsNotNone(manager.hover_actor)
        select((3, -8, 2), ctrl=True)
        self.assertEqual(set(manager.selected_scene_actors), {curve, point, plane})
        self.assertTrue(manager.cancel_pending_selection())
        self.assertFalse(manager.selected_scene_actors)
        plane.SetVisibility(False)
        select((0, -5, 0))
        self.assertEqual(len(manager.selected_face_ids), 1)
        self.assertFalse(manager.selected_scene_actors)

    def test_scene_rectangle_selects_contained_or_crossing_geometry(self):
        import build123d as cad
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(700, 500))
        self.addCleanup(plotter.close)
        manager = ActionManager(None)
        manager.update_plotter(plotter)
        boxes = [cad.Pos(x, 0, 0) * cad.Box(4, 4, 4) for x in (-6, 7)]
        manager.display_result(cad.Part(boxes))
        plotter.enable_parallel_projection()
        plotter.view_vector((0, -1, 0), viewup=(0, 0, 1))
        plane_info = manager.create_offset_plane('XZ', -6)
        plane = plotter.actors[plane_info['name']]
        line = plotter.add_mesh(pv.Line((-12., -5., 5.), (12., -5., 5.)), reset_camera=False)
        hidden = plotter.add_points(np.array([0., -5., 3.]), reset_camera=False)
        hidden.SetVisibility(False)
        manager.sketch_spatial_actors.extend((line, hidden))
        profile = plotter.add_mesh(pv.Plane(center=(30, -5, 3), direction=(0, 1, 0), i_size=1, j_size=1),
                                   name='test_profile', reset_camera=False)
        profile.SetPosition(-30, 0, 0)
        manager.profiles = [{'name': 'test_profile'}]
        manager.refresh_camera_clipping()
        plotter.show(auto_close=False)

        def display(point):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()[:2]

        left, right = display((-9, -5, -3)), display((7, -5, 6))
        faces = list(manager.current_part.faces())
        front = [next(i for i, face in enumerate(faces)
                      if face.center().X == x and face.normal_at().Y < -.9) for x in (-6, 7)]
        manager.select_scene_rectangle(left, right, crossing=False)
        self.assertIn(front[0], manager.selected_face_ids)
        self.assertNotIn(front[1], manager.selected_face_ids)
        self.assertEqual(manager.selected_profile_indices, [0])
        self.assertNotIn(line, manager.selected_scene_actors)
        self.assertNotIn(plane, manager.selected_scene_actors)
        self.assertNotIn(hidden, manager.selected_scene_actors)
        self.assertTrue(manager.selected_edge_indices)
        self.assertIn((-8., -2., 2.), manager.selected_vertices)

        manager.select_scene_rectangle(right, left, crossing=True)
        self.assertTrue(set(front) <= manager.selected_face_ids)
        self.assertEqual(set(manager.selected_scene_actors), {line, plane})
        self.assertEqual(manager.selected_profile_indices, [0])
        count = len(manager.selected_face_ids)
        manager.select_scene_rectangle(display((20, -5, 20)), display((21, -5, 21)), crossing=False, extend=True)
        self.assertEqual(len(manager.selected_face_ids), count)

        manager.scene_filters = {'face'}
        with patch.object(manager, '_body_face_geometry', side_effect=AssertionError('unexpected topology traversal')):
            manager.select_scene_rectangle(left, right, crossing=False)
            self.assertIn(front[0], manager.selected_face_ids)
            self.assertNotIn(front[1], manager.selected_face_ids)
            self.assertFalse(manager.selected_edge_indices or manager.selected_vertices)
            manager.scene_filters = {'body'}
            manager.select_scene_rectangle(left, right, crossing=False)
            self.assertEqual(manager.selected_face_ids, manager._solid_face_indices(front[0]))

    def test_rectangle_gesture_defers_click_and_uses_drag_direction(self):
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        viewport.resize(400, 300)
        viewport.ren_win = SimpleNamespace(GetSize=lambda: (800, 600))
        viewport.mousePressEvent = Mock()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  sketch_point_drag_at=Mock(return_value=False), select_scene_rectangle=Mock())
        gesture = SceneSelectionGesture(viewport, manager)
        viewport.show()

        def send(kind, x, y, modifier=QtCore.Qt.NoModifier):
            point = QtCore.QPointF(x, y)
            left = QtCore.Qt.LeftButton
            empty = QtCore.Qt.NoButton
            changed = empty if kind == QtCore.QEvent.MouseMove else left
            held = empty if kind == QtCore.QEvent.MouseButtonRelease else left
            self.app.sendEvent(viewport, QtGui.QMouseEvent(kind, point, point, changed, held, modifier))

        send(QtCore.QEvent.MouseButtonPress, 180, 100)
        viewport.mousePressEvent.assert_not_called()
        send(QtCore.QEvent.MouseMove, 90, 160)
        self.assertFalse(gesture.marquee.isHidden())
        self.assertTrue(gesture.marquee.crossing)
        send(QtCore.QEvent.MouseButtonRelease, 90, 160, QtCore.Qt.ControlModifier)
        self.assertTrue(gesture.marquee.isHidden())
        manager.select_scene_rectangle.assert_called_once_with((360., 399.), (180., 279.), crossing=True, extend=True, toggle=True)
        viewport.mousePressEvent.assert_not_called()

        send(QtCore.QEvent.MouseButtonPress, 90, 100)
        send(QtCore.QEvent.MouseMove, 180, 160)
        self.assertFalse(gesture.marquee.crossing)
        self.assertTrue(gesture.cancel())
        send(QtCore.QEvent.MouseButtonRelease, 180, 160)
        self.assertEqual(manager.select_scene_rectangle.call_count, 1)

        send(QtCore.QEvent.MouseButtonPress, 180, 100)
        send(QtCore.QEvent.MouseButtonRelease, 180, 100)
        viewport.mousePressEvent.assert_called_once()

    def test_closing_home_requests_a_fresh_native_canvas_frame(self):
        from UI.main.document_tabs import StartPanel

        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        plotter = Mock(spec=QtWidgets.QWidget)
        plotter.isVisible.return_value = True
        owner = SimpleNamespace(viewport=viewport, plotter=plotter, command_actions={})
        documents = Mock()
        documents.owner = owner
        panel = StartPanel(owner, documents)
        viewport.show()
        panel.show()
        plotter.update.reset_mock()
        panel.hide()
        plotter.update.assert_called_once_with()

    def test_selected_faces_have_the_same_color_at_an_oblique_angle(self):
        import build123d as cad
        import numpy as np
        import pyvista as pv
        from UI.model.ActionManager import SELECTION_COLOR

        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        manager = ActionManager(None)
        manager.update_plotter(plotter)
        manager.display_result(cad.Box(10, 10, 10))
        plotter.enable_parallel_projection()
        plotter.view_vector((1, -1, 1))
        plotter.show(auto_close=False)
        manager.selected_face_ids = {i for i, face in enumerate(manager.current_part.faces())
                                     if face.normal_at().X > .9 or face.normal_at().Y < -.9}
        manager._highlight_selected_faces()

        image = plotter.screenshot()
        for point in ((5, 0, 0), (0, -5, 0)):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            rgb = image[image.shape[0] - 1 - round(y), round(x), :3]
            np.testing.assert_allclose(rgb, pv.Color(SELECTION_COLOR).int_rgb, atol=2)

    def test_perspective_highlight_has_uniform_face_color(self):
        import build123d as cad
        import numpy as np
        import pyvista as pv
        from UI.model.ActionManager import SELECTION_COLOR

        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(None)
        manager.update_plotter(plotter)
        manager.display_result(cad.Box(1400., 8., 950.))
        plotter.disable_parallel_projection()
        plotter.view_vector((.37, -1., .42), viewup=(0, 0, 1))
        plotter.show(auto_close=False)
        index, = (i for i, face in enumerate(manager.current_part.faces()) if face.normal_at().Y < -.99)
        manager.selected_face_ids = {index}
        manager._highlight_selected_faces()

        image = plotter.screenshot()
        expected = np.asarray(pv.Color(SELECTION_COLOR).int_rgb)
        renderer = plotter.renderer
        for world in ((0, -4, 0), (-550, -4, 350), (550, -4, -350)):
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            x, y = round(x), image.shape[0] - 1 - round(y)
            patch = image[y-4:y+5, x-4:x+5, :3]
            self.assertEqual(patch.shape, (9, 9, 3))
            self.assertLessEqual(np.abs(patch.astype(int) - expected).max(), 2)

    def test_extrude_panel_fits_without_scrollbars(self):
        viewport = QtWidgets.QFrame()
        viewport.resize(900, 700)
        owner = LayoutManager.__new__(LayoutManager)
        owner.render_container = viewport
        owner.show_scene_context_menu = Mock()
        owner.browser_toggle = QtWidgets.QToolButton(viewport)
        owner.view_menu = QtWidgets.QMenu(viewport)
        owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
        with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **_options: QtWidgets.QWidget(parent)):
            LayoutManager.add_3d_viewport(owner)
        plotter = SimpleNamespace(actors={}, remove_actor=Mock(), render=Mock())
        manager = SimpleNamespace(plotter=plotter, current_part=None,
                                  build_extrusion=Mock(side_effect=ValueError('preview unavailable')))
        dialog = ExtrudeDialog(manager, 0)
        viewport.show()
        LayoutManager.show_operation_panel(owner, dialog)
        self.app.processEvents()
        owner.operation_panel.reposition()
        self.app.processEvents()
        self.assertFalse(owner.operation_scroll.horizontalScrollBar().isVisible())
        self.assertFalse(owner.operation_scroll.verticalScrollBar().isVisible())
        self.assertEqual(dialog.distance.buttonSymbols(), QtWidgets.QAbstractSpinBox.NoButtons)
        dialog.reject()
        viewport.close()

    def test_extrude_and_fillet_keep_footer_and_scrollable_fields_beside_viewcube(self):
        from UI.main.extrude_dialog import SolidFeatureDialog
        from UI.main.theme import apply_theme

        for kind in ('Extrude', 'Fillet'):
            with self.subTest(kind=kind):
                window = QtWidgets.QMainWindow()
                self.addCleanup(window.close)
                render = QtWidgets.QFrame(window)
                window.setCentralWidget(render)
                owner = LayoutManager.__new__(LayoutManager)
                owner.render_container = render
                owner.show_scene_context_menu = Mock()
                owner.browser_toggle = QtWidgets.QToolButton(render)
                owner.view_menu = QtWidgets.QMenu(render)
                owner.command_actions = {key: owner.view_menu.addAction(key) for key in ('fit', 'projection')}
                with patch('UI.main.content.QtInteractor', side_effect=lambda parent, **kwargs: QtWidgets.QWidget(parent)):
                    LayoutManager.add_3d_viewport(owner)
                theme_before = self.app.palette()
                self.addCleanup(self.app.setPalette, theme_before)
                apply_theme(window, dark=kind == 'Fillet')
                font = window.font()
                font.setPixelSize(15)
                window.setFont(font)
                window.resize(760, 230)
                window.show()
                self.app.processEvents()

                manager = ActionManager(Mock(actors={}))
                if kind == 'Extrude':
                    dialog = ExtrudeDialog(manager, None)
                    dialog.direction.setCurrentIndex(dialog.direction.findData('two'))
                else:
                    with patch('UI.main.extrude_dialog.create_operation_handles', return_value=None):
                        dialog = SolidFeatureDialog(manager, 'fillet_selected', edge_indices=[])
                    dialog.radius_type.setCurrentIndex(1)
                owner.operation_panel.navigation_size = lambda: (150, 150)
                owner.show_operation_panel(dialog)
                owner.operation_panel.host_buttons(dialog)
                panel = owner.operation_panel
                for _ in range(4):
                    self.app.processEvents()
                cube = QtCore.QRect(owner.viewport.width() - 150, 0, 150, 150)
                self.assertLess(panel.geometry().right(), cube.left(), panel.geometry())
                self.assertTrue(owner.viewport.rect().contains(panel.geometry()), panel.geometry())
                scroll = owner.operation_scroll.verticalScrollBar()
                self.assertGreater(scroll.maximum(), 0)
                self.assertGreater(owner.operation_scroll.viewport().height(), 55)

                footer = panel.footer
                for button in dialog.buttons.buttons():
                    local = QtCore.QRect(button.mapTo(panel, QtCore.QPoint()), button.size())
                    self.assertTrue(panel.rect().contains(local), (button.text(), local))
                footer_position = footer.pos()
                scroll.setValue(scroll.maximum())
                self.assertEqual(footer.pos(), footer_position)
                self.assertIs(dialog.buttons.parentWidget(), footer)
                owner.operation_title.click()
                self.app.processEvents()
                self.assertTrue(owner.operation_scroll.isHidden())
                self.assertTrue(footer.isVisible())
                self.assertLess(panel.height(), 90)
                owner.operation_title.click()
                window.resize(860, 850)
                for _ in range(4):
                    self.app.processEvents()
                self.assertEqual(panel.geometry().right(), owner.viewport.width() - 13)
                self.assertEqual(scroll.maximum(), 0)
                dismissed = Mock()
                dialog.rejected.connect(dismissed)
                QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)
                dismissed.assert_called_once_with()
                panel.return_buttons(dialog)

    def test_viewport_mouse_pan_orbit_and_cursor_zoom(self):
        import numpy as np
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True, window_size=(600, 420))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Cube(), name='main_part')
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        viewport.resize(600, 420)
        viewport.camera, viewport.renderer = plotter.camera, plotter.renderer
        viewport.ren_win, viewport.actors, viewport.render = plotter.ren_win, plotter.actors, plotter.render
        manager = SimpleNamespace(sketch_editing=False, update_grid_lod=Mock())
        navigation = MouseNavigation(viewport, manager)
        camera = plotter.camera
        renderer = plotter.renderer
        camera.SetPosition(0, 0, 8)
        camera.SetFocalPoint(0, 0, 0)
        camera.SetViewUp(0, 1, 0)
        camera.ParallelProjectionOn()

        def drag(button, modifier=QtCore.Qt.NoModifier):
            start, end = QtCore.QPointF(240, 180), QtCore.QPointF(295, 155)
            for kind, point, changed, held in (
                    (QtCore.QEvent.MouseButtonPress, start, button, button),
                    (QtCore.QEvent.MouseMove, end, QtCore.Qt.NoButton, button),
                    (QtCore.QEvent.MouseButtonRelease, end, button, QtCore.Qt.NoButton)):
                event = QtGui.QMouseEvent(kind, point, point, changed, held, modifier)
                self.app.sendEvent(viewport, event)

        def display(world):
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            return np.asarray(renderer.GetDisplayPoint()[:2])

        def wheel(pixel):
            point = QtCore.QPointF(pixel[0], viewport.height() - 1 - pixel[1])
            event = QtGui.QWheelEvent(point, point, QtCore.QPoint(), QtCore.QPoint(0, 120), QtCore.Qt.NoButton,
                                      QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
            self.app.sendEvent(viewport, event)

        old = display((0, 0, 0))
        drag(QtCore.Qt.MiddleButton)
        np.testing.assert_allclose(display((0, 0, 0)) - old, (55, 25), atol=1e-7)
        direction = camera.GetDirectionOfProjection()
        drag(QtCore.Qt.MiddleButton, QtCore.Qt.ShiftModifier)
        self.assertFalse(np.allclose(camera.GetDirectionOfProjection(), direction))
        self.assertIsNone(navigation.previous)

        camera.ParallelProjectionOff()
        camera.SetFocalPoint(0, 0, 0)
        camera.SetPosition(0, 0, 8)
        camera.SetViewUp(0, 1, 0)
        surface_point = (.25, .2, .5)
        anchor = display(surface_point)
        distance = camera.GetDistance()
        wheel(anchor)
        np.testing.assert_allclose(display(surface_point), anchor, atol=1e-7)
        self.assertLess(camera.GetDistance(), distance)

        manager.sketch_editing = True
        normal = np.array([1., 2., 3.]) / np.sqrt(14)
        focus = np.array([2., 3., 4.])
        camera.SetFocalPoint(*focus)
        camera.SetPosition(*(focus + 8 * normal))
        camera.SetViewUp(0, 0, 1)
        camera.OrthogonalizeViewUp()
        camera.ParallelProjectionOn()
        old_up = camera.GetViewUp()
        manager.active_center = focus.copy()
        manager.active_normal = normal.copy()
        drag(QtCore.Qt.MiddleButton, QtCore.Qt.ShiftModifier)
        self.assertFalse(np.allclose(camera.GetFocalPoint(), focus))
        orbit_direction, orbit_up = camera.GetDirectionOfProjection(), camera.GetViewUp()
        self.assertFalse(np.allclose(orbit_direction, -normal))
        self.assertFalse(np.allclose(orbit_up, old_up))
        sketch_point = focus + .75 * np.cross(normal, old_up)
        anchor = display(sketch_point)
        scale = camera.GetParallelScale()
        wheel(anchor)
        np.testing.assert_allclose(display(sketch_point), anchor, atol=1e-7)
        np.testing.assert_allclose(camera.GetDirectionOfProjection(), orbit_direction, atol=1e-7)
        np.testing.assert_allclose(camera.GetViewUp(), orbit_up, atol=1e-7)
        np.testing.assert_array_equal(manager.active_center, focus)
        np.testing.assert_array_equal(manager.active_normal, normal)
        self.assertTrue(camera.GetParallelProjection())
        self.assertLess(camera.GetParallelScale(), scale)
        self.assertEqual(manager.update_grid_lod.call_count, 2)

    def test_extrude_panel_passes_multiple_profiles_and_scene_target_to_preview(self):
        plotter = SimpleNamespace(actors={}, remove_actor=Mock(), render=Mock())
        target = {'kind': 'face', 'index': 2}
        manager = SimpleNamespace(
            plotter=plotter, current_part=None, build_extrusion=Mock(side_effect=ValueError('test preview')),
            _select_profile=Mock(return_value=True), extrusion_profile_indices=Mock(return_value=(0, 1)),
            pick_extrusion_target=Mock(return_value=(target, 2)),
        )
        dialog = ExtrudeDialog(manager, 0)
        dialog.scene_click()
        dialog.extent.setCurrentIndex(dialog.extent.findData('to_object'))
        dialog.pick_target.click()
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.scene_click()
        dialog.reverse.setChecked(True)
        dialog.flush_preview()
        manager._select_profile.assert_called_once_with(toggle=True, occlude_with_solid=True)
        manager.pick_extrusion_target.assert_called_once_with('face')
        manager.build_extrusion.assert_called_with((0, 1), 0, 'new_body', 0, 0, False, None, 'to_object', target, True)
        self.assertEqual(dialog.profile_count.text(), '2 selected')
        dialog.reject()

    def test_revolve_panel_passes_scene_axis_to_preview(self):
        plotter = SimpleNamespace(actors={}, remove_actor=Mock(), render=Mock())
        selection = {'kind': 'edge', 'index': 5}
        manager = SimpleNamespace(
            plotter=plotter, build_revolution=Mock(side_effect=ValueError('test preview')),
            pick_revolution_axis=Mock(return_value=(selection, 'Edge 6')),
        )
        dialog = RevolveDialog(manager, 0)
        dialog.axis.setCurrentIndex(dialog.axis.findData('model_geometry'))
        dialog.pick_axis.click()
        dialog.scene_click()
        dialog.flush_preview()
        manager.pick_revolution_axis.assert_called_once_with(0, False)
        manager.build_revolution.assert_called_with(0, selection, 360, 'new_body')
        self.assertIn('Edge 6', dialog.pick_axis.text())
        dialog.reject()

    def solid_ribbon_owner(self, graph):
        import pyvista as pv

        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        panel = self.panel_owner()
        owner.__dict__.update(vars(panel))
        del owner.show_operation_panel
        self.addCleanup(panel.operation_panel.close)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.file_menu = QtWidgets.QMenu(owner.window)
        owner.global_actions = []
        owner.shortcuts = []
        owner.command_actions = {}
        owner.tool_tabs_widgets = {}
        owner.action_manager = ActionManager(plotter)
        owner.action_manager.install_parametric_graph(graph)
        ribbon = owner.create_solid_tab()
        self.addCleanup(ribbon.close)
        return owner

    def test_navigation_cube_moves_during_open_extrude_without_unlocking_model(self):
        import numpy as np
        from UI.main.view_controls import ViewControls, cube_navigation_allowed
        from UI.model.feature_graph import Feature, FeatureGraph

        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 3]})
        owner = self.solid_ribbon_owner(FeatureGraph([base]))
        viewport = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(viewport)
        owner.window.resize(900, 600)
        owner.window.show()
        manager = owner.action_manager
        plotter = manager.plotter
        plotter.view_isometric()
        owner.camera_transition = CameraTransition(viewport, plotter, manager)
        owner.camera_transition.animations_enabled = False
        cube = owner.navigation_cube = NavigationCube(viewport, plotter.camera,
                                                       lambda: owner.run_cube_navigation('home'))
        owner.bind_cube_navigation()
        cube.show()
        self.app.processEvents()
        before = owner.camera_transition.snapshot()
        graph_before = manager.parametric_graph.to_data()
        solid = manager.current_part
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertIsInstance(dialog, ExtrudeDialog)
        self.assertTrue(manager.interaction_locked)
        self.assertFalse(owner.tool_tabs.isEnabled())
        self.assertIsNotNone(manager.operation_scene_click)
        self.assertTrue(cube.rotatable)
        self.assertFalse(ViewControls._camera_commands_allowed(SimpleNamespace(owner=owner)))
        distance = dialog.distance.value()

        start = QtCore.QPointF(cube.canvas.center())
        end = start + QtCore.QPointF(26., -13.)
        self.assertIsNotNone(cube._target_at(start)[0])
        for kind, at, button, held in (
            (QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton),
            (QtCore.QEvent.MouseMove, end, QtCore.Qt.NoButton, QtCore.Qt.LeftButton),
            (QtCore.QEvent.MouseButtonRelease, end, QtCore.Qt.LeftButton, QtCore.Qt.NoButton),
        ):
            self.app.sendEvent(cube, QtGui.QMouseEvent(kind, at, at, button, held, QtCore.Qt.NoModifier))
        after = owner.camera_transition.snapshot()
        self.assertFalse(np.allclose(before['position'], after['position']))
        np.testing.assert_allclose(before['focal'], after['focal'])
        self.assertTrue(manager.interaction_locked)
        self.assertEqual(dialog.distance.value(), distance)
        self.assertIs(owner.active_operation_dialog, dialog)
        self.assertEqual(manager.parametric_graph.to_data(), graph_before)
        self.assertIs(manager.current_part, solid)
        self.assertFalse(manager.graph_undo or manager.graph_redo)

        owner.operation_title.setChecked(False)
        owner.sync_cube_navigation()
        self.assertTrue(cube.rotatable)
        manager.sketch_editing = True
        owner.sync_cube_navigation()
        self.assertFalse(cube.rotatable)
        self.assertFalse(owner.run_cube_navigation('orient', (0., 0., 1.)))
        self.assertFalse(cube_navigation_allowed(owner))
        manager.sketch_editing = False
        owner.operation_title.setChecked(True)
        owner.sync_cube_navigation()
        cube.home.click()
        self.assertIs(owner.active_operation_dialog, dialog)
        self.assertTrue(manager.interaction_locked)
        dialog.reject()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(owner.tool_tabs.isEnabled())

        manager.interaction_locked = True
        owner.sync_cube_navigation()
        self.assertFalse(cube.rotatable)
        manager.interaction_locked = False
        owner.timeline_preview = object()
        owner.sync_cube_navigation()
        self.assertFalse(cube.rotatable)
        owner.timeline_preview = None
        owner.sync_cube_navigation()
        self.assertTrue(cube.rotatable)
        control = QtWidgets.QDialog(owner.window)
        control.setWindowModality(QtCore.Qt.ApplicationModal)
        control.show()
        try:
            self.app.processEvents()
            self.assertIs(self.app.activeModalWidget(), control)
            self.assertFalse(owner.run_cube_navigation('orient', (0., 0., 1.)))
        finally:
            control.reject()

    def test_navigation_cube_permission_in_a_nested_embedded_prompt(self):
        from UI.main.view_controls import cube_navigation_allowed

        from UI.model.feature_graph import FeatureGraph

        owner = self.solid_ribbon_owner(FeatureGraph())
        owner.action_manager.interaction_locked = True
        owner.panel_inputs = inputs = PanelInputs(owner)
        outcomes = []

        def inspect():
            dialog = inputs.active_dialog
            outcomes.append((cube_navigation_allowed(owner), owner.action_manager.interaction_locked,
                             dialog.parentWidget() is owner.operation_content, dialog.isWindow()))
            dialog.reject()

        QtCore.QTimer.singleShot(0, inspect)
        inputs.getText(owner.window, 'Parameters', 'Name')
        self.assertEqual(outcomes, [(True, True, True, False)])
        self.assertFalse(cube_navigation_allowed(owner))

    def test_extrude_picks_nearer_planar_face_even_with_visible_sketch_profiles(self):
        from UI.model.feature_graph import Feature, FeatureGraph

        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 3]})
        plane = Feature.create('Under the stock', 'datum_plane', {'origin': [0., 0., -9.]})
        back = Feature.create('Behind', 'planar_sketch', {'entities': [{'type': 'circle', 'center': [0., 0.], 'radius': 1.5}]}, plane.id)
        plane2 = Feature.create('Outside', 'datum_plane', {'origin': [12., 0., 0.]})
        side = Feature.create('Outside sketch', 'planar_sketch', {'entities': [{'type': 'circle', 'center': [0., 0.], 'radius': 1.5}]}, plane2.id)
        owner = self.solid_ribbon_owner(FeatureGraph([base, plane, back, plane2, side]))
        manager = owner.action_manager
        plotter = manager.plotter
        manager.show_parametric_profiles(back.id, append=True)
        manager.show_parametric_profiles(side.id, append=True)
        original = [record['name'] for record in manager.profiles]
        original_volume = manager.current_part.volume
        camera = plotter.camera
        camera.SetFocalPoint(3., 0., 0.)
        camera.SetPosition(3., 0., 35.)
        camera.SetViewUp(0., 1., 0.)
        camera.ParallelProjectionOn()
        camera.SetParallelScale(13.)
        plotter.render()
        top = max(manager.current_part.faces(), key=lambda face: face.normal_at().Z)
        point = tuple(top.center())
        plotter.renderer.SetWorldPoint(*point, 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))

        def picked_face():
            owner.command_actions['extrude'].trigger()
            dialog = owner.active_operation_dialog
            self.assertFalse(dialog.indices)
            manager._on_click()
            self.assertTrue(dialog._face_profile_mode(), dialog.message.text())
            self.assertEqual(len(dialog.indices), 1)
            self.assertAlmostEqual(manager.profiles[dialog.index]['face'].center().Z, top.center().Z)
            self.assertEqual([row['name'] for row in manager.profiles if not row.get('temporary')], original)
            dialog.operation.setCurrentIndex(dialog.operation.findData('join'))
            dialog.distance.setValue(2.)
            dialog.flush_preview()
            self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.volume, original_volume + 2. * top.area)
            return dialog

        first = picked_face()
        first.reject()
        self.assertEqual([record['name'] for record in manager.profiles], original)
        self.assertTrue(all(plotter.actors[name].GetVisibility() for name in original))
        self.assertFalse(manager.extrusion_profile_indices())
        dialog = picked_face()
        dialog.accept()
        self.assertAlmostEqual(manager.current_part.volume, original_volume + 2. * top.area)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'extrude')

    def test_extrude_demo_front_frame_preview_with_other_profiles_loaded(self):
        from UI.model.snapshot import load_snapshot

        project = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        before = project.read_bytes()
        graph = load_snapshot(project, include_feature_graph=True)[-1]
        owner = self.solid_ribbon_owner(graph)
        manager = owner.action_manager
        plotter = manager.plotter
        sketches = [step for step in graph.features if step.kind == 'planar_sketch']
        for sketch in sketches[:2]:
            manager.show_parametric_profiles(sketch.id, append=True)
        self.assertGreaterEqual(len(manager.profiles), 2)
        camera = plotter.camera
        camera.SetFocalPoint(0., 0., 5.)
        camera.SetPosition(0., 0., 160.)
        camera.SetViewUp(0., 1., 0.)
        camera.ParallelProjectionOn()
        camera.SetParallelScale(52.)
        plotter.render()
        frame = manager.current_part.solids()[1]
        top = max((face for face in frame.faces() if face.is_planar), key=lambda face: face.center().Z)
        plotter.renderer.SetWorldPoint(33., 0., top.center().Z, 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))

        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertFalse(dialog.indices)
        manager._on_click()
        self.assertTrue(dialog._face_profile_mode(), dialog.message.text())
        face = manager.profiles[dialog.index]['face']
        self.assertTrue(face.is_same(top))
        dialog.distance.setValue(1.)
        dialog.operation.setCurrentIndex(dialog.operation.findData('join'))
        dialog.flush_preview()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertGreater(dialog.result_shape.volume, manager.current_part.volume)
        dialog.reject()
        self.assertEqual(project.read_bytes(), before)
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_extrude_preselects_explicit_planar_face_with_unrelated_sketch_cached(self):
        from UI.model.feature_graph import Feature, FeatureGraph

        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 3]})
        plane = Feature.create('Remote plane', 'datum_plane', {'origin': [25., 0., 0.]})
        sketch = Feature.create('Remote sketch', 'planar_sketch', {'entities': [{'type': 'circle', 'center': [0., 0.], 'radius': 1.}]}, plane.id)
        owner = self.solid_ribbon_owner(FeatureGraph([base, plane, sketch]))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        index = max(range(len(manager.current_part.faces())),
                    key=lambda i: manager.current_part.faces()[i].normal_at().Z)
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertTrue(dialog._face_profile_mode(), dialog.message.text())
        self.assertEqual(manager.profiles[dialog.index]['face_index'], index)
        dialog.reject()
        self.assertEqual([profile.get('sketch_id') for profile in manager.profiles], [sketch.id])

    def test_extrude_ribbon_preselects_profiles_and_target_face_and_rebuilds(self):
        import math
        from UI.model.feature_graph import Feature, FeatureGraph

        target = Feature.create('Target', 'primitive', {
            'type': 'box', 'dimensions': [10, 8, 2], 'position': [0, 0, 'height'],
        })
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profiles', 'planar_sketch', {
            'points': {'left': [-2, 0], 'right': [2, 0]},
            'entities': [
                {'type': 'circle', 'center': 'left', 'radius': 'radius'},
                {'type': 'circle', 'center': 'right', 'radius': 1},
            ],
        }, plane.id)
        other_plane = Feature.create('XZ', 'datum_plane', {'normal': [0, 1, 0], 'x_dir': [1, 0, 0]})
        other_sketch = Feature.create('Other sketch', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, other_plane.id)
        owner = self.solid_ribbon_owner(FeatureGraph([target, plane, sketch, other_plane, other_sketch],
                                                   {'height': 6, 'radius': 1}))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        manager.show_parametric_profiles(other_sketch.id, append=True)
        for profile in manager.profiles[:2]:
            manager._select_profile(toggle=True, picked_actor=manager.plotter.actors[profile['name']])
        face_index = min(enumerate(manager.current_part.faces()), key=lambda pair: pair[1].center().Z)[0]
        manager.selected_face_ids.add(face_index)
        manager._highlight_selected_faces(face_index)

        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.indices, (0, 1))
        self.assertEqual(dialog.extent.currentData(), 'to_object')
        self.assertFalse(dialog.picking_geometry)
        self.assertIn(f'Face {face_index + 1}', dialog.pick_target.text())
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 160 + 10 * math.pi)
        dialog.accept()
        graph = FeatureGraph.from_data(manager.parametric_graph.to_data())
        feature = graph.features[-1]
        self.assertEqual(feature.kind, 'extrude')
        self.assertEqual(feature.parameters['target']['reference']['feature_id'], target.id)
        graph.set_parameters({'height': 8, 'radius': 1.5})
        self.assertAlmostEqual(graph.results[feature.id].volume, 160 + 7 * 3.25 * math.pi)

    def test_extrude_auto_selects_only_one_visible_profile_and_cancel_clears_it(self):
        import math
        from UI.model.feature_graph import Feature, FeatureGraph

        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profiles', 'planar_sketch', {
            'points': {'left': [-5, 0], 'right': [5, 0]},
            'entities': [{'type': 'circle', 'center': 'left', 'radius': 1},
                         {'type': 'circle', 'center': 'right', 'radius': 2}],
        }, plane.id)
        owner = self.solid_ribbon_owner(FeatureGraph([plane, sketch]))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        profiles = manager.profiles
        small = min(range(len(profiles)), key=lambda i: profiles[i]['face'].area)
        large = 1 - small
        small_actor = manager.plotter.actors[profiles[small]['name']]
        large_actor = manager.plotter.actors[profiles[large]['name']]

        owner.command_actions['extrude'].trigger()
        self.assertEqual(owner.active_operation_dialog.indices, ())
        owner.active_operation_dialog.reject()

        manager.object_visibility.set(small_actor, 'sketch', False)
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.indices, (large,))
        self.assertEqual(manager.selected_profile_indices, [large])
        self.assertEqual(dialog.distance.value(), 0.)
        self.assertIsNone(dialog.result_shape)
        dialog.distance.setValue(10.)
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.result_shape.volume, 40 * math.pi)
        self.assertFalse(small_actor.GetVisibility())
        dialog.reject()
        self.assertEqual(manager.extrusion_profile_indices(), ())
        self.assertFalse(small_actor.GetVisibility())

        # Manually selecting a profile takes precedence and is not reset
        # as if it were the automatic selection.
        manager.object_visibility.set(small_actor, 'sketch', True)
        manager._select_profile(picked_actor=small_actor)
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.indices, (small,))
        dialog.reject()
        self.assertEqual(manager.extrusion_profile_indices(), (small,))

        manager.selected_profile_indices.clear()
        manager._refresh_profile_selection()
        manager.object_visibility.set_hidden({'sketch'})
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.indices, ())
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.reject()

        manager.object_visibility.set_hidden(set())
        small_actor.PickableOff()
        self.assertTrue(large_actor.GetVisibility())
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.indices, (large,))
        dialog.distance.setValue(10.)
        dialog.accept()
        graph = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertEqual(graph.features[-1].kind, 'extrude')
        self.assertAlmostEqual(graph.results[graph.features[-1].id].volume, 40 * math.pi)

    def test_extrude_two_object_offsets_are_independent_and_survive_timeline_edit(self):
        import math
        from UI.main.profile_operation_history import ProfileOperationHistory
        from UI.model.feature_graph import Feature, FeatureGraph

        base = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profile', 'planar_sketch', {
            'points': {'center': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'center', 'radius': 2}],
        }, base.id)
        front = Feature.create('Above', 'datum_plane', {'origin': [0, 0, 'height']})
        back = Feature.create('Below', 'datum_plane', {'origin': [0, 0, -6]})
        owner = self.solid_ribbon_owner(FeatureGraph([base, sketch, front, back], {'height': 9, 'gap': 2}))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        owner.command_actions['extrude'].trigger()
        dialog = owner.active_operation_dialog

        def choose(combo, value):
            index = combo.findData(value)
            self.assertGreaterEqual(index, 0)
            combo.setCurrentIndex(index)

        choose(dialog.direction, 'two')
        choose(dialog.extent, 'to_object')
        choose(dialog.target, 'plane')
        choose(dialog.target_plane, {'kind': 'plane', 'feature_id': front.id})
        choose(dialog.second_extent, 'to_object')
        choose(dialog.second_target, 'plane')
        choose(dialog.second_plane, {'kind': 'plane', 'feature_id': back.id})
        dialog.target_offset.load_parameter('gap', manager.parametric_graph.values_for())
        dialog.second_target_offset.setValue(-1.5)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.target_offset))
        self.assertTrue(dialog.form.isRowVisible(dialog.second_target_offset))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        bounds = dialog.result_shape.bounding_box()
        self.assertAlmostEqual(bounds.min.Z, -4.5)
        self.assertAlmostEqual(bounds.max.Z, 11)
        self.assertAlmostEqual(dialog.result_shape.volume, 62 * math.pi)

        dialog.accept()
        rebuilt = FeatureGraph.from_data(manager.parametric_graph.to_data())
        feature = rebuilt.features[-1]
        self.assertEqual(feature.parameters['target_offset'], 'gap')
        self.assertEqual(feature.parameters['second_target_offset'], -1.5)
        rebuilt.set_parameters({'height': 10, 'gap': 3})
        self.assertAlmostEqual(rebuilt.results[feature.id].bounding_box().max.Z, 13)
        self.assertAlmostEqual(rebuilt.results[feature.id].bounding_box().min.Z, -4.5)

        history = ProfileOperationHistory(manager, manager.parametric_graph.features[-1])
        edit = history.dialog(owner.window)
        self.addCleanup(edit.close)
        self.assertEqual(edit.target_offset.stored_expression(), 'gap')
        self.assertAlmostEqual(edit.second_target_offset.value(), -1.5)
        edit.second_target_offset.setValue(2.)
        edit.flush_preview()
        edited = history.rebuild_with(edit)
        self.assertAlmostEqual(edited.results[feature.id].bounding_box().min.Z, -8.)
        self.assertAlmostEqual(edited.results[feature.id].bounding_box().max.Z, 11.)
        edit.reject()

    def test_extrude_accepts_text_and_the_panel_surrounding_it(self):
        from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_index

        font = 'Arial' if sys.platform == 'win32' else 'DejaVu Sans'
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Inscription', 'planar_sketch', {
            'points': {'text': [0, 0], 'a': [-20, -8], 'b': [20, -8], 'c': [20, 8], 'd': [-20, 8]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']},
                         {'type': 'text', 'center': 'text', 'text': 'B8B', 'size': 10, 'font': font}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        profile = graph.results[sketch.id]
        surrounds_text = max(range(len(profile.profiles)), key=lambda index: profile.profiles[index].area)
        lettering = sorted((i for i, face in enumerate(profile.profiles) if len(face.inner_wires()) == 2),
                           key=lambda index: profile.profiles[index].center().X)
        self.assertEqual(len(lettering), 3)
        self.assertEqual(len({profile.profile_keys[i] for i in lettering}), 3)
        self.assertGreaterEqual(len(profile.profiles[surrounds_text].inner_wires()), 3)
        for indices in ([surrounds_text], [lettering[0], lettering[-1]]):
            with self.subTest(indices=indices):
                owner = self.solid_ribbon_owner(FeatureGraph.from_data(graph.to_data()))
                manager = owner.action_manager
                manager.show_parametric_profiles(sketch.id)
                for index in indices:
                    actor = manager.plotter.actors[manager.profiles[index]['name']]
                    manager._select_profile(toggle=True, picked_actor=actor)
                owner.command_actions['extrude'].trigger()
                dialog = owner.active_operation_dialog
                dialog.distance.setValue(2.)
                dialog.flush_preview()
                self.assertEqual(list(dialog.indices), indices)
                self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
                expected = 2 * sum(profile.profiles[i].area for i in indices)
                self.assertAlmostEqual(dialog.result_shape.volume, expected, places=5)
                with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                    dialog.accept()
                    warning.assert_not_called()
                reopened = FeatureGraph.from_data(manager.parametric_graph.to_data())
                feature = reopened.features[-1]
                self.assertEqual(feature.kind, 'extrude')
                self.assertAlmostEqual(reopened.results[feature.id].volume, expected, places=5)
                reference = feature.parameters.get('profiles', [feature.parameters])
                rebuilt_sketch = reopened.results[sketch.id]
                self.assertEqual([sketch_profile_index(rebuilt_sketch, ref) for ref in reference], indices)

    def test_text_on_path_profile_tracks_placement_but_never_switches_after_replacement(self):
        from copy import deepcopy
        from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, sketch_profile_index

        font = 'Arial' if sys.platform == 'win32' else 'DejaVu Sans'
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Text on path', 'planar_sketch', {
            'points': {'text': [0, 0], 'a': [0, 0], 'b': [90, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True},
                         {'type': 'text', 'center': 'text', 'text': 'B8B', 'size': 7, 'font': font,
                          'curve': 0, 'path_position': .2}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        profile = graph.results[sketch.id]
        candidates = [i for i, face in enumerate(profile.profiles) if len(face.inner_wires()) == 2]
        self.assertEqual(len(candidates), 3)
        index = max(candidates, key=lambda i: profile.profiles[i].center().X)
        reference = ActionManager.profile_selection_parameters(profile, index)
        feature = Feature.create('Letter extrusion', 'extrude', {'distance': 3., **reference}, sketch.id)
        graph = FeatureGraph([plane, sketch, feature])
        position = deepcopy(sketch.parameters)
        position['entities'][1]['path_position'] = .55
        graph.edit(sketch.id, parameters=position)
        changed = graph.results[sketch.id]
        after = changed.profiles[sketch_profile_index(changed, reference)]
        self.assertGreater(after.center().X, profile.profiles[index].center().X + 10.)
        self.assertAlmostEqual(graph.results[feature.id].volume, profile.profiles[index].area * 3, places=5)
        replaced = deepcopy(position)
        replaced['entities'][1]['text'] = 'B8BD'
        with self.assertRaisesRegex(RebuildError, 'missing or ambiguous'):
            graph.edit(sketch.id, parameters=replaced)
        self.assertAlmostEqual(graph.results[feature.id].volume, profile.profiles[index].area * 3, places=5)

    def test_revolve_ribbon_preselects_external_sketch_axis_and_rebuilds(self):
        import math
        from UI.model.feature_graph import Feature, FeatureGraph

        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profile', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [3, 0], 'radius': 'radius'}],
        }, plane.id)
        axis_plane = Feature.create('Axis plane', 'datum_plane', {'origin': ['axis_x', 0, 0]})
        axis_sketch = Feature.create('Axis sketch', 'planar_sketch', {
            'points': {'a': [0, -5], 'b': [0, 5]},
            'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True}],
        }, axis_plane.id)
        owner = self.solid_ribbon_owner(FeatureGraph([plane, sketch, axis_plane, axis_sketch],
                                                   {'axis_x': 0, 'radius': 1}))
        manager = owner.action_manager
        manager.show_parametric_profiles(sketch.id)
        manager.show_parametric_profiles(axis_sketch.id, append=True)
        manager._select_profile(picked_actor=manager.plotter.actors[manager.profiles[0]['name']])
        axis_actor = next(actor for actor, (source, _) in manager.sketch_curve_sources.items()
                          if source == axis_sketch.id)
        manager._toggle_scene_actor(axis_actor)

        owner.command_actions['revolve'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.axis.currentData(), 'sketch_line')
        self.assertFalse(dialog.picking_geometry)
        self.assertEqual(dialog.current_axis()['feature_id'], axis_sketch.id)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 6 * math.pi ** 2)
        dialog.accept()
        graph = FeatureGraph.from_data(manager.parametric_graph.to_data())
        feature = graph.features[-1]
        self.assertEqual(feature.kind, 'revolve')
        graph.set_parameters({'axis_x': 1, 'radius': .5})
        self.assertAlmostEqual(graph.results[feature.id].volume, math.pi ** 2)
        graph.edit(axis_sketch.id, suppressed=True)
        self.assertIn(feature.id, graph.blocked)
        graph.edit(axis_sketch.id, suppressed=False)
        self.assertAlmostEqual(graph.results[feature.id].volume, math.pi ** 2)

    def test_preview_coalesces_updates_and_accept_flushes_latest(self):
        dialog = ExtrudeDialog.__new__(ExtrudeDialog)
        QtWidgets.QDialog.__init__(dialog)
        dialog.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        dialog.result_shape = object()
        dialog.update_preview = Mock(side_effect=lambda: setattr(dialog, 'result_shape', 'latest'))
        dialog.request_preview()
        dialog.request_preview()
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.update_preview.assert_not_called()
        dialog.accept()
        dialog.update_preview.assert_called_once()
        self.assertEqual(dialog.result_shape, 'latest')
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)

    def test_accept_applies_uncommitted_numeric_expression(self):
        dialog = ExtrudeDialog.__new__(ExtrudeDialog)
        QtWidgets.QDialog.__init__(dialog)
        dialog.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        field = ExtrudeDialog.number(1., -100., 100.)
        field.setParent(dialog)
        dialog.result_shape = object()
        field.valueChanged.connect(dialog.request_preview)
        dialog.update_preview = Mock(side_effect=lambda: setattr(dialog, 'result_shape', field.value()))
        field.lineEdit().setText('10 / 2')
        dialog.accept()
        self.assertEqual(dialog.result_shape, 5.)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)

    def test_clipping_changes_do_not_trigger_arrow_rebuild(self):
        camera = vtk.vtkCamera()
        handle = SimpleNamespace(plotter=SimpleNamespace(camera=camera,
            ren_win=SimpleNamespace(GetSize=lambda: (800, 600))), sync=Mock())
        observe_arrow_camera(handle)
        camera.SetClippingRange(.01, 500.)
        self.assertFalse(handle._camera_timer.isActive())
        camera.SetPosition(4, 3, 2)
        self.assertTrue(handle._camera_timer.isActive())
        handle._camera_timer.stop()
        camera.RemoveObserver(handle._camera_observer)

    def test_drag_updates_are_coalesced_and_can_be_cancelled(self):
        handle = SimpleNamespace(dialog=SimpleNamespace(request_preview=Mock()), sync=Mock())
        schedule_handle_sync(handle)
        schedule_handle_sync(handle)
        self.assertTrue(handle._drag_sync_timer.isActive())
        handle.sync.assert_not_called()
        stop_handle_sync(handle)
        self.assertFalse(handle._drag_sync_timer.isActive())

    def test_drag_end_flushes_pending_preview_without_duplicate_sync(self):
        handle = SimpleNamespace(dialog=SimpleNamespace(flush_preview=Mock(return_value=True)), sync=Mock())
        finish_handle_drag(handle)
        handle.dialog.flush_preview.assert_called_once()
        handle.sync.assert_not_called()
        handle.dialog.flush_preview.return_value = False
        finish_handle_drag(handle)
        handle.sync.assert_called_once()


if __name__ == '__main__':
    unittest.main()
