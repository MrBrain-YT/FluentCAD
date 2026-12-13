import math
import sys
import unittest
from pathlib import Path

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_mirror import reflect_sketch
from UI.model.sketch_projection_curves import sketch_curve_name


class SketchMirrorTest(unittest.TestCase):
    def test_viewport_mirror_rebuilds_reflected_profile_and_solid(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [5, 0], 'a': ['axis', -8], 'b': ['axis', 8], 'p': [6, 4],
                       'u': [2, 2], 'v': [8, 2], 'w': [8, 3]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 'radius'},
                         {'type': 'line', 'points': ['a', 'b'], 'construction': True},
                         {'type': 'line', 'points': ['u', 'v', 'w'], 'construction': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'radius': 2, 'axis': 0})
        plotter = pv.Plotter(off_screen=True, window_size=(620, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph = manager.parametric_graph = graph
        manager.history_edit_id = sketch.id
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_editing = True
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.camera.focal_point = (0, 0, 0)
        camera = plotter.camera
        camera.position = (0, 0, camera.position[2])
        plotter.enable_parallel_projection()
        camera.parallel_scale = 10
        plotter.show(auto_close=False)

        def pixel(x, y):
            plotter.renderer.SetWorldPoint(x, y, 0., 1.)
            plotter.renderer.WorldToDisplay()
            return tuple(round(value) for value in plotter.renderer.GetDisplayPoint()[:2])

        def hover(x, y):
            plotter.iren.interactor.SetEventPosition(*pixel(x, y))
            manager._on_hover()

        manager.select_scene_rectangle(pixel(7.25, 4.5), pixel(5.35, .35), crossing=True)
        manager.start_sketch_mirror()
        session = manager.sketch_modifier
        unmodified = manager.history_edit_graph
        entities = unmodified.results[sketch.id].entities
        self.assertEqual(set(session.selected), {('curve', sketch_curve_name(entities[i], segment))
                                                 for i, segment in ((0, 0), (2, 0), (2, 1))} | {('point', 'p')})
        self.assertTrue(session.preview)
        self.assertTrue(session.confirm())
        self.assertFalse(manager.scene_selection_enabled())
        hover(5, 2)
        manager._on_click()
        self.assertIsNone(session.axis)
        hover(0, 0)
        self.assertEqual(len(session.preview), 9)
        manager._on_click()
        self.assertIs(manager.history_edit_graph, unmodified)
        self.assertIsNotNone(session.axis)
        self.assertTrue(session.confirm())
        manager.finish_history_sketch()
        committed = manager.parametric_graph
        mirrored = committed.results[sketch.id]
        self.assertEqual(len(mirrored.mirror_edges), 3)
        self.assertEqual(len(mirrored.mirror_construction_edges), 2)
        self.assertEqual(len(mirrored.mirror_points), 1)
        np.testing.assert_allclose(tuple(mirrored.mirror_points[0][1]), (-6, 4, 0))
        index = next(i for i, face in enumerate(mirrored.profiles) if face.center().X < 0)
        key = mirrored.profile_keys[index]
        self.assertIsNotNone(key)
        extrusion = Feature.create('Extrude', 'extrude', {'distance': 3, 'profile_key': key}, sketch.id)
        saved = FeatureGraph([*committed.features, extrusion], committed.parameters)
        reopened = FeatureGraph.from_data(saved.to_data())
        reopened.set_parameters({'radius': 3, 'axis': 1})
        after = reopened.results[sketch.id]
        self.assertEqual(after.mirror_edges[0][0], mirrored.mirror_edges[0][0])
        self.assertIn(key, after.profile_keys)
        np.testing.assert_allclose(tuple(after.mirror_points[0][1]), (-4, 4, 0))
        self.assertAlmostEqual(reopened.results[extrusion.id].volume, 27 * math.pi)
        self.assertAlmostEqual(reopened.results[extrusion.id].center().X, -3)
        self.assertAlmostEqual(saved.results[extrusion.id].volume, 12 * math.pi)

    def test_context_axis_preview_cancel_undo_and_dependency_guard(self):
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.sketch_tool_settings import SketchToolSettings
        from UI.model.sketch_links import make_sketch_link
        from UI.model.sketch_mirror import edit_sketch_mirror_axis, sketch_mirror_owner
        from UI.model.sketch_projection_curves import projectable_sketch_curves
        from test_sketch_offset_edit import host_offset_editor
        import test_sketch_scene_constraints as viewport_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        circle = {'type': 'circle', 'center': 'o', 'radius': .6}
        axes = [{'type': 'line', 'points': [a, b], 'construction': True}
                for a, b in (('a', 'b'), ('c', 'd'), ('e', 'f'))]
        names = [sketch_curve_name(axis, 0) for axis in axes]
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [4, 0], 'a': [0, -4], 'b': [0, 4], 'c': [1, -3],
                       'd': [1, 3], 'e': [4, -4], 'f': [4, 4]},
            'entities': [circle, *axes],
            'mirrors': [{'id': 'example', 'axis': names[0], 'curves': [sketch_curve_name(circle, 0)]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        source = graph.results[sketch.id]
        name, edge = source.mirror_edges[0]
        self.assertEqual(sketch_mirror_owner(name, source, graph, sketch.id), 'example')
        self.assertIsNone(sketch_mirror_owner('mirror:example:edge:99', source, graph, sketch.id))
        self.assertIs(edit_sketch_mirror_axis(graph, sketch.id, 'example', names[0]), graph)
        before = graph.to_data()
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.report_status = manager.status_callback
        owner.sketch_tools = SketchToolSettings(owner)
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)

        def open_and_repick():
            point = edge.position_at(.25)
            hover(*tuple(point)[:2])
            self.assertEqual(manager.select_context_sketch_geometry(), ('mirror', 'example'))
            menu = QtWidgets.QMenu()
            owner.add_sketch_context_items(menu)
            self.assertEqual(menu.actions()[0].text(), 'Edit Sketch Mirror…')
            menu.actions()[0].trigger()
            panel = panels[-1]
            self.assertTrue(all(not actor.GetVisibility() for actor in panel.session.hidden_copies))
            change = next(button for button in panel.findChildren(QtWidgets.QPushButton)
                          if button.text() == 'Change Mirror Axis')
            change.click()
            hover(1., -1.)
            manager._on_click()
            self.assertEqual(panel.session.axis, names[1])
            self.assertTrue(panel.session.preview)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            return panel

        open_and_repick().done_button.click()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        open_and_repick().apply_button.click()
        edited = manager.history_edit_graph
        self.assertEqual(edited.features[1].parameters['mirrors'][0]['axis'], names[1])
        new_name, new_edge = edited.results[sketch.id].mirror_edges[0]
        self.assertEqual(new_name, name)
        self.assertAlmostEqual(new_edge.arc_center.X, -2.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), edited.to_data())
        index = [key for key, _ in projectable_sketch_curves(source)].index(f'derived:{name}')
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, index, None, source.plane)
        downstream = Feature.create('Projected', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        linked = FeatureGraph([plane, sketch, downstream], previous=graph)
        with self.assertRaisesRegex(ValueError, 'dependent feature|projected link'):
            edit_sketch_mirror_axis(linked, sketch.id, 'example', names[2])
        self.assertFalse(linked.link_issues)
        app.processEvents()

    def test_reflected_half_outline_closes_and_rebuilds_as_one_profile(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        outline = {'type': 'line', 'points': ['a', 'b', 'c', 'd']}
        axis = {'type': 'line', 'points': ['a', 'd'], 'construction': True}
        guide = {'type': 'line', 'points': ['u', 'v'], 'construction': True}
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, -2], 'b': ['width', -2], 'c': ['width', 2], 'd': [0, 2],
                       'u': [1, -1], 'v': ['width + 1', 1]},
            'entities': [outline, axis, guide],
            'mirrors': [{'id': 'half', 'axis': sketch_curve_name(axis, 0),
                         'curves': [*(sketch_curve_name(outline, i) for i in range(3)), sketch_curve_name(guide, 0)]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'width': 4})
        original = graph.results[sketch.id]
        key, = original.profile_keys
        self.assertIsNotNone(key)
        self.assertAlmostEqual(original.profiles[0].area, 32)
        self.assertEqual(original.mirror_construction_edges, {'mirror:half:edge:3'})
        extrusion = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph([plane, sketch, extrusion], graph.parameters)
        graph.set_parameters({'width': 6})
        self.assertEqual(graph.results[sketch.id].profile_keys, (key,))
        self.assertAlmostEqual(graph.results[extrusion.id].volume, 96)
        broken = graph.features[1].parameters
        broken['mirrors'][0]['axis'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'mirror axis is missing'):
            graph.edit(sketch.id, parameters=broken)
        self.assertAlmostEqual(graph.results[extrusion.id].volume, 96)

    def test_tilted_plane_reflects_curve_exactly_and_skips_invariant_sources(self):
        plane = cad.Plane((3, 4, 5), x_dir=(1, 0, 0), z_dir=(0, 1, 1))
        axis = plane.from_local_coords(cad.Edge.make_line((1, -6), (1, 6)))
        spline = plane.from_local_coords(cad.Edge.make_bezier((3, 0), (4, 1), (5, 2), (6, 0)))
        invariant = plane.from_local_coords(cad.Edge.make_ellipse(4, 3, cad.Plane((1, 0, 0))))
        point = plane.from_local_coords((1, 2, 0))
        result = reflect_sketch(plane, axis, [(spline, False), (invariant, True)], [point], 'test')
        self.assertEqual(len(result.edges), 1)
        self.assertFalse(result.points)
        mirrored = result.edges[0][1]
        self.assertEqual(mirrored.geom_type, cad.GeomType.BEZIER)
        for t in (0., .23, .72, 1.):
            u, v, _ = tuple(plane.to_local_coords(spline.position_at(t)))
            expected = plane.from_local_coords((2 - u, v, 0))
            self.assertLess(cad.Vertex(*tuple(expected)).distance_to(mirrored), 1e-6)
