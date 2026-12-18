import math
import sys
import unittest
from pathlib import Path

import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.constraints import Constraint, solve_constraints
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.scene_constraint_rules import ConstraintTarget, constraint_from_targets


def dispose_viewport_test_widget(widget):
    """Dispose a Qt test widget while its associated VTK scene is still live."""
    from PySide6 import QtCore
    from shiboken6 import isValid

    if isValid(widget):
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.DeferredDelete)


class SketchSceneConstraintsTest(unittest.TestCase):
    def viewport(self, sketch, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(560, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = manager.history_edit_graph = graph
        manager.history_edit_id = sketch.id
        manager.sketch_editing = True
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8
        plotter.show(auto_close=False)

        def hover(x, y):
            plotter.renderer.SetWorldPoint(x, y, 0., 1.)
            plotter.renderer.WorldToDisplay()
            px, py, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(px), round(py))
            manager._on_hover()

        return manager, hover

    def test_default_rectangle_has_four_pickable_corner_symbols_and_shared_closure(self):
        for kind in ('rectangle', 'center_rectangle'):
            with self.subTest(kind=kind):
                plane = Feature.create('Plane', 'datum_plane', {})
                sketch = Feature.create('Sketch', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
                manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
                manager.activate_straight_shape(kind)
                tool = manager.active_tool
                self.assertTrue(tool.place_sketch_point((1., 1., 0.)))
                self.assertTrue(tool.place_sketch_point((4., 3., 0.)))
                graph = manager.history_edit_graph
                definition = graph.features[1].parameters
                point_names = definition['entities'][0]['points']
                self.assertEqual(len(definition['points']), 4)
                self.assertEqual(point_names[0], point_names[-1])
                constraints = definition['constraints']
                self.assertEqual([item['kind'] for item in constraints].count('horizontal'), 2)
                self.assertEqual([item['kind'] for item in constraints].count('vertical'), 2)
                self.assertEqual(len(constraints), 4)
                before = graph.results[sketch.id].constraint_status.points
                self.assertEqual(len(manager.history_constraint_badges.labels), 4)
                for index, name in enumerate(point_names[:-1]):
                    point, _ = manager.history_constraint_labels[index]
                    np.testing.assert_allclose(point[:2], before[name])
                    actor = manager.history_constraint_badges.labels[index][0]
                    self.assertFalse(actor.IsA('vtkTextActor'))
                    bounds = manager.history_constraint_badges.bounds(index)
                    center = bounds.center()
                    self.assertEqual(manager.history_constraint_at((center.x(), center.y())), index)
                # The icons really render at their pickable tile positions.
                manager.plotter.set_background('white')
                manager.history_constraint_badges.style(index)
                manager.plotter.render()
                image = manager.plotter.screenshot()
                x, y, width, height = map(round, bounds.getRect())
                tile = image[image.shape[0] - y - height:image.shape[0] - y, x:x + width]
                self.assertGreater(np.count_nonzero(np.all(tile[:, :, :3] < 170, axis=2)), 3)
                self.assertGreater(np.median(tile[:, :, :3]), 210)

                restored = FeatureGraph.from_data(graph.to_data())
                self.assertEqual(restored.features[1].parameters['constraints'], constraints)
                for index in range(4):
                    manager.set_history_selection([('constraint', index)])
                    self.assertTrue(manager.delete_history_constraints())
                    solved = manager.history_edit_graph.results[sketch.id]
                    self.assertEqual(len(manager.history_constraint_badges.labels), 3)
                    self.assertEqual(len(solved.profiles), 1)
                    for name, point in before.items():
                        np.testing.assert_allclose(solved.constraint_status.points[name], point)
                    self.assertTrue(manager.undo_solid())
                    self.assertEqual(len(manager.history_constraint_badges.labels), 4)

    def test_closed_rectangle_alias_preserves_constraints_on_last_drawn_point(self):
        from types import SimpleNamespace
        from UI.model.sketch_capture import capture_sketch

        tool = SimpleNamespace(kind='rectangle', type='line',
                               points=[(0, 0, 0), (3, 0, 0), (3, 2, 0), (0, 2, 0), (0, 0, 0)])
        data = {'sketch_func': [tool], 'constraints': [
            Constraint('fixed', ('L1.P5',), (0, 0)),
            Constraint('coincident', ('L1.P1', 'L1.P5')),
        ]}
        definition = capture_sketch(data, (0, 0, 0), (1, 0, 0), (0, 1, 0))
        self.assertNotIn('L1.P5', definition['points'])
        self.assertEqual(definition['constraints'][0]['entities'], ['L1.P1'])
        self.assertFalse(any(item['kind'] == 'coincident' for item in definition['constraints']))

    def test_constraint_badges_mouse_selection_delete_and_draft_undo_redo(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-3, 0], 'b': [3, 2]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [
                {'kind': 'fixed', 'entities': ['a'], 'value': [-3, 0]},
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
            ],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, _ = self.viewport(sketch, graph)
        before = graph.to_data()
        plotter = manager.plotter
        interactor = plotter.iren.interactor
        badges = manager.history_constraint_badges

        def click(index):
            actor, _, _ = badges.labels[index]
            x, y = actor.GetPositionCoordinate().GetComputedDoubleDisplayValue(plotter.renderer)
            interactor.SetEventPosition(round(x + 4), round(y + 4))
            self.assertEqual(manager.history_constraint_at(), index)
            manager._on_click()

        click(0)
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])
        interactor.SetShiftKey(1)
        click(1)
        interactor.SetShiftKey(0)
        self.assertEqual(manager.history_selection_items, [('constraint', 0), ('constraint', 1)])
        self.assertIsNone(manager.history_drag_name)
        # Go through the public Qt shortcut, not just its callback.
        from tempfile import TemporaryDirectory
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.content import LayoutManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        canvas = QtWidgets.QWidget()
        canvas.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.addCleanup(canvas.close)
        layout = LayoutManager.__new__(LayoutManager)
        layout.plotter, layout.action_manager = canvas, manager
        layout.shortcuts, layout.shortcut_registry = [], {}
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        layout.settings = QtCore.QSettings(str(Path(folder.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        layout.register_constraint_delete_shortcut()
        canvas.show()
        canvas.activateWindow()
        canvas.setFocus()
        app.processEvents()
        QtTest.QTest.keyClick(canvas, QtCore.Qt.Key_Delete)
        app.processEvents()
        self.assertFalse(badges.labels)
        self.assertEqual(manager.history_selection_items, [])
        self.assertEqual(len(manager.history_edit_graph.features[-1].parameters['constraints']), 0)
        for name, point in graph.results[sketch.id].constraint_status.points.items():
            np.testing.assert_allclose(manager.history_edit_graph.results[sketch.id].constraint_status.points[name], point)
        self.assertEqual(graph.to_data(), before)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(set(badges.labels), {0, 1})
        self.assertTrue(manager.redo_solid())
        self.assertFalse(badges.labels)

    def test_fix_unfix_locks_curves_and_survives_save_reload(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-6, -2], 'b': [-2, 0], 'o': [3, 0],
                       's': [-4, 3], 'e': [-1, 3], 'm': [-2.5, 4.5]},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'circle', 'center': 'o', 'radius': 1.5},
                         {'type': 'arc', 'points': ['s', 'e', 'm']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, hover = self.viewport(sketch, graph)
        manager.start_sketch_constraint('fixed')
        for index in range(3):
            edge = next(item[2] for item in manager.history_segment_actors.values() if item[0] == index)
            x, y, _ = tuple(edge.position_at(.30))
            hover(x, y)
            self.assertTrue(manager.sketch_modifier.apply(), (index, manager.sketch_modifier.message))
            self.assertIn((index, 0), manager.history_fixed_curves)
        manager.stop_sketch_modifier()
        state = manager.history_edit_graph.results[sketch.id].constraint_status
        self.assertEqual(state.degrees_of_freedom, 0)
        self.assertAlmostEqual(state.radii['@circle:1'], 1.5)
        self.assertEqual(len(manager.history_constraint_badges.labels), 3)
        roundtrip = FeatureGraph.from_data(manager.history_edit_graph.to_data())
        self.assertEqual(roundtrip.results[sketch.id].constraint_status.degrees_of_freedom, 0)
        manager.start_sketch_constraint('fixed')
        hover(3, 1.5)
        self.assertTrue(manager.sketch_modifier.apply())
        self.assertNotIn((1, 0), manager.history_fixed_curves)
        manager.stop_sketch_modifier()
        self.assertEqual(manager.history_edit_graph.results[sketch.id].constraint_status.degrees_of_freedom, 3)
        self.assertTrue(manager.undo_solid())
        self.assertIn((1, 0), manager.history_fixed_curves)
        self.assertTrue(manager.redo_solid())
        self.assertNotIn((1, 0), manager.history_fixed_curves)

    def test_horizontal_vertical_picks_closest_axis_and_hover_delete_highlights_refs(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-6, -2], 'b': [-2, -1], 'c': [2, -2], 'd': [3, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}],
        }, plane.id)
        manager, hover = self.viewport(sketch, FeatureGraph([plane, sketch]))
        manager.start_sketch_constraint('horizontal_vertical')
        for x, y in ((-4, -1.5), (2.5, .5)):
            hover(x, y)
            self.assertTrue(manager.sketch_modifier.apply())
        manager.stop_sketch_modifier()
        bounds = manager.history_constraint_badges.bounds(1)
        manager.plotter.iren.interactor.SetEventPosition(round(bounds.center().x()), round(bounds.center().y()))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('constraint', 1))
        self.assertIsNotNone(manager.hover_actor)
        self.assertEqual(manager.history_selection_items, [])
        self.assertEqual([c['kind'] for c in manager.history_edit_graph.features[1].parameters['constraints']],
                         ['horizontal', 'vertical'])
        self.assertTrue(manager.delete_history_constraints())
        self.assertEqual(len(manager.history_constraint_badges.labels), 1)
        self.assertIsNone(manager.hover_actor)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.history_constraint_badges.labels), 2)

    def test_symmetry_mirrors_segments_and_circle_radii(self):
        points = {name: np.array(value, dtype=float) for name, value in {
            'a': [-4, 1], 'b': [-3, 5], 'c': [2, 4], 'd': [3, 1],
            'o': [-5, -2], 'p': [4, -3], 's': [0, -6], 'e': [0, 6],
        }.items()}
        axis = ConstraintTarget('line', ('s', 'e'))
        segments = [ConstraintTarget('line', ('a', 'b')), ConstraintTarget('line', ('c', 'd'))]
        circles = [ConstraintTarget('circle', ('o', 'r')), ConstraintTarget('circle', ('p', 'q'))]
        locked = [Constraint('fixed', (name,), points[name]) for name in ('s', 'e', 'a', 'b', 'o')]
        entries = [constraint_from_targets('symmetric', [*targets, axis], points)
                   for targets in (segments, circles)]
        self.assertEqual(entries[0]['entities'][1], ['d', 'c'])
        relations = [Constraint(entry['kind'], tuple(entry['entities'])) for entry in entries]
        constraints = [*locked, Constraint('radius', (('o', 'r'),), 2), *relations]
        solved = solve_constraints(points, {'r': 2, 'q': 1}, constraints)
        self.assertNotEqual(solved.status, 'conflict')
        for left, right in (('a', 'd'), ('b', 'c'), ('o', 'p')):
            np.testing.assert_allclose(solved.points[right], solved.points[left] * [-1, 1], atol=1e-7)
        self.assertAlmostEqual(solved.radii['q'], 2)

    def test_perpendicular_against_circle_and_arc_centers(self):
        points = {name: np.array(value, dtype=float) for name, value in {
            'a': [0, 0], 'b': [2, 1], 'c': [6, 0], 's': [3, 0], 'e': [9, 0], 'm': [6, 3],
        }.items()}
        line = ConstraintTarget('line', ('a', 'b'))
        circle = ConstraintTarget('circle', ('c', 'r'))
        arc = ConstraintTarget('arc', ('s', 'e', 'm'))
        for target in (circle, arc):
            entry = constraint_from_targets('perpendicular', [target, line], points)
            self.assertEqual(entry['kind'], 'perpendicular_round')
            locks = [Constraint('fixed', (name,), points[name]) for name in ('a', 'c', 's', 'e', 'm')]
            solved = solve_constraints(points, {'r': 3}, [*locks, Constraint(entry['kind'], entry['entities'])])
            self.assertNotEqual(solved.status, 'conflict')
            self.assertAlmostEqual(solved.points['b'][1], 0.)

    def test_concentric_ellipse_circle_shares_center_without_changing_radii(self):
        points = {'e': np.array([4., 1.]), 'c': np.array([-1., 2.])}
        ellipse = ConstraintTarget('ellipse', ('e',))
        circle = ConstraintTarget('circle', ('c', 'r'))
        entry = constraint_from_targets('concentric', [ellipse, circle], points)
        solved = solve_constraints(points, {'r': 3.}, [
            Constraint('fixed', ('e',), [4., 1.]), Constraint(entry['kind'], entry['entities']),
        ])
        self.assertNotEqual(solved.status, 'conflict')
        np.testing.assert_allclose(solved.points['c'], [4., 1.])
        self.assertAlmostEqual(solved.radii['r'], 3.)
        self.assertEqual(solved.movable_radii, frozenset({'r'}))

    def test_theme_change_recolors_live_sketch_curves_without_rebuilding_actors(self):
        import pyvista as pv

        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-5, -2], 'b': [-3, -2], 'c': [2, 0], 'd': [5, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}],
            'constraints': [{'kind': 'fixed', 'entities': [name], 'value': coord}
                            for name, coord in (('a', [-5, -2]), ('b', [-3, -2]))],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        graph = manager.history_edit_graph
        before = {i: actor for actor, (i, *_rest) in manager.history_segment_actors.items()}
        for canvas, expected in (('#efefef', ('#242424', '#155291')), ('#22242a', ('#d0dbe7', '#5597f3'))):
            manager.plotter.set_background(canvas)
            manager.refresh_sketch_curve_palette(render=False)
            self.assertIs(manager.history_edit_graph, graph)
            for i, actor in before.items():
                self.assertIn(actor, manager.history_segment_actors)
                np.testing.assert_allclose(actor.GetProperty().GetColor(), pv.Color(expected[i]).float_rgb)
            g = pv.Color(manager._history_curve_color(graph.results[sketch.id].tools[0], False, fixed=True)).float_rgb
            r = pv.Color(manager._linked_sketch_color()).float_rgb
            self.assertGreater(g[1], max(g[0], g[2]))
            self.assertGreater(min(r[0], r[2]), r[1])

    def test_find_underconstrained_includes_free_radius_but_not_solved_edges(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-5, -2], 'b': [-3, -2], 'o': [2, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'circle', 'center': 'o', 'radius': 1.5}],
            'constraints': [{'kind': 'fixed', 'entities': [name], 'value': p}
                            for name, p in {'a': [-5, -2], 'b': [-3, -2], 'o': [2, 0]}.items()],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        self.assertIn((0, 0), manager.history_solved_curves)
        self.assertIn((1, 0), manager.history_free_curves)
        self.assertTrue(manager.find_underconstrained_sketch_geometry())
        self.assertEqual(manager.history_selection_items, [('entity', 1)])
        self.assertEqual(manager.history_selected_segments, [(1, 0)])
        self.assertEqual(manager.history_edit_graph.results[sketch.id].constraint_status.degrees_of_freedom, 1)

    def test_dimension_context_toggles_role_and_keeps_current_value(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2}],
            'constraints': [{'kind': 'diameter', 'entities': [['o', '@circle:0']], 'value': 6}],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        self.assertTrue(manager.toggle_history_dimension_mode(0))
        candidate = manager.history_edit_graph
        self.assertTrue(candidate.features[1].parameters['constraints'][0]['driven'])
        self.assertAlmostEqual(candidate.results[sketch.id].constraint_status.radii['@circle:0'], 3.)
        self.assertTrue(manager.toggle_history_dimension_mode(0))
        self.assertNotIn('driven', manager.history_edit_graph.features[1].parameters['constraints'][0])
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.history_edit_graph.features[1].parameters['constraints'][0]['driven'])

    def test_coincident_origin_is_selectable_and_removable_without_moving_center(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [3, 2]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.}],
        }, plane.id)
        manager, hover = self.viewport(sketch, FeatureGraph([plane, sketch]))
        manager.start_sketch_constraint('coincident')
        hover(3, 2)
        manager._on_click()
        hover(0, 0)
        self.assertTrue(manager.sketch_modifier.apply())
        self.assertEqual(manager.history_point_coincidences('o'), [0])
        manager.stop_sketch_modifier()
        self.assertTrue(manager.delete_history_constraints(manager.history_point_coincidences('o')))
        np.testing.assert_allclose(manager.history_edit_graph.results[sketch.id].constraint_status.points['o'],
                                   [0, 0], atol=1e-8)

    def test_ctrl_line_places_without_inference_or_implicit_coincidence(self):
        from UI.model.tools.Line import Line

        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 0]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        manager.snap_to_grid = True
        draft = manager.get_current_sketch_data()
        line = Line(manager.plotter, draft, manager)
        draft['sketch_func'].append(line)
        line.create_line()
        interactor = manager.plotter.iren.interactor
        self.addCleanup(interactor.SetControlKey, 0)
        interactor.SetControlKey(1)
        self.assertTrue(line.place_sketch_point([2., 0., 0.]))
        expected = np.array([4.01, .02, 0.])
        no_inference = line.placement(expected, line.numeric_input())
        self.assertIsNone(no_inference.kind)
        np.testing.assert_allclose(no_inference.point, expected)
        interactor.SetControlKey(0)
        self.assertEqual(line.placement(expected, line.numeric_input()).kind, 'horizontal')
        interactor.SetControlKey(1)
        self.assertTrue(line.place_sketch_point(expected))
        interactor.SetControlKey(0)
        line.stop_drawing()
        merged = manager.merged_history_graph()
        self.assertFalse(merged.features[1].parameters.get('constraints'))
        self.assertEqual(line.free_placements, {0, 1})

    def test_window_selector_uses_the_badge_screen_bounds_not_its_world_anchor(self):
        from UI.model.selection_window import SelectionWindow, LassoWindow

        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-3, 0], 'b': [3, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]}],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        manager.scene_filters = {'constraint'}
        bounds = manager.history_constraint_badges.bounds(0).adjusted(-3, -3, 3, 3)
        corners = [(p.x(), p.y()) for p in (bounds.topLeft(), bounds.topRight(),
                                           bounds.bottomRight(), bounds.bottomLeft())]
        for window in (SelectionWindow(manager.plotter.renderer, corners[0], corners[2], False),
                       LassoWindow(manager.plotter.renderer, corners, crossing=False)):
            manager._select_history_rectangle(window, False)
            self.assertEqual(manager.history_selection_items, [('constraint', 0)])

    def test_dimension_click_can_remove_it_with_labels_and_undo(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2}],
            'constraints': [{'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'value': 4, 'placement': [5, -4]}],
        }, plane.id)
        manager, _ = self.viewport(sketch, FeatureGraph([plane, sketch]))
        plotter = manager.plotter
        renderer = plotter.renderer
        point, _ = manager.history_dimension_labels[0]
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])
        self.assertEqual(manager.history_dimension_lines[0].GetProperty().GetLineWidth(), 3.)
        self.assertTrue(manager.delete_history_constraints())
        self.assertFalse(manager.history_dimension_labels)
        self.assertTrue(manager.undo_solid())
        self.assertIn(0, manager.history_dimension_labels)

    def test_deleting_a_reference_dimension_used_downstream_does_not_change_the_draft(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2}],
            'constraints': [{'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'driven': True, 'parameter_name': 'diam', 'placement': [5, -4]}],
        }, plane.id)
        key, = FeatureGraph([plane, sketch]).results[sketch.id].profile_keys
        extrude = Feature.create('Extrude', 'extrude', {'distance': 'diam', 'profile_key': key}, sketch.id)
        graph = FeatureGraph([plane, sketch, extrude])
        manager, _ = self.viewport(sketch, graph)
        before = graph.to_data()
        self.assertFalse(manager.delete_history_constraints([0]))
        self.assertIs(manager.history_edit_graph, graph)
        self.assertEqual(graph.to_data(), before)
        self.assertIn(0, manager.history_dimension_labels)

    def test_palette_visibility_preserves_solves_and_independent_annotations(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0], 'a': [-6, 3], 'b': [6, 3]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2},
                         {'type': 'line', 'points': ['a', 'b'], 'construction': True}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]},
                            {'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'value': 4, 'placement': [5, -4]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, _ = self.viewport(sketch, graph)
        before = graph.to_data()
        manager.set_sketch_display('construction', False)
        self.assertEqual({index: bool(actor.GetVisibility()) for actor, index in manager.history_entity_actors.items()},
                         {0: True, 1: False})
        manager.set_sketch_display('constraints', False)
        self.assertFalse(manager.history_constraint_labels)
        self.assertIn(1, manager.history_dimension_labels)
        manager.set_sketch_display('dimensions', False)
        self.assertFalse(manager.history_dimension_labels)
        manager.set_sketch_display('constraints', True)
        self.assertIn(0, manager.history_constraint_labels)
        self.assertFalse(manager.history_dimension_labels)
        manager.set_sketch_display('construction', True)
        self.assertTrue(all(actor.GetVisibility() for actor in manager.history_entity_actors))
        self.assertIs(manager.history_edit_graph, graph)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(len(graph.results[sketch.id].profiles), 1)

    def test_tangency_preview_and_dimension_edit_rebuild_dependent_operations(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0], 'a': [-6, 3], 'b': [6, 3]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2},
                         {'type': 'line', 'points': ['a', 'b'], 'construction': True}],
            'constraints': [{'kind': 'fixed', 'entities': ['o'], 'value': [0, 0]},
                            {'kind': 'horizontal', 'entities': [['a', 'b']]},
                            {'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'value': 4, 'placement': [5, -4]}],
        }, plane.id)
        key, = FeatureGraph([plane, sketch]).results[sketch.id].profile_keys
        extrude = Feature.create('Extrude', 'extrude', {'distance': 3, 'profile_key': key}, sketch.id)
        scale = Feature.create('Scale', 'scale', {'factor': 2}, extrude.id)
        initial = FeatureGraph([plane, sketch, extrude, scale])
        manager, hover = self.viewport(sketch, initial)

        hover(-4, 3)
        manager._on_click()
        interactor = manager.plotter.iren.interactor
        interactor.SetControlKey(1)
        hover(0, -2)
        manager._on_click()
        interactor.SetControlKey(0)

        def preview_tangent():
            manager.start_sketch_constraint('tangent')
            session = manager.sketch_modifier
            self.assertTrue(session.has_complete_selection())
            self.assertIsNotNone(session.candidate)
            self.assertGreaterEqual(len(session.preview), 3)
            self.assertAlmostEqual(session.candidate.results[sketch.id].constraint_status.points['a'][1], 2, places=6)
            self.assertEqual(len(manager.history_edit_graph.features[1].parameters['constraints']), 3)
            return session

        session = preview_tangent()
        manager.stop_sketch_modifier()
        self.assertEqual(session.preview, [])
        preview_tangent()
        hover(5, 5)
        manager._on_click()
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][-1]['kind'], 'tangent_line_circle')
        manager.stop_sketch_modifier()
        manager.start_sketch_dimension('auto', lambda dimension, preview: preview('8'))
        anchor, _ = manager.history_dimension_labels[2]
        hover(*anchor[:2])
        manager._on_click()
        manager.finish_history_sketch()
        rebuilt = FeatureGraph.from_data(manager.parametric_graph.to_data())
        state = rebuilt.results[sketch.id].constraint_status
        self.assertAlmostEqual(state.radii['@circle:0'], 4)
        self.assertAlmostEqual(state.points['a'][1], 4)
        self.assertAlmostEqual(state.points['b'][1], 4)
        self.assertEqual(rebuilt.results[sketch.id].profile_keys, (key,))
        self.assertEqual(rebuilt.features[1].parameters['constraints'][-1],
                         {'kind': 'tangent_line_circle', 'entities': [['a', 'b'], ['o', '@circle:0']]})
        self.assertAlmostEqual(rebuilt.results[extrude.id].volume, 48 * math.pi)
        self.assertAlmostEqual(rebuilt.results[scale.id].volume, 384 * math.pi)
        self.assertAlmostEqual(initial.results[extrude.id].volume, 12 * math.pi)

    def test_diameter_edit_keeps_tangent_and_coincident_neighbours_in_place(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [8, 5], 'a': [2, 7], 'b': [14, 7], 'j': [14.6, 7], 'tip': [14, 13]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2},
                         {'type': 'line', 'points': ['a', 'b'], 'construction': True},
                         {'type': 'line', 'points': ['j', 'tip'], 'construction': True}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]},
                            {'kind': 'tangent_line_circle', 'entities': [['a', 'b'], ['o', '@circle:0']]},
                            {'kind': 'coincident', 'entities': ['b', 'j']},
                            {'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'value': 4, 'placement': [11, 2]}],
        }, plane.id)
        key, = FeatureGraph([plane, sketch]).results[sketch.id].profile_keys
        extrude = Feature.create('Extrude', 'extrude', {'distance': 3, 'profile_key': key}, sketch.id)
        scale = Feature.create('Scale', 'scale', {'factor': 2}, extrude.id)
        initial = FeatureGraph([plane, sketch, extrude, scale])
        before = initial.results[sketch.id].constraint_status.points
        manager, hover = self.viewport(sketch, initial)

        def check(graph):
            state = graph.results[sketch.id].constraint_status
            for name in ('a', 'b', 'j', 'tip'):
                np.testing.assert_allclose(state.points[name], before[name], rtol=0, atol=1e-9)
            np.testing.assert_allclose(state.points['b'], state.points['j'], rtol=0, atol=1e-8)
            self.assertAlmostEqual(state.radii['@circle:0'], 4)
            self.assertAlmostEqual(state.points['a'][1] - state.points['o'][1], 4)
            self.assertAlmostEqual(graph.results[extrude.id].volume, 48 * math.pi)
            self.assertAlmostEqual(graph.results[scale.id].volume, 384 * math.pi)

        previews = []

        def edit(_dimension, preview):
            candidate = preview('8')
            check(candidate)
            previews.append(candidate)
            self.assertIs(manager.history_edit_graph, editing)
            return candidate if len(previews) > 1 else None

        manager.start_sketch_dimension('auto', edit)
        editing = manager.history_edit_graph
        for _ in range(2):
            anchor, _ = manager.history_dimension_labels[3]
            hover(*anchor[:2])
            manager._on_click()
        self.assertEqual(len(previews), 2)
        manager.finish_history_sketch()
        rebuilt = FeatureGraph.from_data(manager.parametric_graph.to_data())
        check(rebuilt)
        self.assertEqual(rebuilt.features[1].parameters['constraints'][:3], sketch.parameters['constraints'][:3])
        self.assertEqual(rebuilt.results[sketch.id].profile_keys, (key,))

    def test_conflicting_point_selection_preserves_graph_and_fix_can_be_removed(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-3, 0], 'b': [3, 2]},
            'entities': [{'type': 'line', 'points': ['a', 'b'], 'construction': True}],
            'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [-3, 0]},
                            {'kind': 'fixed', 'entities': ['b'], 'value': [3, 2]}],
        }, plane.id)
        manager, hover = self.viewport(sketch, FeatureGraph([plane, sketch]))
        messages = []
        manager.status_callback = messages.append
        manager.set_history_selection([('point', 'a'), ('point', 'b')])
        manager.start_sketch_constraint('coincident')
        current = manager.history_edit_graph
        self.assertIn('conflict', messages[-1])
        self.assertIsNone(manager.sketch_modifier.candidate)
        manager._on_click()
        self.assertIs(manager.history_edit_graph, current)
        manager.stop_sketch_modifier()
        manager.set_history_selection([('point', 'b')])
        manager.start_sketch_constraint('fixed')
        self.assertIn('Unfix point preview', messages[-1])
        manager._on_click()
        self.assertEqual(len(manager.history_edit_graph.features[1].parameters['constraints']), 1)
        manager.stop_sketch_modifier()
        manager.start_sketch_constraint('horizontal')
        hover(-3, 0)
        manager._on_click()
        hover(3, 2)
        self.assertIsNotNone(manager.sketch_modifier.candidate)
        manager._on_click()
        state = manager.history_edit_graph.results[sketch.id].constraint_status
        self.assertAlmostEqual(state.points['b'][1], 0, places=6)

    def test_curvature_picks_spline_endpoint_and_circle_contact(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0], 'a': [0, 2], 'b': [1, 2], 'c': [2, 1.25], 'd': [4, 1]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2},
                         {'type': 'spline', 'points': ['a', 'b', 'c', 'd'], 'construction': True}],
        }, plane.id)
        manager, hover = self.viewport(sketch, FeatureGraph([plane, sketch]))
        edge = next(edge for index, _, edge, _ in manager.history_segment_actors.values() if index == 1)
        hover(*tuple(edge.position_at(.78))[:2])
        manager._on_click()
        interactor = manager.plotter.iren.interactor
        interactor.SetControlKey(1)
        hover(0, -2)
        manager._on_click()
        interactor.SetControlKey(0)
        manager.start_sketch_constraint('curvature')
        self.assertTrue(manager.sketch_modifier.has_complete_selection(), manager.history_selection_items)
        self.assertIsNotNone(manager.sketch_modifier.candidate)
        hover(0, 2)
        self.assertIsNotNone(manager.sketch_modifier.candidate)
        manager._on_click()
        entry, = manager.history_edit_graph.features[1].parameters['constraints']
        self.assertEqual(entry['kind'], 'curvature_spline_circle')
        self.assertEqual(entry['entities'], [['a', 'b', 'c', 'd'], 'a', ['o', '@circle:0']])
        self.assertAlmostEqual(entry['value'], 90, delta=2)
        state = manager.history_edit_graph.results[sketch.id].constraint_status
        angle = math.radians(entry['value'])
        contact = state.points['o'] + state.radii['@circle:0'] * np.array([math.cos(angle), math.sin(angle)])
        np.testing.assert_allclose(state.points['a'], contact, atol=1e-6)

    def test_coincidence_with_arc_is_bounded_by_the_arc_endpoints(self):
        points = {'a': [-2, 0], 'b': [2, 0], 'm': [0, 2], 'p': [0, 3]}
        fixed_arc = [Constraint('fixed', (name,), points[name]) for name in ('a', 'b', 'm')]
        on_arc = Constraint('point_on_arc', ('p', ('a', 'b', 'm')))
        solved = solve_constraints(points, {}, [*fixed_arc, on_arc])
        np.testing.assert_allclose(solved.points['p'], [0, 2], atol=1e-6)
        opposite_side = Constraint('fixed', ('p',), [0, -2])
        self.assertEqual(solve_constraints(points, {}, [*fixed_arc, on_arc, opposite_side]).status, 'conflict')

    def test_curve_rules_encode_contact_and_normalize_selection_order(self):
        circle = ConstraintTarget('circle', ('o', '@circle:2'), angle=90)
        line = ConstraintTarget('line', ('a', 'b'))
        arc = ConstraintTarget('arc', ('e', 'f', 'm'), endpoint='f')
        spline = ConstraintTarget('spline', ('@nurbs', 3), endpoint='s')
        point = ConstraintTarget('point', ('p',))
        cases = [
            ('midpoint', [line, point], 'midpoint', ['p', ['a', 'b']]),
            ('coincident', [circle, point], 'point_on_circle', ['p', ['o', '@circle:2']]),
            ('coincident', [point, arc], 'point_on_arc', ['p', ['e', 'f', 'm']]),
            ('equal', [circle, arc], 'equal_radius_arc_circle', [['e', 'f', 'm'], ['o', '@circle:2']]),
            ('tangent', [arc, line], 'tangent_line_arc', [['a', 'b'], ['e', 'f', 'm'], 'f']),
            ('curvature', [arc, spline], 'curvature_spline_arc', [['@nurbs', 3], 's', ['e', 'f', 'm'], 'f']),
            ('tangent', [circle, spline], 'tangent_spline_circle', [['@nurbs', 3], 's', ['o', '@circle:2']]),
        ]
        for mode, targets, kind, entities in cases:
            with self.subTest(kind=kind):
                entry = constraint_from_targets(mode, targets, {})
                self.assertEqual((entry['kind'], entry['entities']), (kind, entities))
        self.assertEqual(entry['value'], 90)
        self.assertEqual(constraint_from_targets('fixed', [point], {'p': np.array([2, 1])})['value'], [2, 1])
