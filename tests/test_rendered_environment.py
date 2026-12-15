"""Reflection is an inspect-only native overlay, rendered in the live views."""
from dataclasses import replace
import unittest

import build123d as cad
import numpy as np
import pyvista as pv

from UI.main.body_coloring import BodyTopology
from UI.main.surface_overlay import ACTOR_NAME, SurfaceOverlay
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.reflection_environment import EnvironmentSettings, environment_rgb
from UI.model.multi_view_scene import MultiViewScene


class RenderEnvironmentTest(unittest.TestCase):
    def test_real_vtk_reflects_camera_and_rotated_environment(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        overlay = SurfaceOverlay(plotter)
        self.addCleanup(overlay.clear)
        body = cad.Sphere(4.)
        model = cad.Part([body, cad.Pos(10., 9., 0.) * cad.Box(4., 4., 4.)])
        topology = BodyTopology.from_part(model, model.solids())
        mesh = b123d_to_pro_mesh(model, .015, .18)
        main = plotter.add_mesh(mesh, name='main_part', color='#557b88', lighting=False)
        plotter.set_background('#334658')
        plotter.camera.position = (0., -16., 0.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 0., 1.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 6.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        original = plotter.screenshot().copy()
        settings = EnvironmentSettings()
        self.assertTrue(overlay.update(main, topology, {0}, settings))
        plotter.render()
        frame = plotter.screenshot().copy()
        expected = environment_rgb((0., -1., 0.), settings) * 255.
        np.testing.assert_allclose(frame[220, 300, :3], expected, atol=10.)
        self.assertGreater(np.mean(np.abs(frame[150:290, 230:370].astype(float) - original[150:290, 230:370])), 14.)
        actor, geometry = overlay.actor, overlay.geometry
        self.assertFalse(actor.GetPickable())
        self.assertIs(main.mapper.dataset, mesh)
        self.assertEqual(main.GetProperty().GetOpacity(), 1.)
        settings = replace(settings, rotation=90.)
        self.assertTrue(overlay.update(main, topology, {0}, settings))
        plotter.render()
        changed = plotter.screenshot().copy()
        self.assertGreater(np.mean(np.abs(changed[150:290, 230:370].astype(float) - frame[150:290, 230:370])), 6.)
        self.assertIs(overlay.actor, actor)
        self.assertIs(overlay.geometry, geometry)
        multi = MultiViewScene(plotter)
        self.addCleanup(multi.close)
        multi.set_layout('quad')
        plotter.render()
        frame = plotter.screenshot()
        samples = []
        for renderer in (plotter.renderer, *(pane.renderer for pane in multi.secondary.values())):
            renderer.SetWorldPoint(0., 0., 0., 1.)
            renderer.WorldToDisplay()
            x, y = map(round, renderer.GetDisplayPoint()[:2])
            rgb = frame[frame.shape[0] - 1 - y, x, :3]
            expected = environment_rgb(renderer.GetActiveCamera().GetViewPlaneNormal(), settings) * 255.
            np.testing.assert_allclose(rgb, expected, atol=18.)
            samples.append(tuple(rgb))
        self.assertGreaterEqual(len(set(samples)), 3)
        self.assertTrue(overlay.clear())
        self.assertNotIn(ACTOR_NAME, plotter.actors)
