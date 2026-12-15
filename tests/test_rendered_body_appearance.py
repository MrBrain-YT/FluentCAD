"""Verify the GPU-facing render path, not only the VTK scalar array."""
import os
from pathlib import Path
import sys
import unittest

import numpy as np
from build123d import Box, Compound, Pos
import pyvista as pv
import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.body_coloring import BodyTopology, configure_body_coloring, set_body_coloring_enabled
from UI.model.ModelConverter import b123d_to_pro_mesh


def rendering_available():
    return (not sys.platform.startswith('linux') or bool(os.environ.get('DISPLAY')) or
            bool(os.environ.get('VTK_DEFAULT_OPENGL_WINDOW')) and vtk.vtkVersion.GetVTKMinorVersion() >= 5)


@unittest.skipUnless(rendering_available(), 'OpenGL test requires X11 or VTK with headless rendering')
class RenderedAppearanceTest(unittest.TestCase):
    def test_one_face_overrides_only_its_visible_native_surface(self):
        part = Box(5, 5, 5)
        owners = BodyTopology.from_part(part, list(part.solids())).owners
        face = next(i for i, item in enumerate(part.faces()) if tuple(item.normal_at()) == (0, 0, 1))
        plotter = pv.Plotter(off_screen=True, window_size=(200, 200))
        self.addCleanup(plotter.close)
        actor = plotter.add_mesh(b123d_to_pro_mesh(part), color='#d1d8e2', smooth_shading=True)
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 5.

        def pixel(camera):
            plotter.camera_position = [camera, (0., 0., 0.), (0., 1., 0.)]
            plotter.render()
            return np.median(plotter.screenshot()[95:105, 95:105, :3].astype(int), axis=(0, 1))

        base = {0: '#3171c6'}
        configure_body_coloring(actor, owners, base)
        top = pixel((0., 0., 20.))
        side = pixel((20., 0., 0.))
        configure_body_coloring(actor, owners, base, face_colors={face: '#ed442c'})
        painted_top = pixel((0., 0., 20.))
        self.assertGreater(painted_top[0], painted_top[2] + 60)
        self.assertGreater(top[2], top[0] + 60)
        np.testing.assert_allclose(pixel((20., 0., 0.)), side, atol=4)
        configure_body_coloring(actor, owners, base)
        np.testing.assert_allclose(pixel((0., 0., 20.)), top, atol=4)

    def test_two_body_pbr_scene_preserves_opaque_neighbor_and_layered_display(self):
        part = Compound([Pos(-4, 0, 0) * Box(3, 3, 3), Pos(4, 0, 0) * Box(3, 3, 3)])
        owners = BodyTopology.from_part(part, list(part.solids())).owners
        plotter = pv.Plotter(off_screen=True, window_size=(600, 300))
        self.addCleanup(plotter.close)
        plotter.set_background('#fafafa')
        actor = plotter.add_mesh(b123d_to_pro_mesh(part), name='main_part', color='#d1d8e2',
                                 smooth_shading=True, pbr=True, metallic=.15, roughness=.48)
        plotter.camera_position = [(0., 0., 30.), (0., 0., 0.), (0., 1., 0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 4.

        def pixels():
            plotter.render()
            image = plotter.screenshot().astype(int)
            return tuple(np.median(image[144:157, x - 6:x + 7, :3], axis=(0, 1)) for x in (150, 450, 15))

        left, right, background = pixels()
        np.testing.assert_allclose(left, right, atol=10)
        configure_body_coloring(actor, owners, {0: '#ed442c', 1: '#3171c6'})
        red, blue, _ = pixels()
        self.assertGreater(red[0], red[2] + 25)
        self.assertGreater(blue[2], blue[0] + 25)
        self.assertLess(red[2], right[2] - 25)
        configure_body_coloring(actor, owners, {0: '#ed442c', 1: '#3171c6'}, opacities={0: 30})
        faded, blue_after, _ = pixels()
        self.assertLess(np.linalg.norm(background - faded), np.linalg.norm(background - red))
        np.testing.assert_allclose(blue_after, blue, atol=4)
        actor.GetProperty().SetOpacity(.28)
        xrayed, blue_xrayed, _ = pixels()
        self.assertLess(np.linalg.norm(background - xrayed), np.linalg.norm(background - faded))
        self.assertLess(np.linalg.norm(background - blue_xrayed), np.linalg.norm(background - blue))
        actor.GetProperty().SetOpacity(1.)
        set_body_coloring_enabled(actor, False)
        reset_left, reset_right, _ = pixels()
        np.testing.assert_allclose(reset_left, left, atol=5)
        np.testing.assert_allclose(reset_right, right, atol=5)


if __name__ == '__main__':
    unittest.main()
