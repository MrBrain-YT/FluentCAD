"""One associative offset can be found from either its original or its copies."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

from PySide6 import QtWidgets
import numpy as np
import pyvista as pv

from UI.main.content import LayoutManager
from UI.model.feature_graph import FeatureGraph

from test_sketch_offset_edit import host_offset_editor, scene
import test_sketch_scene_constraints as viewport_fixture


class OffsetGlyphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_source_and_both_results_have_pickable_screen_glyphs_and_real_highlight(self):
        graph, sketch = scene()
        params = sketch.parameters
        params['offsets'][0]['both_sides'] = True
        graph = FeatureGraph([graph.features[0], replace(sketch, parameters=params)], graph.parameters)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        overlay = manager.history_offset_badges
        self.assertEqual(set(overlay.labels), {('first', 'source'), ('first', 'plus'), ('first', 'minus')})
        self.assertEqual(len(overlay.sources['first']), 1)
        self.assertEqual(len(overlay.outputs['first']), 2)
        manager.plotter.set_background('white')
        manager.plotter.render()
        frame = manager.plotter.screenshot()
        for key in overlay.labels:
            with self.subTest(role=key[1]):
                rect = overlay.bounds(key)
                center = rect.center()
                self.assertEqual(manager.history_offset_at((center.x(), center.y())), 'first')
                x, y, w, h = map(round, rect.getRect())
                tile = frame[frame.shape[0] - y-h:frame.shape[0] - y, x:x+w]
                self.assertGreater(np.count_nonzero(np.all(tile[:, :, :3] < 185, axis=2)), 5)
        center = overlay.bounds(('first', 'source')).center()
        manager.plotter.iren.interactor.SetEventPosition(round(center.x()), round(center.y()))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('offset', 'first'))
        self.assertIsNotNone(manager.hover_actor)
        self.assertEqual(manager.select_context_sketch_geometry(), ('offset', 'first'))
        from UI.model.ActionManager import SELECTION_COLOR

        for actor in overlay.actors('first'):
            np.testing.assert_allclose(actor.GetProperty().GetColor(), pv.Color(SELECTION_COLOR).float_rgb)
        self.assertTrue(all(not actor.GetPickable() for actor, *_ in overlay.labels.values()))
        manager.set_sketch_display('construction', False)
        self.assertNotIn(('first', 'source'), overlay.labels)
        self.assertIn(('first', 'plus'), overlay.labels)
        manager.set_sketch_display('constraints', False)
        self.assertFalse(overlay.labels)
        self.assertIsNone(manager.history_offset_at((center.x(), center.y())))
        manager.set_sketch_display('construction', True)
        manager.set_sketch_display('constraints', True)
        self.assertEqual(len(overlay.labels), 3)

    def test_right_click_source_glyph_edits_and_delete_detaches_undoably(self):
        graph, sketch = scene()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)

        def select(role):
            pos = manager.history_offset_badges.bounds(('first', role)).center()
            manager.plotter.iren.interactor.SetEventPosition(round(pos.x()), round(pos.y()))
            self.assertEqual(manager.select_context_sketch_geometry(), ('offset', 'first'))

        select('source')
        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        self.assertEqual(menu.actions()[0].text(), 'Edit offset distance…')
        owner.scene_selection = SimpleNamespace(_display_point=lambda position: (position.x(), position.y()))
        position = manager.history_offset_badges.bounds(('first', 'source')).center()
        self.assertTrue(owner.edit_dimension_at(position))
        edit = panels[-1]
        edit.distance.setText('gap + .5')
        edit.refresh()
        self.assertTrue(edit.apply_button.isEnabled())
        self.assertEqual(edit.session.graph.to_data(), graph.to_data())
        edit.apply_button.click()
        changed = manager.history_edit_graph
        self.assertAlmostEqual(changed.results[sketch.id].offset_edges[0][1].position_at(.5).Y, 1.5)
        select('output')
        self.assertTrue(manager.delete_history_constraints())
        detached = manager.history_edit_graph.results[sketch.id]
        self.assertEqual(detached.offset_edges, ())
        self.assertAlmostEqual(detached.detached_edges[0][1].position_at(.5).Y, 1.5)
        self.assertFalse(manager.history_offset_badges.labels)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        self.assertEqual(len(manager.history_offset_badges.labels), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
