"""Text frames support native viewport placement and expression-safe resizing."""
import unittest

import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_text_dialog import SketchTextDialog
from UI.main.sketch_text_frame_canvas import FrameDraft
from UI.model.feature_graph import Feature, FeatureGraph
import test_sketch_scene_constraints as viewport_fixture


class TextFrameCanvasTest(unittest.TestCase):
    @staticmethod
    def scene(expr=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [-3., -2.], 'b': [4., 3.]}
        args = {'points': points, 'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True}]}
        values = {}
        if expr:
            args['points']['Text.A'] = ['offset', -2.]
            args['entities'].append({'type': 'text', 'center': 'Text.A', 'text': 'A', 'size': 1.,
                                     'font': 'Arial', 'frame': ['width', 6.]})
            values.update(offset=1., width=8.)
        sketch = Feature.create('Sketch', 'planar_sketch', args, plane.id)
        return sketch, FeatureGraph([plane, sketch], values)

    def viewport(self, expr=False):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, graph = self.scene(expr)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        dialog = SketchTextDialog(manager, frame=True, index=1 if expr else None)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.enable_scene_interaction())
        def reject_if_active():
            if dialog.frame_canvas is not None:
                dialog.reject()
        self.addCleanup(reject_if_active)
        return sketch, graph, manager, dialog

    @staticmethod
    def pixel(manager, position):
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*position, 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint()[:2])

    def pointer(self, manager, cursor, *, click=False, release=False):
        manager.plotter.iren.interactor.SetEventPosition(*map(round, cursor))
        manager._on_hover()
        if click:
            manager._on_click()
        if release:
            manager._finish_history_drag()

    def test_corner_direction_and_clamped_resize_definitions(self):
        frame = FrameDraft.corners((7., -4.), (1., 5.))
        self.assertEqual(frame.values(), (1., -4., 6., 9.))
        self.assertEqual(frame.resized('width', (-6., 30.)).values(), (1., -4., .001, 9.))
        self.assertEqual(frame.resized('move', (2., .5)).values(), (3., -3.5, 6., 9.))
        with self.assertRaisesRegex(ValueError, 'positive width'):
            FrameDraft.corners((0., 0.), (0., 5.))

    def test_two_snapped_corners_preview_then_size_drag_commits_once(self):
        sketch, graph, manager, dialog = self.viewport()
        interaction = dialog.frame_canvas
        self.assertTrue(manager.interaction_locked)
        self.assertFalse(manager.scene_selection_enabled())
        dialog.text.setText('A')
        dialog.size.setValue(2.)
        dialog.draw_frame.click()
        self.assertTrue(interaction.picking)
        first = self.pixel(manager, (-3., -2., 0.))
        second = self.pixel(manager, (4., 3., 0.))
        self.pointer(manager, first, click=True)
        self.assertTrue(np.allclose(interaction.first, (-3., -2.)))
        self.pointer(manager, second)
        self.assertEqual(len(interaction.preview), 4)
        self.pointer(manager, second, click=True)
        self.assertFalse(interaction.picking)
        self.assertIs(manager.history_edit_graph, graph)
        self.assertEqual((dialog.x.value(), dialog.y.value()), (-3., -2.))
        self.assertEqual((dialog.frame_width.value(), dialog.frame_height.value()), (7., 5.))
        target = interaction.badges.bounds('size').center()
        cursor = np.asarray([target.x(), target.y()])
        self.pointer(manager, cursor, click=True)
        self.assertEqual(interaction.drag[0], 'size')
        offset = self.pixel(manager, (1.5, 1., 0.)) - self.pixel(manager, (0., 0., 0.))
        self.pointer(manager, cursor + offset, release=True)
        self.assertIsNone(interaction.drag)
        self.assertAlmostEqual(dialog.frame_width.value(), 8.5, delta=.06)
        self.assertAlmostEqual(dialog.frame_height.value(), 6., delta=.06)
        self.assertIs(manager.history_edit_graph, graph)
        dialog.accept()
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIsNone(manager.operation_scene_release)
        self.assertFalse(interaction.badges.labels)
        result = manager.history_edit_graph
        frame = result.features[-1].parameters['entities'][-1]['frame']
        self.assertAlmostEqual(frame[0], 8.5, delta=.06)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), result.to_data())
        self.app.processEvents()

    def test_cancel_keeps_formulas_and_graph_when_only_height_can_be_dragged(self):
        _, graph, manager, dialog = self.viewport(expr=True)
        interaction = dialog.frame_canvas
        self.assertEqual(set(interaction.badges.labels), {'height'})
        self.assertFalse(interaction.start_picking())
        rect = interaction.badges.bounds('height').center()
        cursor = np.asarray([rect.x(), rect.y()])
        self.pointer(manager, cursor, click=True)
        offset = self.pixel(manager, (0., 2., 0.)) - self.pixel(manager, (0., 0., 0.))
        self.pointer(manager, cursor + offset, release=True)
        self.assertEqual(dialog._authored(dialog.x), 'offset')
        self.assertEqual(dialog._authored(dialog.frame_width), 'width')
        self.assertAlmostEqual(dialog.frame_height.value(), 8., delta=.06)
        dialog.reject()
        self.assertFalse(manager.interaction_locked)
        self.assertIs(manager.history_edit_graph, graph)
        self.assertFalse(manager.undo_solid())
        self.app.processEvents()
