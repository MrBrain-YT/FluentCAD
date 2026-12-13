"""Pattern handles update only expression-aware draft controls, even in a tilted view."""
import math
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_tool_settings import SketchToolSettings
from UI.model.sketch_pattern_grips import circular_grips, rectangular_grips
from UI.model.sketch_viewport_grips import GripDrag
from test_sketch_circular_suppression import scene as circular_scene
from test_sketch_offset_edit import host_offset_editor
from test_sketch_pattern_distribution import design, pattern
import test_sketch_scene_constraints as viewport_fixture


class PatternGripGeometryTest(unittest.TestCase):
    def test_signed_extent_uses_half_of_symmetric_total_and_orthogonal_projection(self):
        plane = cad.Plane(origin=(3., 1., 5.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        x = plane.from_local_coords(cad.Edge.make_line((0., 0.), (2., 0.)))
        y = plane.from_local_coords(cad.Edge.make_line((0., 0.), (3., 4.)))
        values = (5, 3, -8., 12., True, False, 'extent', 'spacing')
        origin = np.asarray(tuple(plane.origin))
        grips = {item.key: item for item in rectangular_grips(plane, x, y, values, origin, 1.)}
        dx, dy = grips['distance_x'], grips['distance_y']
        axis = np.asarray(tuple(plane.x_dir))
        guide = np.asarray(dy.axis)
        np.testing.assert_allclose(dx.world, origin - axis * 4.)
        self.assertAlmostEqual(dx.gain, .5)
        self.assertAlmostEqual(dy.gain, 2.)
        start = np.asarray(dx.world) + np.asarray(tuple(plane.y_dir)) * .2
        drag = GripDrag(dx, (50., 50.), start, 14.)
        self.assertAlmostEqual(drag.update((71., 53.), start - axis * 2.), -12.)
        drag = GripDrag(dy, (50., 50.), dy.world, 14.)
        self.assertAlmostEqual(drag.update((70., 60.), np.asarray(dy.world) + guide * 5.), 14.5)
        count = grips['count_x']
        drag = GripDrag(count, (50., 50.), count.world, 14.)
        self.assertEqual(drag.update((64., 50.), count.world), 7)
        self.assertEqual(drag.update((4000., 50.), count.world), 33)
        self.assertEqual(drag.update((-4000., 50.), count.world), 1)

    def test_angle_uses_continuous_sweep_even_across_half_turn(self):
        plane = cad.Plane.XY
        center = (4., 1., 0.)
        grips = {item.key: item for item in circular_grips(plane, center, (5, 300., True), (9., 1., 0.), .6)}
        sweep = grips['sweep']

        def point(degrees):
            radians = math.radians(degrees)
            return center[0] + 5. * math.cos(radians), center[1] + 5. * math.sin(radians), 0.

        np.testing.assert_allclose(sweep.world, point(150.))
        drag = GripDrag(sweep, (42., 100.), point(150.), 14.)
        self.assertAlmostEqual(drag.update((20., 98.), point(177.)), 354.)
        self.assertAlmostEqual(drag.update((12., 92.), point(190.)), 359.999999)
        self.assertAlmostEqual(drag.update((24., 65.), point(165.)), 309.999999)
        reverse = {item.key: item for item in circular_grips(plane, center, (5, -270., False), (9., 1., 0.), .6)}
        drag = GripDrag(reverse['sweep'], (40., 40.), point(-270.), 14.)
        self.assertAlmostEqual(drag.update((42., 40.), point(-290.)), -290.)


class PatternGripSceneTest(unittest.TestCase):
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
        return owner, manager, host_offset_editor(self, owner, manager)

    @staticmethod
    def move_pointer(manager, point):
        manager.plotter.iren.interactor.SetEventPosition(*map(round, point))
        manager._on_hover()

    def start_drag(self, manager, grip):
        overlay = manager.sketch_modifier.manipulators
        rect = overlay.badges.bounds(grip)
        self.assertIsNotNone(rect)
        cursor = rect.center().x(), rect.center().y()
        self.move_pointer(manager, cursor)
        manager._on_click()
        self.assertIsNotNone(overlay.drag)
        self.assertEqual(overlay.drag.grip.key, grip)
        return cursor

    def test_native_rectangular_distance_drag_preview_apply_cancel_and_undo(self):
        sketch, graph = design()
        graph.edit(sketch.id, parameters=pattern(graph, sketch.id, count_y=3, spacing_y=3.,
                                                spacing_x='span / 3', distance_type_y='extent'))
        owner, manager, panels = self.host(graph, sketch)
        before = graph.to_data()
        self.assertTrue(owner.edit_sketch_pattern_at('test'))
        panel = panels[-1]
        manip = panel.session.manipulators
        self.assertNotIn('distance_x', manip.grips)  # authored field is a formula
        self.assertIn('distance_y', manip.grips)

        def drag():
            x, y = self.start_drag(manager, 'distance_y')
            renderer = manager.plotter.renderer
            pixels = []
            for world in ((0., 0., 0.), (0., 1.5, 0.)):
                renderer.SetWorldPoint(*world, 1.)
                renderer.WorldToDisplay()
                pixels.append(renderer.GetDisplayPoint()[1])
            self.move_pointer(manager, (x, y + pixels[1] - pixels[0]))
            manager._finish_history_drag()
            self.assertIsNone(manip.drag)
            self.assertAlmostEqual(panel.numbers[3].value(), 4.5, delta=.06)
            self.assertEqual(manager.history_edit_graph.to_data(), before)

        drag()
        panel.done_button.click()
        self.assertFalse(manip.badges.labels)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(owner.edit_sketch_pattern_at('test'))
        panel = panels[-1]
        manip = panel.session.manipulators
        drag()
        panel.apply_button.click()
        edited = manager.history_edit_graph.features[1].parameters['patterns'][0]
        self.assertEqual(edited['spacing_x'], 'span / 3')
        self.assertAlmostEqual(edited['spacing_y'], 4.5, delta=.06)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.app.processEvents()

    def test_native_angle_drag_and_full_mode_only_update_the_circular_draft(self):
        graph, sketch = circular_scene()
        params = graph.features[1].parameters
        params['patterns'][0].update(count=5, angle=120.)
        graph.edit(sketch.id, parameters=params)
        owner, manager, panels = self.host(graph, sketch)
        self.assertTrue(owner.edit_sketch_pattern_at('ring'))
        panel = panels[-1]
        manip = panel.session.manipulators
        self.start_drag(manager, 'sweep')
        start = manip.drag.world
        center = np.asarray(manip.drag.grip.origin)
        radial = start - center
        theta = math.radians(35.)
        destination = center + radial * math.cos(theta) + np.cross((0., 0., 1.), radial) * math.sin(theta)
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*destination, 1.)
        renderer.WorldToDisplay()
        self.move_pointer(manager, renderer.GetDisplayPoint()[:2])
        manager._finish_history_drag()
        self.assertAlmostEqual(panel.numbers[1].value(), 155., delta=1.)
        self.assertEqual(graph.features[1].parameters['patterns'][0]['angle'], 120.)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        angular = panel.findChild(QtWidgets.QComboBox, 'circularPatternAngularSpacing')
        angular.setCurrentIndex(angular.findData('full'))
        self.assertNotIn('sweep', manip.grips)
        self.assertIn('count', manip.grips)
        panel.apply_button.click()
        self.assertEqual(manager.history_edit_graph.features[1].parameters['patterns'][0]['angle'], 360)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.app.processEvents()

    def test_native_quantity_respects_formula_and_never_commits_until_apply(self):
        graph, sketch = circular_scene()
        owner, manager, panels = self.host(graph, sketch)
        self.assertTrue(owner.edit_sketch_pattern_at('ring'))
        panel = panels[-1]
        self.assertFalse(panel.session.manipulators.grips)  # both count and sweep are authored formulas
        panel.numbers[0].setValue(8)  # an explicit literal edit unlocks only quantity
        self.assertNotIn('sweep', panel.session.manipulators.grips)
        x, y = self.start_drag(manager, 'count')
        size = panel.session.manipulators.badges.scale()
        self.move_pointer(manager, (x + 29 * size, y))
        manager._finish_history_drag()
        self.assertEqual(panel.numbers[0].value(), 10)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.apply_button.click()
        state = manager.history_edit_graph.features[1].parameters['patterns'][0]
        self.assertEqual(state['count'], 10)
        self.assertEqual(state['angle'], 'sweep')
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].pattern_edges), 9)
        self.app.processEvents()
