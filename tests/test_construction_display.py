"""Construction resize changes real per-view display/picking, not modelling."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import numpy as np
import pyvista as pv
import vtk

from UI.model.ActionManager import ActionManager
from UI.model.construction_display import ExtentFrame, extended_datum_frame, extended_datum_points
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.viewport_actor_mirror import ViewportActorMirror


def look(renderer, position, focus=(0., 0., 0.), *, scale=30., parallel=True):
    camera = renderer.GetActiveCamera()
    camera.SetPosition(*position)
    camera.SetFocalPoint(*focus)
    camera.SetViewUp(0., 1., 0.)
    camera.SetClippingRange(1., 400.)
    camera.SetParallelProjection(parallel)
    camera.SetParallelScale(scale)
    camera.SetViewAngle(45.)
    if hasattr(renderer, 'camera_set'):
        renderer.camera_set = True
    return camera


def display(renderer, point):
    renderer.SetWorldPoint(*point, 1.)
    renderer.WorldToDisplay()
    return np.asarray(renderer.GetDisplayPoint())


class ConstructionDisplayTest(unittest.TestCase):
    def viewport(self, size=(640, 480)):
        plotter = pv.Plotter(off_screen=True, window_size=size)
        self.addCleanup(plotter.close)
        look(plotter.renderer, (0., 0., 100.))
        plotter.show(auto_close=False)
        return plotter

    def test_exact_plane_and_axis_fill_orthographic_view_and_follow_pan_zoom(self):
        plotter = self.viewport()
        renderer, camera = plotter.renderer, plotter.camera
        plane = ExtentFrame((0., 0., 0.), (1., 0., 0.), (0., 1., 0.))
        axis = ExtentFrame((0., 0., 0.), (1., 0., 0.))
        points = extended_datum_points(renderer, plane)
        np.testing.assert_allclose(points[:, 2], 0.)
        screen = np.asarray([display(renderer, p)[:2] for p in points])
        np.testing.assert_allclose(screen.min(axis=0), (0., 0.), atol=1e-6)
        np.testing.assert_allclose(screen.max(axis=0), (640., 480.), atol=1e-6)
        first = extended_datum_points(renderer, axis)
        np.testing.assert_allclose(first, ((-40., 0., 0.), (40., 0., 0.)), atol=1e-7)
        camera.SetPosition(10., 4., 100.)
        camera.SetFocalPoint(10., 4., 0.)
        camera.SetParallelScale(15.)
        second = extended_datum_points(renderer, axis)
        np.testing.assert_allclose(second, ((-10., 0., 0.), (30., 0., 0.)), atol=1e-7)

    def test_perspective_axis_and_tilted_rectangle_stay_on_datum(self):
        plotter = self.viewport()
        renderer = plotter.renderer
        look(renderer, (35., -20., 80.), parallel=False)
        normal = np.array((0., 2.**-.5, 2.**-.5))
        plane = ExtentFrame((2., 4., 3.), (1., 0., 0.), (0., 2.**-.5, -2.**-.5))
        xyz = extended_datum_points(renderer, plane)
        np.testing.assert_allclose((xyz - np.asarray(plane.origin)) @ normal, np.zeros(4), atol=1e-10)
        self.assertGreater(float(np.ptp(xyz[:, 0])), 60.)
        axis = ExtentFrame((0., 0., 0.), (1., 0., 0.))
        endpoints = extended_datum_points(renderer, axis)
        self.assertGreater(float(np.ptp(endpoints[:, 0])), 50.)
        np.testing.assert_allclose(endpoints[:, 1:], 0., atol=1e-10)
        samples = [display(renderer, point) for point in endpoints]
        self.assertTrue(all(0 <= p[1] <= 480 and 0 <= p[2] <= 1 for p in samples))
        np.testing.assert_allclose(sorted(p[0] for p in samples), (0., 640.), atol=1e-5)

    def test_resize_feature_keeps_same_occ_objects_and_versioned_roundtrip(self):
        seed = Feature.create('Datum', 'datum_plane', {'origin': [0., 0., 2.]})
        sketch = Feature.create('Profile', 'rectangle_sketch', {'width': 6., 'height': 9.}, seed.id)
        extrusion = Feature.create('Pad', 'extrude', {'distance': 5.}, sketch.id)
        graph = FeatureGraph([seed, sketch, extrusion], {'stock': 3.})
        extended = replace(seed, parameters={**seed.parameters, 'display_extent': 'extended'})
        candidate = graph.replacing(extended)
        self.assertEqual(graph.datum_display_mode(seed.id), 'default')
        self.assertEqual(candidate.datum_display_mode(seed.id), 'extended')
        for step in (seed, sketch, extrusion):
            self.assertIs(graph.results[step.id], candidate.results[step.id])
        self.assertEqual(candidate.body_names[extrusion.id], graph.body_names[extrusion.id])
        self.assertEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
        with self.assertRaisesRegex(ValueError, 'Default or Extended'):
            graph.replacing(replace(seed, parameters={**seed.parameters, 'display_extent': []}))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'extent.fcad'
            save_snapshot(filename, candidate.latest_solid, [], [], feature_graph=candidate)
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 43)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), candidate.to_data())

    def test_real_actor_extends_in_place_mirrors_per_pane_and_restores_default(self):
        from UI.main.content import LayoutManager

        plotter = self.viewport()
        manager = ActionManager(plotter)
        feature = Feature.create('Datum', 'datum_plane', {})
        graph = FeatureGraph([feature])
        manager.install_parametric_graph(graph, allow_empty=True, preserve_camera=True)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        manager.set_datum_plane_visible(feature.id, True)
        camera = look(plotter.renderer, (0., 0., 100.))
        self.assertTrue(owner.change_datum_display(feature.id, 'extended'))
        actor = plotter.actors[manager.datum_actor_name(feature.id)]
        self.assertIsNotNone(extended_datum_frame(actor))
        self.assertFalse(actor.GetUseBounds())
        self.assertTrue(actor.GetPickable())
        plotter.render()
        mesh = pv.wrap(actor.GetMapper().GetInput())
        initial = mesh.points.copy()
        mesh_ptr = mesh.GetAddressAsString('')
        point = display(plotter.renderer, (33., 0., 0.))
        picker = vtk.vtkCellPicker()
        picker.PickFromListOn()
        picker.AddPickList(actor)
        self.assertTrue(picker.Pick(*point[:2], 0., plotter.renderer))
        self.assertEqual(picker.GetActor(), actor)
        camera.SetParallelScale(10.)
        plotter.render()
        self.assertEqual(actor.GetMapper().GetInput().GetAddressAsString(''), mesh_ptr)
        self.assertLess(float(np.ptp(mesh.points[:, 0])), float(np.ptp(initial[:, 0])) / 2)
        manager.datum_plane_labels.set_visible(False)
        label = manager.datum_plane_labels.entries[feature.id][1]
        self.assertFalse(label.GetVisibility())
        self.assertTrue(actor.GetVisibility())

        secondary = vtk.vtkRenderer()
        plotter.ren_win.AddRenderer(secondary)
        self.addCleanup(plotter.ren_win.RemoveRenderer, secondary)
        secondary.SetViewport(.5, 0., 1., 1.)
        look(secondary, (0., 0., 100.), scale=55.)
        mirror = ViewportActorMirror(secondary)
        self.addCleanup(mirror.clear)
        name = manager.datum_actor_name(feature.id)
        mirror.sync({name: actor})
        plotter.render()
        cloned = mirror.actor(name)
        self.assertFalse(cloned.GetUseBounds())
        self.assertIsNotNone(extended_datum_frame(cloned))
        self.assertIsNot(cloned.GetMapper(), actor.GetMapper())
        clone_mesh = pv.wrap(cloned.GetMapper().GetInput())
        self.assertGreater(float(np.ptp(clone_mesh.points[:, 0])), float(np.ptp(mesh.points[:, 0])) * 2)
        self.assertFalse(owner.change_datum_display(feature.id, 'extended'))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.datum_display_mode(feature.id), 'default')
        self.assertIsNone(extended_datum_frame(plotter.actors[name]))
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.datum_display_mode(feature.id), 'extended')

    def test_default_plane_and_axis_fit_finite_support_not_a_far_witness(self):
        import build123d as cad
        from UI.model.geometry_references import make_reference

        solid = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [80., 12., 3.]})
        graph = FeatureGraph([solid])
        shape = graph.latest_solid
        index = next(i for i, face in enumerate(shape.faces()) if face.normal_at().Z > .9)
        ref = {'kind': 'face', 'reference': make_reference(solid.id, shape, 'face', index,
                                                          graph.body_names[solid.id], body_frame=True)}
        witness = Feature.create('Far witness', 'datum_point',
                                 {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [500., 200., 20.]}]})
        datum = Feature.create('Fit support', 'datum_plane', {
            'method': 'offset_to_object', 'references': [ref, {'kind': 'datum_point', 'feature_id': witness.id}],
        })
        start, end = (0., 0., 0.), (20., 30., 40.)
        axis = Feature.create('Fit axis', 'datum_axis', {'method': 'two_points', 'references': [
                              {'kind': 'coordinates', 'point': list(start)},
                              {'kind': 'coordinates', 'point': list(end)}]})
        graph = graph.inserting(1, [witness, datum, axis])
        plotter = self.viewport()
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, preserve_camera=True)
        face_display = manager.project_plane_mesh(('datum', datum.id))
        self.assertAlmostEqual(float(np.ptp(face_display.points[:, 0])), 88.)
        self.assertAlmostEqual(float(np.ptp(face_display.points[:, 1])), 13.2)
        np.testing.assert_allclose(face_display.points[:, 2], 20., atol=1e-10)
        np.testing.assert_allclose(face_display.center[:2], tuple(shape.faces()[index].center())[:2], atol=1e-6)
        line = manager.project_plane_mesh(('datum', axis.id))
        self.assertAlmostEqual(line.length if hasattr(line, 'length') else np.linalg.norm(line.points[-1]-line.points[0]),
                               1.1 * (cad.Vector(end) - start).length, delta=1e-5)
        for endpoint in line.points:
            np.testing.assert_allclose(np.cross(endpoint, end), [0., 0., 0.], atol=3e-4)
