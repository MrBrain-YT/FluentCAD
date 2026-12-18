"""Edit an earlier operation from preview without truncating later features."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import pyvista as pv
from PySide6 import QtCore, QtWidgets
from UI.main.content import LayoutManager
from UI.main.feature_editor import FeatureEditor
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class TimelineRollbackEditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        viewport = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(viewport)
        owner.main_layout = QtWidgets.QVBoxLayout(viewport)
        owner.timeline_preview = None
        owner.tool_tabs = QtWidgets.QTabWidget(viewport)
        owner.model_commands = QtWidgets.QWidget(viewport)
        owner.model_browser = ModelBrowser(viewport)
        owner.shortcuts = []
        owner.escape_shortcut = None
        owner.operation_panel = QtWidgets.QWidget(viewport)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.show_operation_panel = QtWidgets.QVBoxLayout(owner.operation_content).addWidget
        manager = owner.action_manager = ActionManager(plotter)
        base = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        datum = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 1]})
        final = Feature.create('Scale', 'scale', {'factor': 2}, base.id)
        graph = FeatureGraph([base, datum, final])
        manager.install_parametric_graph(graph)
        owner.add_timeline()
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        return owner, base, final

    def test_double_click_then_cancel_returns_to_previous_marker(self):
        owner, base, _ = self.layout()
        graph = owner.action_manager.parametric_graph
        original = graph.to_data()
        undo = owner.action_manager.graph_undo.copy()
        owner.move_history_marker(2)
        owner.inspect_timeline_entry(owner.timeline_widget.item(1))
        dialog = owner.active_operation_dialog
        self.assertIsInstance(dialog, FeatureEditor)
        self.assertEqual(dialog.feature.id, base.id)
        self.assertIsNone(owner.timeline_preview)
        dialog.fields[('dimensions', 0)][0].setText('6')
        dialog.reject()
        self.assertIsNotNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertEqual(owner.timeline_preview.solid_id, base.id)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), original)
        self.assertEqual(owner.action_manager.graph_undo, undo)
        owner.move_history_marker(3)

    def test_context_edit_rebuilds_later_geometry_and_keeps_one_undo_step(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        original = manager.parametric_graph.to_data()
        ids = [f.id for f in manager.parametric_graph.features]
        undo = len(manager.graph_undo)
        initial_volume = manager.current_part.volume
        owner.move_history_marker(2)
        target = owner.timeline_widget.item(1)

        def activate(menu, _position):
            next(action for action in menu.actions() if action.objectName() == 'timelineEditFeature').trigger()

        with patch.object(owner, 'execute_timeline_menu', activate):
            owner.history_preview_context_menu(target, QtCore.QPoint())
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.feature.id, base.id)
        dialog.fields[('dimensions', 0)][0].setText('4')
        dialog.accept()
        self.assertIsNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertEqual([f.id for f in manager.parametric_graph.features], ids)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, 2 * initial_volume)
        self.assertEqual(len(manager.graph_undo), undo + 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)

    def initialize_sketch_workspace(self, owner):
        from UI.main.ActionManager import ActionManagerUI
        solid, sketch = QtWidgets.QWidget(), QtWidgets.QWidget()
        owner.tool_tabs.addTab(solid, 'Solid')
        owner.tool_tabs.addTab(sketch, 'Sketch')
        owner.tool_tabs.setTabVisible(owner.tool_tabs.indexOf(sketch), False)
        owner.tool_tabs_widgets = {'solid': solid, 'sketch': sketch}
        owner.action_manager_ui = ActionManagerUI(owner.tool_tabs_widgets)

    def test_insert_sketch_at_marker_keeps_later_features_and_is_undoable(self):
        owner, base, final = self.layout()
        self.initialize_sketch_workspace(owner)
        manager = owner.action_manager
        graph = manager.parametric_graph
        original = graph.to_data()
        original_volume = manager.current_part.volume
        owner.move_history_marker(1)
        self.assertTrue(owner.history_insert_sketch_menu.isEnabled())
        owner.history_insert_sketch_menu.actions()[0].trigger()
        self.assertIsNone(owner.timeline_preview)
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['sketch'])
        ref = manager.plotter.actors['history_sketch_reference']
        self.assertFalse(ref.GetPickable())
        self.assertFalse(manager.plotter.actors['main_part'].GetVisibility())
        self.assertAlmostEqual(ref.mapper.dataset.volume, graph.results[base.id].volume, places=4)
        sketch_id = manager.history_edit_id
        candidate = manager.history_edit_graph
        candidate.edit(sketch_id, parameters={
            'points': {'a': [0, 0], 'b': [2, 0]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
        })
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            owner.finish_current_sketch()
        warning.assert_not_called()
        self.assertFalse(manager.sketch_editing)
        self.assertIsNone(owner.timeline_preview)
        self.assertNotIn('history_sketch_reference', manager.plotter.actors)
        self.assertEqual(manager.parametric_graph.features[2].id, sketch_id)
        self.assertEqual(manager.parametric_graph.features[-1].id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, original_volume)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[2].id, sketch_id)

    def test_cancel_inserted_sketch_restores_history_marker_without_history_change(self):
        owner, base, _ = self.layout()
        self.initialize_sketch_workspace(owner)
        manager = owner.action_manager
        graph = manager.parametric_graph
        owner.move_history_marker(1)
        self.assertTrue(owner.insert_origin_sketch_at_marker('XZ'))
        self.assertEqual(tuple(manager.active_normal), (0., 1., 0.))
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes) as question:
            owner.cancel_selection()
        question.assert_not_called()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.sketch_editing)
        self.assertIsNotNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 1)
        self.assertEqual(owner.timeline_preview.solid_id, base.id)
        self.assertNotIn('history_sketch_reference', manager.plotter.actors)
        self.assertFalse(manager.graph_undo)
        owner.move_history_marker(3)

    def test_clicking_a_historical_face_binds_to_that_version_and_keeps_later_geometry(self):
        owner, base, final = self.layout()
        self.initialize_sketch_workspace(owner)
        manager = owner.action_manager
        graph = manager.parametric_graph
        original = graph.to_data()
        volume = manager.current_part.volume
        owner.move_history_marker(1)
        preview = owner.timeline_preview
        face_action = next(action for action in owner.history_insert_sketch_menu.actions()
                           if action.objectName() == 'timelineInsertSketchFace')
        self.assertTrue(face_action.isEnabled())
        face_action.trigger()
        self.assertTrue(preview.actor.GetPickable())

        # Project a point on the top face using the actual preview renderer.
        plotter = manager.plotter
        plotter.view_xy()
        plotter.reset_camera()
        top = max(graph.results[base.id].faces(), key=lambda face: face.center().Z)
        point = tuple(top.center())
        plotter.renderer.SetWorldPoint(*point, 1)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        self.assertTrue(manager.sketch_editing)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIsNone(owner.timeline_preview)
        self.assertIs(manager.parametric_graph, graph)
        sketch_id = manager.history_edit_id
        candidate = manager.history_edit_graph
        support = candidate.features[1]
        self.assertEqual(support.input_id, base.id)
        self.assertEqual(support.parameters['face']['feature_id'], base.id)
        self.assertAlmostEqual(candidate.results[sketch_id].plane.origin.Z, point[2])
        candidate.edit(sketch_id, parameters={
            'points': {'a': [0, 0], 'b': [1, 0]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
        })
        owner.finish_current_sketch()
        self.assertFalse(manager.sketch_editing)
        self.assertEqual(manager.parametric_graph.features[2].id, sketch_id)
        self.assertEqual(manager.parametric_graph.features[-1].id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, volume)
        rebuilt = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(rebuilt.results[sketch_id].plane.origin.Z, point[2])
        self.assertAlmostEqual(rebuilt.results[final.id].volume, volume)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)

    def test_face_pick_escape_and_marker_move_disarm_the_preview_actor(self):
        owner, base, _ = self.layout()
        self.initialize_sketch_workspace(owner)
        manager = owner.action_manager
        graph = manager.parametric_graph
        owner.move_history_marker(0)
        self.assertFalse(owner.can_pick_sketch_face())
        self.assertFalse(owner.begin_sketch_face_pick())
        owner.move_history_marker(1)
        self.assertTrue(owner.begin_sketch_face_pick())
        actor = owner.timeline_preview.actor
        self.assertTrue(actor.GetPickable())
        owner.cancel_selection()
        self.assertIsNotNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 1)
        self.assertFalse(actor.GetPickable())
        self.assertIsNone(manager.operation_scene_click)
        self.assertTrue(owner.begin_sketch_face_pick())
        owner.move_history_marker(2)
        self.assertEqual(owner.timeline_preview.solid_id, base.id)
        self.assertFalse(actor.GetPickable())
        self.assertIsNone(manager.operation_scene_click)
        self.assertTrue(owner.begin_sketch_face_pick())
        owner.move_history_marker(3)
        self.assertIsNone(owner.timeline_preview)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_face_support_rebuild_tracks_earlier_feature_and_rejects_curved_faces(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        graph = manager.parametric_graph
        self.assertFalse(manager.is_historical_planar_face(0, 0))
        faces = graph.results[base.id].faces()
        index = max(range(len(faces)), key=lambda i: faces[i].center().Z)
        manager.insert_face_sketch(1, index)
        candidate = manager.history_edit_graph
        sketch_id = manager.history_edit_id
        original_height = candidate.results[sketch_id].plane.origin.Z
        candidate.edit(base.id, parameters={'type': 'box', 'dimensions': [2, 3, 5]})
        self.assertGreater(candidate.results[sketch_id].plane.origin.Z, original_height)
        self.assertAlmostEqual(candidate.results[final.id].volume, 2 * 3 * 5 * 8)
        manager.cancel_history_sketch()
        self.assertIs(manager.parametric_graph, graph)
        curved = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [2, 3]})
        with patch.object(manager, 'parametric_graph', FeatureGraph([curved])):
            shape = manager.parametric_graph.latest_solid
            index = next(i for i, face in enumerate(shape.faces()) if face.geom_type.name == 'CYLINDER')
            self.assertFalse(manager.is_historical_planar_face(1, index))
            with self.assertRaisesRegex(ValueError, 'planar face'):
                manager.insert_face_sketch(1, index)
        self.assertFalse(manager.sketch_editing)
        self.assertFalse(manager.graph_undo)

    def test_reference_face_auto_projection_is_opt_in_and_cancel_keeps_the_model(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        graph = manager.parametric_graph
        faces = graph.results[base.id].faces()
        face = max(range(len(faces)), key=lambda i: faces[i].center().Z)
        original = graph.to_data()

        self.assertFalse(manager.auto_project_reference_edges)
        manager.insert_face_sketch(1, face)
        self.assertFalse(manager.history_edit_graph.results[manager.history_edit_id].linked_edges)
        manager.cancel_history_sketch()

        manager.auto_project_reference_edges = True
        manager.insert_face_sketch(1, face)
        draft, sketch_id = manager.history_edit_graph, manager.history_edit_id
        sketch = draft.results[sketch_id]
        keys = {name for name, _ in sketch.linked_edges}
        self.assertEqual(len(keys), 4)
        self.assertEqual(len(sketch.profiles), 1)
        self.assertEqual(len(manager.history_link_actors), 4)
        draft.edit(base.id, parameters={'type': 'box', 'dimensions': [2, 3, 5]})
        updated = draft.results[sketch_id]
        self.assertEqual({name for name, _ in updated.linked_edges}, keys)
        self.assertGreater(updated.plane.origin.Z, sketch.plane.origin.Z)
        self.assertIn(final.id, draft.results)
        manager.cancel_history_sketch()
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)

        manager.insert_origin_sketch(1, 'XY')
        self.assertFalse(manager.history_edit_graph.results[manager.history_edit_id].linked_edges)
        manager.cancel_history_sketch()

    def test_coplanar_auto_projection_uses_displayed_geometry_only_in_new_drafts(self):
        owner, _, final = self.layout()
        manager = owner.action_manager
        graph = manager.parametric_graph
        original = graph.to_data()
        level = max(face.center().Z for face in graph.latest_solid.faces())

        self.assertFalse(manager.auto_project_coplanar_geometry)
        manager._start_sketch((0, 0, 1), (0, 0, level))
        self.assertIsNone(manager.history_edit_id)
        manager.cancel_history_sketch()

        manager.auto_project_coplanar_geometry = True
        manager._start_sketch((0, 0, 1), (0, 0, level + 1.))
        self.assertIsNone(manager.history_edit_id)
        manager.cancel_history_sketch()

        actor = manager.plotter.actors['main_part']
        actor.SetVisibility(False)
        manager._start_sketch((0, 0, 1), (0, 0, level))
        self.assertIsNone(manager.history_edit_id)
        manager.cancel_history_sketch()
        manager.plotter.actors['main_part'].SetVisibility(True)

        manager._start_sketch((0, 0, 1), (0, 0, level))
        model, sketch_id = manager.history_edit_graph, manager.history_edit_id
        self.assertIsNotNone(model)
        sketch = model.feature_step(sketch_id)
        support = model.feature_step(sketch.input_id)
        self.assertNotIn('face', support.parameters)
        link, = sketch.parameters['links']
        self.assertEqual(link['source_id'], final.id)
        self.assertEqual(len(model.results[sketch_id].linked_edges), 4)
        manager.cancel_history_sketch()
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)

    def test_insertion_rejects_references_to_future_steps(self):
        base = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        graph = FeatureGraph([base])
        scale = Feature.create('Scale', 'scale', {'factor': 2}, base.id)
        with self.assertRaisesRegex(ValueError, 'later step'):
            graph.inserting(0, [scale])
        with self.assertRaisesRegex(ValueError, 'already exists'):
            graph.inserting(1, [base])
        self.assertEqual(graph.features, (base,))

    def test_future_and_unavailable_features_do_not_offer_an_editor(self):
        owner, _, _ = self.layout()
        owner.move_history_marker(1)
        self.assertIsNone(owner.preview_edit_target(owner.timeline_widget.item(3)))
        self.assertIsNone(owner.preview_edit_target(owner.timeline_widget.item(0)))
        owner.move_history_marker(3)


if __name__ == '__main__':
    unittest.main()
