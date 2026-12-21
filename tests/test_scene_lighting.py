"""Verify opt-in native lighting without touching scene identity or Fit."""
from types import SimpleNamespace
import unittest

import numpy as np
import pyvista as pv
import vtk
from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkLight

from UI.main.scene_lighting import SceneLighting, scene_metrics, world_light_position
from UI.model.graphics_options import GraphicsOptions


class SceneLightingTest(unittest.TestCase):
    def test_graphics_effect_selection_is_independent_of_fxaa_and_peeling(self):
        old = GraphicsOptions.from_preferences({})
        self.assertEqual(old.scene_lighting, 'Off')
        changed = old.change_effect('edges', False).change_lighting('Ambient Occlusion')
        self.assertFalse(changed.antialias)
        self.assertTrue(changed.transparency)
        self.assertEqual(GraphicsOptions.from_preferences(changed.preferences()), changed)
        shadow = changed.change_lighting('Object Shadows')
        self.assertEqual(shadow.scene_lighting, 'Object Shadows')
        self.assertEqual(shadow.change_effect('advanced_transparency', False).scene_lighting, 'Object Shadows')
        self.assertEqual(shadow.choose('Performance').scene_lighting, 'Off')
        self.assertEqual(GraphicsOptions.from_preferences({'scene_lighting': 'invalid'}).scene_lighting, 'Off')

    def test_world_light_matches_up_axis_and_rejects_empty_or_huge_bounds(self):
        self.assertEqual(scene_metrics((-2., 4., -3., 1., -8., -2.)), ((1., -1., -5.), 6.))
        for bounds in (None, (0.,) * 6, (1., 0., 0., 1., 0., 1.),
                       (0, 1, 0, float('nan'), 0, 1), (-1.e13, 1., 0., 1., 0., 1.)):
            self.assertIsNone(scene_metrics(bounds))
        z = world_light_position((0., 0., 0.), 2., 'Z up', 45., 30.)
        y = world_light_position((0., 0., 0.), 2., 'Y up', 45., 30.)
        self.assertEqual((z[0], z[2], z[1]), y)
        self.assertAlmostEqual(np.linalg.norm(z), 6.)

    def test_slow_navigation_suspends_owned_lighting_only_after_sustained_pressure(self):
        from UI.model.adaptive_graphics import InteractiveGraphics

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        plot = pv.Plotter(off_screen=True, window_size=(600, 400), lighting='none')
        self.addCleanup(plot.close)
        actor = plot.add_mesh(pv.Cube(), name='main_part')
        inputs = actor.GetMapper().GetInput()
        viewport = SimpleNamespace(layout='single')
        view = SimpleNamespace(display='shaded', environment=SimpleNamespace(current='theme'), viewport_scene=viewport)
        manager = SimpleNamespace(current_part=object(), modeling_orientation='Z up')
        owner = SimpleNamespace(plotter=plot, view_controls=view, action_manager=manager)
        effects = SceneLighting(owner, plot.renderer, widget)
        renderer, window = plot.renderer, plot.ren_win
        renderer.SetUseDepthPeeling(True)
        renderer.SetMaximumNumberOfPeels(24)
        renderer.SetUseFXAA(True)
        now = 0.
        navigation = InteractiveGraphics(clock=lambda: now)
        navigation.enabled = True
        navigation.lighting = effects

        def frame(duration, selected_renderer=renderer):
            def render():
                nonlocal now
                window.InvokeEvent('StartEvent')
                selected_renderer.InvokeEvent('StartEvent')
                now += duration
                window.InvokeEvent('EndEvent')
            navigation.draw(window, selected_renderer, render)

        effects.apply('Ambient Occlusion')
        for _ in range(3):
            frame(.04)
        self.assertFalse(renderer.GetUseFXAA())
        self.assertTrue(renderer.GetUseSSAO())
        for duration in (.04, .04, .01, .04, .04):
            frame(duration)
            self.assertTrue(renderer.GetUseSSAO())
        frame(.04)
        self.assertTrue(effects.navigation_relief)
        self.assertFalse(renderer.GetUseSSAO())
        renderer.InvokeEvent('StartEvent')
        self.assertFalse(renderer.GetUseSSAO())  # render policy must not revive the suspended effect
        self.assertEqual(effects.requested, 'Ambient Occlusion')
        self.assertTrue(renderer.GetUseDepthPeeling())
        self.assertEqual(renderer.GetMaximumNumberOfPeels(), 24)
        self.assertIs(actor.GetMapper().GetInput(), inputs)
        self.assertTrue(actor.GetPickable())
        self.assertTrue(navigation.end())
        self.assertTrue(renderer.GetUseFXAA())
        self.assertTrue(renderer.GetUseSSAO())
        self.assertFalse(effects.navigation_relief)

        effects.apply('Object Shadows')
        renderer.SetUseFXAA(False)
        other = vtk.vtkRenderer()
        for _ in range(4):
            frame(.06, other)
        self.assertTrue(renderer.GetUseShadows())  # other pane never owns the scene lighting state
        for _ in range(3):
            frame(.04)
        self.assertFalse(renderer.GetUseShadows())
        self.assertEqual(renderer.GetLights().GetNumberOfItems(), 0)
        viewport.layout = 'quad'
        self.assertTrue(navigation.end())
        self.assertFalse(renderer.GetUseShadows())  # unsupported layout must not revive a stale effect
        self.assertFalse(renderer.GetUseFXAA())
        viewport.layout = 'single'
        effects.sync()
        self.assertTrue(renderer.GetUseShadows())
        self.assertEqual(renderer.GetLights().GetNumberOfItems(), 1)
        self.assertEqual(effects.requested, 'Object Shadows')
        app.processEvents()

    def test_rendered_effects_have_real_pixels_and_hide_during_unsupported_views(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        plot = pv.Plotter(off_screen=True, window_size=(600, 400), lighting='none')
        self.addCleanup(plot.close)
        plot.set_background('#344352')
        cube = plot.add_mesh(pv.Cube(center=(0., 0., 1.3)), color='white', name='main_part',
                             pbr=True, roughness=.6, reset_camera=False)
        plot.add_mesh(pv.Plane(i_size=7., j_size=7.), color='white', name='floor',
                      pbr=True, roughness=.6, reset_camera=False)
        plot.camera_position = [(4., 5., 4.), (0., 0., .4), (0., 0., 1.)]
        sun = vtkLight()
        sun.SetLightTypeToSceneLight()
        sun.SetPosition(6., 4., 8.)
        sun.SetFocalPoint(0., 0., 0.)
        sun.SetIntensity(.9)
        plot.renderer.AddLight(sun)
        plot.show(auto_close=False)
        before = plot.screenshot().copy()
        baseline_bounds = plot.renderer.ComputeVisiblePropBounds()
        baseline_camera = plot.camera_position
        model_input = cube.GetMapper().GetInput()
        viewport = SimpleNamespace(layout='single')
        view = SimpleNamespace(display='shaded', environment=SimpleNamespace(current='theme'),
                               viewport_scene=viewport)
        manager = SimpleNamespace(current_part=object(), modeling_orientation='Z up')
        owner = SimpleNamespace(plotter=plot, view_controls=view, action_manager=manager)
        effects = SceneLighting(owner, plot.renderer, widget)

        effects.apply('Ambient Occlusion')
        plot.render()
        with_ao = plot.screenshot().copy()
        self.assertTrue(plot.renderer.GetUseSSAO())
        self.assertGreater(np.count_nonzero(np.any(with_ao != before, axis=2)), 100)
        self.assertFalse(plot.renderer.GetUseShadows())
        self.assertAlmostEqual(plot.renderer.GetSSAORadius(), .075)

        effects.apply('Object Shadows')
        plot.render()
        with_shadows = plot.screenshot().copy()
        self.assertFalse(plot.renderer.GetUseSSAO())
        self.assertTrue(plot.renderer.GetUseShadows())
        self.assertEqual(plot.renderer.GetLights().GetNumberOfItems(), 2)
        self.assertGreater(np.count_nonzero(np.any(with_shadows != with_ao, axis=2)), 100)
        self.assertEqual(plot.renderer.ComputeVisiblePropBounds(), baseline_bounds)
        self.assertEqual(plot.camera_position, baseline_camera)
        self.assertEqual(cube.GetMapper().GetInput(), model_input)

        viewport.layout = 'quad'
        plot.render()
        self.assertFalse(plot.renderer.GetUseShadows())
        self.assertEqual(plot.renderer.GetLights().GetNumberOfItems(), 1)
        viewport.layout = 'single'
        manager.sketch_editing = True
        plot.render()
        self.assertFalse(plot.renderer.GetUseShadows())
        self.assertIsNone(effects.light)
        manager.sketch_editing = False
        plot.render()
        self.assertTrue(plot.renderer.GetUseShadows())

        effects.apply('Off')
        plot.render()
        self.assertTrue(np.array_equal(before, plot.screenshot()))
        self.assertEqual(plot.renderer.GetLights().GetNumberOfItems(), 1)
        self.assertTrue(cube.GetPickable())
        app.processEvents()
