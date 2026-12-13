"""Planar Move / Copy uses one exact sketch draft and stable undo."""
import unittest

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.content import LayoutManager
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_move import transform_sketch_selection
from test_sketch_offset_edit import host_offset_editor
import test_sketch_scene_constraints as viewport_fixture


class SketchMoveGripTest(unittest.TestCase):
    def design(self, with_solid=True):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-3., -2.], 'b': [1., -2.], 'c': [1., 1.], 'd': [-3., 1.],
                       'pivot': [-2.5, 2.], 'target': [6., 2.5]},
            'entities': [{'type': 'line', 'points': list('abcda')}],
            'constraints': [{'kind': 'distance', 'entities': ['a', 'b'], 'value': 4.}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'shift': 2.})
        if with_solid:
            key, = graph.results[sketch.id].profile_keys
            extrusion = Feature.create('Extrude', 'extrude', {'distance': 2., 'profile_key': key}, sketch.id)
            graph = FeatureGraph([plane, sketch, extrusion], graph.parameters, previous=graph)
        return sketch, graph

    def host(self, graph, sketch):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        manager.set_history_selection([('entity', 0)])
        owner.sketch_tools.start('move')
        self.assertTrue(panels)
        return owner, manager, panels[-1]

    @staticmethod
    def pixel(manager, world):
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*world, 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint()[:2])

    @staticmethod
    def move_pointer(manager, cursor, click=False, release=False):
        manager.plotter.iren.interactor.SetEventPosition(*map(round, cursor))
        manager._on_hover()
        if click:
            manager._on_click()
        if release:
            manager._finish_history_drag()

    def test_exact_pivot_rotation_and_copied_profile_keep_native_constraints(self):
        sketch, graph = self.design()
        source = graph.results[sketch.id]
        changed = transform_sketch_selection(graph, sketch.id, [('entity', 0)], (2., 4.), 90., False,
                                             pivot=(1., -2.))
        state = changed.results[sketch.id].constraint_status
        np.testing.assert_allclose(state.points['a'], (3., -2.), atol=1e-8)
        np.testing.assert_allclose(state.points['b'], (3., 2.), atol=1e-8)
        self.assertEqual(changed.results[sketch.id].profile_keys, source.profile_keys)
        solid = graph.features[-1]
        self.assertAlmostEqual(changed.results[solid.id].volume, graph.results[solid.id].volume)
        self.assertAlmostEqual(changed.results[solid.id].center().X, 1.5)
        copied = transform_sketch_selection(graph, sketch.id, [('entity', 0)], (14., 4.), 90., True,
                                            pivot=(1., -2.))
        state = copied.results[sketch.id].constraint_status
        self.assertEqual(len(copied.results[sketch.id].profiles), 2)
        for name, point in source.constraint_status.points.items():
            np.testing.assert_allclose(state.points[name], point)
        with self.assertRaisesRegex(ValueError, 'finite point'):
            transform_sketch_selection(graph, sketch.id, [('entity', 0)], (2., 4.), 25., False,
                                       pivot=(float('nan'), 0.))

    def test_native_free_drag_bypasses_marquee_and_pivot_follows_preview(self):
        sketch, graph = self.design()
        owner, manager, panel = self.host(graph, sketch)
        session = panel.session
        draft = manager.history_edit_graph
        grips = session.manipulators
        self.assertEqual(set(grips.grips), {'free', 'move_x', 'move_y', 'rotation'})
        rect = grips.badges.bounds('free')
        cursor = np.asarray([rect.center().x(), rect.center().y()])
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        viewport.ren_win = manager.plotter.ren_win
        width, height = viewport.ren_win.GetSize()
        viewport.resize(width, height)
        router = SceneSelectionGesture(viewport, manager)
        qpoint = QtCore.QPointF(cursor[0], height - 1 - cursor[1])
        qevent = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, qpoint, qpoint, QtCore.Qt.LeftButton,
                                   QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.assertFalse(router.eventFilter(viewport, qevent))
        self.assertIsNone(router.press)
        self.move_pointer(manager, cursor, click=True)
        self.assertIsNotNone(grips.drag)
        self.assertFalse(manager.scene_selection_enabled())
        original = np.asarray(grips.grips['free'].world)
        target = np.asarray((2., 1.5, 0.))
        delta = self.pixel(manager, target) - self.pixel(manager, (0., 0., 0.))
        self.move_pointer(manager, cursor + delta, release=True)
        self.assertIsNone(grips.drag)
        self.assertTrue(manager.scene_selection_enabled())
        actual = np.asarray([number.value() for number in panel.numbers[:2]])
        np.testing.assert_allclose(actual, target[:2], atol=.05)
        np.testing.assert_allclose(grips.grips['free'].world, original + (*actual, 0.))
        self.assertIs(manager.history_edit_graph, draft)
        panel.apply_button.click()
        moved = manager.history_edit_graph
        self.assertIsNot(moved, draft)
        expected = graph.results[sketch.id].constraint_status.points['a'] + actual
        np.testing.assert_allclose(moved.results[sketch.id].constraint_status.points['a'], expected)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), moved.to_data())
        self.app.processEvents()

    def test_native_pivot_repick_preserves_pose_and_point_to_point_drafts_exact_target(self):
        sketch, graph = self.design()
        owner, manager, panel = self.host(graph, sketch)
        session = panel.session
        draft = manager.history_edit_graph

        def point(name):
            state = graph.results[sketch.id].constraint_status
            return self.pixel(manager, (*state.points[name], 0.))

        panel.numbers[2].setValue(27.)
        self.assertIsNotNone(session.candidate)
        before = session.candidate.results[sketch.id].constraint_status.points.copy()
        self.assertTrue(session.choose_pivot())
        self.assertFalse(manager.scene_selection_enabled())
        self.move_pointer(manager, point('pivot'), click=True)
        self.assertEqual(session.fixed_pivot, (-2.5, 2.))
        self.assertIsNotNone(session.candidate)
        for name, expected in before.items():
            np.testing.assert_allclose(session.candidate.results[sketch.id].constraint_status.points[name],
                                       expected, atol=1e-8)
        self.assertTrue(session.choose_move_points())
        self.move_pointer(manager, point('a'), click=True)
        self.assertEqual(session.point_pick, 'destination')
        self.assertFalse(session.confirm())
        self.move_pointer(manager, point('target'), click=True)
        self.assertIsNone(session.point_pick)
        result = session.candidate.results[sketch.id].constraint_status
        np.testing.assert_allclose(result.points['a'], (6., 2.5), atol=1e-8)
        self.assertIs(manager.history_edit_graph, draft)
        manager.stop_sketch_modifier()
        self.assertIs(manager.history_edit_graph, draft)
        self.assertFalse(manager.undo_solid())
        self.app.processEvents()

    def test_formula_translation_locks_the_corresponding_handles_but_not_others(self):
        sketch, graph = self.design(False)
        _, manager, panel = self.host(graph, sketch)
        draft = manager.history_edit_graph
        field = panel.numbers[0]
        self.assertTrue(field.apply_input('shift'))
        panel.refresh()
        session = panel.session
        self.assertNotIn('move_x', session.manipulators.grips)
        self.assertNotIn('free', session.manipulators.grips)
        self.assertIn('move_y', session.manipulators.grips)
        self.assertIn('rotation', session.manipulators.grips)
        self.assertFalse(session.choose_move_points())
        self.assertEqual(field.stored_expression(), 'shift')
        self.assertIs(manager.history_edit_graph, draft)
        manager.stop_sketch_modifier()
        self.app.processEvents()
