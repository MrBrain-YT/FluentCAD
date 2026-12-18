"""Render-only workspace ground takes no part in model bounds or selection."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.ground_plane import GroundPlane, ground_points
from UI.model.document_view import validate_document_view
from UI.model.snapshot import load_snapshot, save_snapshot


class GroundPlaneTest(unittest.TestCase):
    def test_bounds_and_archive_options(self):
        for orientation, axis in (('Z up', 2), ('Y up', 1)):
            points = ground_points((-4., 1., -5., 2., -6., 3.), orientation)
            self.assertTrue(all(point[axis] < (-6. if axis == 2 else -5.) for point in points))
            one, two, three = map(np.array, points)
            normal = np.cross(two - one, three - one)
            self.assertGreater(normal[axis], 0.)
            self.assertEqual(np.count_nonzero(normal), 1)
        self.assertIsNone(ground_points((1., 0., 0., 1., 0., 1.), 'Z up'))
        self.assertIsNone(ground_points((0., 1., np.nan, 1., 0., 1.), 'Y up'))
        self.assertTrue(validate_document_view({'ground_plane': True})['ground_plane'])
        self.assertNotIn('ground_plane', validate_document_view({'ground_plane': False}))
        with self.assertRaisesRegex(ValueError, 'ground plane'):
            validate_document_view({'ground_plane': 1})

    def test_snapshot_round_trip_and_version_gate(self):
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'ground.fcad'
            save_snapshot(path, cad.Box(5., 8., 4.), [], [], view={'ground_plane': True, 'ground_shadow': True})
            view = load_snapshot(path, include_view=True)[-1]
            self.assertTrue(view['ground_plane'])
            self.assertTrue(view['ground_shadow'])
            with ZipFile(path) as old:
                contents = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(contents['manifest.json'])
            self.assertEqual(manifest['version'], 100)
            manifest['version'] = 79
            with ZipFile(path, 'w') as malformed:
                for name, value in contents.items():
                    malformed.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'ground plane, shadow or Joint Origins data version'):
                load_snapshot(path, include_view=True)

    def test_ground_options_coexist_with_newer_history_and_restore_category_gate(self):
        from UI.model.feature_graph import Feature, FeatureGraph

        form = Feature.create('Form', 'form_plane', {
            'origin': [0., 0., 0.], 'span': [12., 8.], 'spans': [1, 1], 'heights': [0.] * 16,
        })
        graph = FeatureGraph([form])
        view = {'ground_plane': True, 'ground_reflection': True, 'hidden_categories': ['joint_origin']}
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'ground-and-form.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph, view=view)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 151)
            restored = load_snapshot(path, include_view=True)[-1]
            self.assertTrue(restored['ground_reflection'])
            self.assertEqual(restored['hidden_categories'], ['joint_origin'])

    def test_pixels_toggle_without_scene_bounds_selection_or_camera_changes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        scene = pv.Plotter(off_screen=True, window_size=(400, 280))
        self.addCleanup(scene.close)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        scene.set_background('#222838')
        actor = scene.add_mesh(pv.Cube(center=(0., 0., .5)), name='main_part')
        scene.view_isometric()
        scene.show(auto_close=False)
        manager = SimpleNamespace(current_part=object(), modeling_orientation='Z up')
        state = SimpleNamespace(viewport_scene=None, ground_visible=True, display='shaded')
        owner = SimpleNamespace(window=window, plotter=scene, action_manager=manager)
        original = scene.screenshot().copy()
        before = tuple(scene.renderer.ComputeVisiblePropBounds())
        camera = scene.camera_position
        ground = GroundPlane(owner, state)
        ground.sync()
        scene.render()
        shown = scene.screenshot().copy()
        self.assertGreater(np.count_nonzero(np.any(shown != original, axis=2)), 200)
        self.assertEqual(tuple(scene.renderer.ComputeVisiblePropBounds()), before)
        self.assertEqual(scene.camera_position, camera)
        self.assertFalse(ground.actor.GetPickable())
        self.assertFalse(ground.actor.GetUseBounds())
        self.assertEqual(actor.GetVisibility(), 1)
        for attr, value, clear in (('sketch_editing', True, False), ('selecting_sketch_plane', True, False)):
            setattr(manager, attr, value)
            ground.sync()
            self.assertFalse(ground.actor.GetVisibility())
            setattr(manager, attr, clear)
        state.viewport_scene = SimpleNamespace(layout='quad')
        ground.sync()
        self.assertFalse(ground.actor.GetVisibility())
        state.viewport_scene = None
        state.ground_visible = False
        ground.sync()
        scene.render()
        self.assertTrue(np.array_equal(original, scene.screenshot()))
        app.processEvents()

    def test_projected_shadow_is_bounded_render_geometry_and_follows_actor_visibility(self):
        from UI.main.ground_shadow import projected_shadow_points

        points = np.array(((0., 0., 3.), (0., 0., 7.)))
        matrix = np.eye(4)
        matrix[0, 3] = 50.
        np.testing.assert_allclose(projected_shadow_points(points, matrix, 1., 'Z up', 45., 0.),
                                   ((48., 0., 1.), (44., 0., 1.)))
        np.testing.assert_allclose(projected_shadow_points(points, matrix, -1., 'Y up', 45., 0.),
                                   ((49., -1., 3.), (49., -1., 7.)))
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        scene = pv.Plotter(off_screen=True, window_size=(460, 340))
        self.addCleanup(scene.close)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        scene.set_background('#334050')
        actor = scene.add_mesh(pv.Cube(center=(0., 0., 1.3)), name='main_part')
        scene.view_isometric()
        scene.show(auto_close=False)
        manager = SimpleNamespace(current_part=object(), modeling_orientation='Z up')
        state = SimpleNamespace(viewport_scene=None, ground_visible=True, display='edges',
                                ground_shadow_visible=False)
        ground = GroundPlane(SimpleNamespace(window=window, plotter=scene, action_manager=manager), state)
        ground.sync()
        scene.render()
        floor = scene.screenshot().copy()
        before = tuple(scene.renderer.ComputeVisiblePropBounds())
        state.ground_shadow_visible = True
        ground.sync()
        shadow = ground.shadow
        self.assertTrue(shadow.actor.GetVisibility())
        self.assertFalse(shadow.actor.GetPickable())
        self.assertFalse(shadow.actor.GetUseBounds())
        self.assertEqual(shadow.actor.GetMapper().GetNumberOfClippingPlanes(), 4)
        scene.render()
        shaded = scene.screenshot().copy()
        self.assertGreater(np.count_nonzero(np.any(floor != shaded, axis=2)), 100)
        self.assertEqual(tuple(scene.renderer.ComputeVisiblePropBounds()), before)
        actor.VisibilityOff()
        ground.sync()
        self.assertFalse(ground.actor.GetVisibility())
        self.assertFalse(shadow.actor.GetVisibility())
        self.assertIsNone(shadow.source)
        actor.VisibilityOn()
        ground.sync()
        self.assertTrue(shadow.actor.GetVisibility())
        state.ground_shadow_visible = False
        ground.sync()
        scene.render()
        self.assertTrue(np.array_equal(floor, scene.screenshot()))
        app.processEvents()

    def test_reflection_uses_mirrored_geometry_not_just_changed_floor_opacity(self):
        from UI.main.ground_shadow import reflected_ground_points

        points = np.array(((1., 2., 3.), (4., 5., 6.)))
        matrix = np.eye(4)
        matrix[2, 3] = 2.
        np.testing.assert_array_equal(reflected_ground_points(points, matrix, 1., 'Z up'),
                                      ((1., 2., -3.), (4., 5., -6.)))
        np.testing.assert_array_equal(reflected_ground_points(points, matrix, 1., 'Y up'),
                                      ((1., 0., 5.), (4., -3., 8.)))
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        scene = pv.Plotter(off_screen=True, window_size=(460, 340))
        self.addCleanup(scene.close)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        scene.set_background('#334050')
        scene.add_mesh(pv.Cube(center=(0., 0., .9)), color='#bdd4e0', name='main_part')
        scene.camera.position = (3.3, 5., 2.5)
        scene.camera.focal_point = (0., 0., .15)
        scene.camera.up = (0., 0., 1.)
        scene.show(auto_close=False)
        manager = SimpleNamespace(current_part=object(), modeling_orientation='Z up')
        state = SimpleNamespace(viewport_scene=None, ground_visible=True, display='shaded',
                                ground_reflection_visible=True)
        ground = GroundPlane(SimpleNamespace(window=window, plotter=scene, action_manager=manager), state)
        ground.sync()
        mirror = ground.reflection.actor
        self.assertTrue(mirror.GetVisibility())
        self.assertFalse(mirror.GetPickable())
        self.assertFalse(mirror.GetUseBounds())
        self.assertLess(mirror.GetBounds()[-1], 0.)
        self.assertLess(ground.actor.GetProperty().GetOpacity(), 1.)
        near, far = scene.camera.GetClippingRange()
        reflection_far = ground.reflection_far_depth(scene.camera)
        scene.camera.SetClippingRange(near, max(far, reflection_far * 1.1))
        scene.render()
        shown = scene.screenshot().copy()
        # Capture just the same translucent floor. Do not let the observer
        # re-enable the actor while making this comparison.
        with patch.object(ground, 'sync'):
            mirror.VisibilityOff()
            ground.renderer.GetRenderWindow().Render()
            without = scene.screenshot().copy()
        self.assertGreater(np.count_nonzero(np.any(shown != without, axis=2)), 100)
        state.ground_reflection_visible = False
        ground.sync()
        self.assertEqual(ground.actor.GetProperty().GetOpacity(), 1.)
        state.ground_reflection_visible = True
        scene.camera.position = (3., 4., -2.)
        ground.sync()
        self.assertFalse(mirror.GetVisibility())
        app.processEvents()
