"""Render CAD visual styles and verify picking against the original surface."""
import os
from pathlib import Path
import sys
import unittest

from build123d import Box, Compound, Pos, Sphere
import numpy as np
import pyvista as pv
import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.display_edge_overlay import DisplayEdgeOverlay, NO_TRIANGLE_WIRE, WIREFRAME_PICK_OPACITY
from UI.model.display_styles import DISPLAY_STYLES
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.visible_selection import visible_cells


def can_render():
    return (not sys.platform.startswith('linux') or bool(os.environ.get('DISPLAY')) or
            bool(os.environ.get('VTK_DEFAULT_OPENGL_WINDOW')) and vtk.vtkVersion.GetVTKMinorVersion() >= 5)


@unittest.skipUnless(can_render(), 'OpenGL test requires X11 or headless-capable VTK')
class RenderedVisualStylesTest(unittest.TestCase):
    def setUp(self):
        self.part = Compound([Box(4, 4, 4), Pos(1., 1., -5.) * Box(4, 4, 4), Pos(-4, 0, 0) * Sphere(1.3)])
        self.canvas = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(self.canvas.close)
        self.canvas.set_background('#fafafa')
        self.canvas.renderer.SetUseDepthPeeling(True)
        self.canvas.renderer.SetMaximumNumberOfPeels(8)
        self.canvas.renderer.SetOcclusionRatio(0.)
        self.actor = self.canvas.add_mesh(
            b123d_to_pro_mesh(self.part), name='main_part', color='#d1d8e2',
            smooth_shading=True, pbr=True, metallic=.15, roughness=.48,
        )
        self.canvas.camera_position = [(0., 0., 30.), (0., 0., 0.), (0., 1., 0.)]
        self.canvas.enable_parallel_projection()
        self.canvas.camera.parallel_scale = 5.
        self.overlay = DisplayEdgeOverlay(self.canvas.renderer)
        self.canvas.show(auto_close=False)

    def render(self, mode, strength=50):
        style = DISPLAY_STYLES[mode]
        self.overlay.show(mode, self.part, self.actor, hidden_dimming=strength)
        prop = self.actor.GetProperty()
        prop.SetRepresentationToWireframe() if style.depth_mask else prop.SetRepresentationToSurface()
        prop.SetOpacity(WIREFRAME_PICK_OPACITY if mode == 'wireframe' else .28 if style.translucent else 1.)
        self.canvas.renderer.SetUseHiddenLineRemoval(style.depth_mask)
        self.canvas.render()
        return self.canvas.screenshot().astype(int)

    @staticmethod
    def occluded_stripe(image):
        # The shifted rear block's left edge crosses an opaque front face
        # at x=252. This area is far from all real front-body outlines.
        return image[219:259, 249:255, :3].min(axis=(1, 2)).mean()

    def test_occluded_edges_are_dimmed_independently_of_shading(self):
        visible = self.render('edges')
        dim0 = self.render('shaded_hidden', 0)
        dim25 = self.render('shaded_hidden', 25)
        dim100 = self.render('shaded_hidden', 100)
        self.assertAlmostEqual(self.occluded_stripe(visible), self.occluded_stripe(dim0), delta=2)
        self.assertGreater(self.occluded_stripe(dim0), self.occluded_stripe(dim25) + 7)
        self.assertGreater(self.occluded_stripe(dim25), self.occluded_stripe(dim100) + 4)
        np.testing.assert_allclose(visible[227:245, 287:312], dim100[227:245, 287:312], atol=2)
        wire = self.render('wireframe')
        wire_visible = self.render('hidden')
        wire_hidden = self.render('wireframe_hidden', 50)
        self.assertGreater(self.occluded_stripe(wire_visible), self.occluded_stripe(wire) + 25)
        self.assertGreater(self.occluded_stripe(wire_visible), self.occluded_stripe(wire_hidden) + 25)
        self.assertGreater(wire_hidden[220:260, 283:320, :3].min(), 240)

    def test_wireframes_preserve_cell_hits_and_actual_sphere_silhouette(self):
        mesh = self.actor.mapper.dataset
        face_ids = mesh.cell_data['face_id'].copy()
        picker = vtk.vtkCellPicker()
        picker.PickFromListOn()
        picker.AddPickList(self.actor)

        def selection():
            self.assertTrue(picker.Pick(300, 240, 0., self.canvas.renderer))
            cells = visible_cells(self.canvas.renderer, (292, 232), (308, 248), self.actor)
            self.assertTrue(cells.get(self.actor))
            return picker.GetCellId(), cells[self.actor]

        self.render('shaded')
        base_selection = selection()
        for style in ('wireframe', 'hidden', 'wireframe_hidden', 'shaded_hidden'):
            with self.subTest(style=style):
                image = self.render(style)
                self.assertEqual(selection(), base_selection)
                np.testing.assert_array_equal(mesh.cell_data['face_id'], face_ids)
                self.assertFalse(self.overlay.line_actor.GetPickable())
                self.assertFalse(self.overlay.silhouette_actor.GetPickable())
                self.assertTrue((image[173:307, 43:177, :3] < 210).any())
        self.render('shaded')
        self.assertNotIn(NO_TRIANGLE_WIRE, mesh.point_data)
        self.assertFalse(self.overlay.installed)
        self.assertEqual(selection(), base_selection)

    def test_history_preview_or_operation_hides_auxiliary_linework_with_main_actor(self):
        self.render('wireframe_hidden', 55)
        initial = self.canvas.screenshot()
        self.actor.VisibilityOff()
        self.canvas.render()
        hidden = self.canvas.screenshot()
        self.assertTrue(np.all(hidden == hidden[0, 0]))
        self.assertFalse(self.overlay.line_actor.GetVisibility())
        self.assertFalse(self.overlay.silhouette_actor.GetVisibility())
        self.assertFalse(self.overlay.dimmed_actor.GetVisibility())
        self.actor.VisibilityOn()
        self.canvas.render()
        restored = self.canvas.screenshot()
        self.assertTrue(self.overlay.line_actor.GetVisibility())
        np.testing.assert_array_equal(restored, initial)

    def test_linework_reprojects_in_perspective_and_with_dark_canvas(self):
        self.canvas.set_background('#19202b')
        self.canvas.disable_parallel_projection()
        self.canvas.camera.position = (1., 2., 23.)
        self.canvas.camera.focal_point = (0., 0., 0.)
        picture = self.render('wireframe_hidden', 65)
        self.assertGreater((picture[..., 2] > 120).sum(), 250)
        self.assertLess((picture[..., 2] > 120).sum(), 16_000)
        self.assertFalse(self.overlay._parallel)
        self.canvas.enable_parallel_projection()
        self.overlay.sync_camera()
        self.assertTrue(self.overlay._parallel)


if __name__ == '__main__':
    unittest.main()
