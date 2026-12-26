"""Extended datum display uses exact visible polygons with stable model identity."""
from unittest import TestCase

import numpy as np
import pyvista as pv
import vtk

from test_extended_datum_label_anchor import TILTED, display, extended_plane, perspective
from UI.model.ActionManager import ActionManager
from UI.model.construction_display import _ordered_boundary, extended_datum_frame, extended_datum_points
from UI.model.viewport_actor_mirror import ViewportActorMirror


class ExtendedDatumExactPolygonTest(TestCase):
    def assert_visible_polygon(self, renderer, actor, frame):
        mesh = pv.wrap(actor.GetMapper().GetInput())
        self.assertEqual(mesh.GetNumberOfPolys(), 1)
        self.assertIn(mesh.n_points, (3, 4, 5, 6))
        self.assertEqual(mesh.faces[0], mesh.n_points)
        self.assertEqual(set(mesh.faces[1:]), set(range(mesh.n_points)))
        normal = np.cross(frame.along, frame.across)
        np.testing.assert_allclose((mesh.points - frame.origin) @ normal, 0., atol=1e-8)
        screen = np.asarray([display(renderer, p) for p in mesh.points])
        left, bottom, right, top = renderer.GetViewport()
        width, height = renderer.GetRenderWindow().GetSize()
        # WorldToDisplay uses the fractional viewport boundaries, unlike
        # the integer extent returned by GetOrigin/GetSize.
        self.assertTrue(np.all(screen >= np.asarray((left * width, bottom * height, 0.)) - 1.e-6))
        self.assertTrue(np.all(screen <= np.asarray((right * width, top * height, 1.)) + 1.e-6))
        return mesh

    def test_primary_extended_actor_uses_exact_polygon_and_preserves_cell_pick_when_count_changes(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        feature = extended_plane(manager)
        plotter.show(auto_close=False)
        camera = perspective(plotter.renderer)
        renderer, label, actor = manager.datum_plane_labels.entries[feature.id]
        frame = extended_datum_frame(actor)
        graph, result = manager.parametric_graph, manager.parametric_graph.results[feature.id]
        baseline = graph.to_data()
        self.assertTrue(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        plotter.render()
        mapper = actor.GetMapper()
        address = mapper.GetInput().GetAddressAsString('')
        rectangular = extended_datum_points(renderer, frame)
        outside = [display(renderer, point) for point in rectangular]
        self.assertTrue(any(x < -1.e-6 or y < -1.e-6 or x > 600. + 1.e-6 or y > 440. + 1.e-6 or z > 1. + 1.e-6
                            for x, y, z in outside))
        first = self.assert_visible_polygon(renderer, actor, frame).n_points
        picker = vtk.vtkCellPicker()
        picker.PickFromListOn()
        picker.AddPickList(actor)
        observed = {first}
        for far in (45., 65., 80., 95., 110., 130., 150.):
            camera.SetClippingRange(2., far)
            plotter.render()
            mesh = pv.wrap(actor.GetMapper().GetInput())
            if not mesh.n_points:
                continue
            self.assert_visible_polygon(renderer, actor, frame)
            observed.add(mesh.n_points)
            u, v, _ = display(renderer, mesh.points.mean(axis=0))
            self.assertTrue(picker.Pick(u, v, 0., renderer))
            self.assertIs(picker.GetActor(), actor)
            self.assertAlmostEqual(float(np.dot(np.asarray(picker.GetPickPosition()) - frame.origin,
                                                 np.cross(frame.along, frame.across))), 0., places=6)
        self.assertGreaterEqual(len(observed), 2)
        camera.SetClippingRange(2., 12.)
        plotter.render()
        self.assertEqual(pv.wrap(actor.GetMapper().GetInput()).n_cells, 0)
        self.assertFalse(label.GetVisibility())
        self.assertTrue(actor.GetVisibility())
        camera.SetClippingRange(2., 125.)
        plotter.render()
        self.assert_visible_polygon(renderer, actor, frame)
        self.assertTrue(label.GetVisibility())
        self.assertIs(actor.GetMapper(), mapper)
        self.assertEqual(mapper.GetInput().GetAddressAsString(''), address)
        self.assertIs(manager.parametric_graph.results[feature.id], result)
        self.assertEqual(graph.to_data(), baseline)

    def test_secondary_extended_actor_has_independent_exact_cell_and_stable_source(self):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        feature = extended_plane(manager)
        renderer = vtk.vtkRenderer()
        renderer.SetViewport(.52, .12, .98, .93)
        plotter.ren_win.AddRenderer(renderer)
        self.addCleanup(plotter.ren_win.RemoveRenderer, renderer)
        mirror = ViewportActorMirror(renderer)
        self.addCleanup(mirror.clear)
        plotter.show(auto_close=False)
        primary_camera = perspective(plotter.renderer)
        secondary_camera = perspective(renderer)
        secondary_camera.SetPosition(10., -15., 75.)
        secondary_camera.SetClippingRange(2., 115.)
        key = manager.datum_actor_name(feature.id)
        source = plotter.actors[key]
        mirror.sync({key: source})
        copy = mirror.actor(key)
        plotter.render()
        source_mesh = self.assert_visible_polygon(plotter.renderer, source, extended_datum_frame(source))
        copy_mesh = self.assert_visible_polygon(renderer, copy, extended_datum_frame(copy))
        self.assertIsNot(source.GetMapper(), copy.GetMapper())
        self.assertIsNot(source_mesh, copy_mesh)
        expected_source = source_mesh.points.copy()
        old_copy = copy_mesh.points.copy()
        source_pose = primary_camera.GetPosition(), primary_camera.GetClippingRange()
        secondary_camera.SetClippingRange(2., 93.)
        plotter.render()
        self.assert_visible_polygon(renderer, copy, extended_datum_frame(copy))
        self.assertFalse(np.array_equal(copy_mesh.points, old_copy))
        np.testing.assert_array_equal(source_mesh.points, expected_source)
        self.assertEqual((primary_camera.GetPosition(), primary_camera.GetClippingRange()), source_pose)
        self.assertIs(mirror.actor(key), copy)
        uv = tuple(round(float(value)) for value in display(renderer, copy_mesh.points.mean(axis=0))[:2])
        hit = mirror.pick(uv)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.name, key)
        preserved = copy_mesh.points.copy()
        primary_camera.SetClippingRange(2., 12.)
        plotter.render()
        mirror.sync({key: source})
        self.assertEqual(source_mesh.n_cells, 0)
        self.assertTrue(source.GetVisibility())
        self.assertIs(mirror.actor(key), copy)
        np.testing.assert_array_equal(copy_mesh.points, preserved)
        self.assertEqual(mirror.pick(uv).name, key)

    def test_convex_boundary_is_unique_and_has_no_collinear_or_zero_area_face(self):
        uv = [[0., 0.], [1., 0.], [.5, 0.], [0., 1.], [0., 0.]]
        np.testing.assert_array_equal(_ordered_boundary(uv), [[0., 0.], [1., 0.], [0., 1.]])
        self.assertIsNone(_ordered_boundary([[0., 0.], [1., 0.], [2., 0.]]))
