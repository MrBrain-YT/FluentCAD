"""Existing sketch fillets and chamfers can be edited without deleting their sources."""
from dataclasses import replace
import unittest

from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_corners import update_corner_graph
from UI.model.sketch_projection_curves import sketch_curve_name

from test_sketch_chamfer_modes import outline_graph
from test_sketch_offset_edit import host_offset_editor
import test_sketch_scene_constraints as viewport_fixture


def existing_corner(kind='chamfer', *, dependent=False):
    base, sketch, outline = outline_graph()
    params = sketch.parameters
    params['corners'] = [{'id': 'corner1', 'kind': kind, 'size': 1.5,
                          'sources': [sketch_curve_name(outline, i) for i in (0, 1)],
                          'ends': [1, 0]}]
    if dependent:
        params['offsets'] = [{'id': 'parallel', 'distance': .1, 'closed': False,
                              'sources': [['corner:corner1', False]]}]
    sketch = replace(sketch, parameters=params)
    features = [base.features[0], sketch]
    if not dependent:
        features.append(base.features[-1])
    graph = FeatureGraph(features, base.parameters, previous=base)
    return graph, sketch


class EditSketchCornerTest(unittest.TestCase):
    def test_exact_fillet_radius_update_recovers_same_id_and_removal_restores_solid(self):
        graph, sketch = existing_corner('fillet')
        changed = update_corner_graph(graph, sketch.id, 'corner:corner1', size='setback')
        self.assertEqual(changed.features[1].parameters['corners'][0]['size'], 'setback')
        key, fillet = changed.results[sketch.id].corner_edges[0]
        self.assertEqual(key, 'corner:corner1')
        self.assertAlmostEqual(fillet.radius, 2.)
        self.assertLess(changed.latest_solid.volume, graph.latest_solid.volume)
        self.assertEqual(changed.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        removed = update_corner_graph(changed, sketch.id, key, remove=True)
        self.assertAlmostEqual(removed.latest_solid.volume, 144.)
        self.assertEqual(removed.results[sketch.id].corner_edges, ())

    def test_remove_preserves_linked_dependents_by_refusing_broken_identity(self):
        graph, sketch = existing_corner(dependent=True)
        original = graph.to_data()
        self.assertEqual(len(graph.results[sketch.id].offset_edges), 1)
        with self.assertRaisesRegex(ValueError, 'missing|ambiguous|dependent'):
            update_corner_graph(graph, sketch.id, 'corner:corner1', remove=True)
        self.assertEqual(graph.to_data(), original)
        updated = update_corner_graph(graph, sketch.id, 'corner:corner1', size=2.)
        self.assertEqual(updated.results[sketch.id].offset_edges[0][0], 'offset:parallel:0:0')

    def test_native_connector_menu_switches_mode_previews_cancel_applies_and_removes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = existing_corner()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        panels = host_offset_editor(self, owner, manager)

        def menu():
            key, edge = manager.history_edit_graph.results[sketch.id].corner_edges[0]
            renderer = manager.plotter.renderer
            renderer.SetWorldPoint(*edge.position_at(.5), 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            manager.plotter.iren.interactor.SetEventPosition(round(x), round(y))
            self.assertEqual(manager.select_context_sketch_geometry(), ('corner', key))
            result = QtWidgets.QMenu()
            owner.add_sketch_context_items(result)
            return result

        for apply in (False, True):
            context = menu()
            context.actions()[0].trigger()
            panel = panels[-1]
            self.assertAlmostEqual(panel.numbers[0].value(), 1.5)
            mode = panel.findChild(QtWidgets.QComboBox)
            mode.setCurrentIndex(mode.findData('distance_angle'))
            panel.numbers[0].apply_input('setback')
            panel.numbers[-1].apply_input('draft')
            panel.refresh()
            self.assertEqual(len(panel.session.preview), 3)
            self.assertTrue(panel.apply_button.isEnabled())
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            (panel.apply_button if apply else panel.done_button).click()
            self.assertIsNone(manager.sketch_modifier)
        changed = manager.history_edit_graph
        entry, = changed.features[1].parameters['corners']
        self.assertEqual((entry['id'], entry['size'], entry['secondary']), ('corner1', 'setback', 'draft'))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        context = menu()
        context.actions()[1].trigger()
        self.assertEqual(manager.history_edit_graph.results[sketch.id].corner_edges, ())
        self.assertAlmostEqual(manager.history_edit_graph.latest_solid.volume, 144.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
