from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.finish_rendering import build_finish_layer, face_finish_keys, set_finish_texture
from UI.model.appearance_finish import validate_appearance_finish


def _flat_display_mesh():
    mesh = pv.PolyData(
        np.array([[-2., -1., 0.], [0., -1., 0.], [0., 1., 0.], [-2., 1., 0.],
                  [2., -1., 0.], [2., 1., 0.]]),
        faces=[3, 0, 1, 2, 3, 0, 2, 3, 3, 1, 4, 5, 3, 1, 5, 2],
    )
    mesh.point_data['Normals'] = np.tile([0., 0., 1.], (6, 1)).astype(np.float32)
    mesh.point_data.active_normals_name = 'Normals'
    mesh.cell_data['face_id'] = [3, 3, 11, 11]
    mesh.cell_data['original_cell_ids'] = [7, 19, 25, 31]
    mesh.cell_data['AppearanceTestRGB'] = np.tile([168, 127, 82], (4, 1)).astype(np.uint8)
    return mesh


class FinishLayerTests(unittest.TestCase):
    def test_validates_both_integer_percentages(self):
        self.assertEqual(validate_appearance_finish({'roughness': 5, 'metalness': 100}),
                         {'roughness': 5, 'metalness': 100})
        for invalid in (None, {}, {'roughness': 5}, {'roughness': True, 'metalness': 30},
                        {'roughness': 5, 'metalness': 101}, {'roughness': 5.0, 'metalness': 30}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_appearance_finish(invalid)

    def test_explicit_face_overrides_and_shared_face_do_not_leak_body_finish(self):
        self.assertEqual(face_finish_keys(
            [0, 0, -1, 1], {0: {'roughness': 17, 'metalness': 2}},
            {0: {'color': '#FF00FF'}, 3: {'finish': {'roughness': 90, 'metalness': 40}}}),
            {1: (17, 2), 3: (90, 40)})

    def test_seam_split_preserves_original_mesh_normals_and_cell_arrays(self):
        mesh = _flat_display_mesh()
        original_faces = mesh.faces.copy()
        layer, texture = build_finish_layer(mesh, {11: (10, 90)})
        self.assertIsNotNone(texture)
        self.assertIsNone(mesh.active_texture_coordinates)
        self.assertEqual(mesh.n_points, 6)
        self.assertEqual(layer.n_points, 8)
        np.testing.assert_array_equal(mesh.faces, original_faces)
        np.testing.assert_allclose(
            layer.points[layer.faces.reshape(-1, 4)[:, 1:]],
            mesh.points[original_faces.reshape(-1, 4)[:, 1:]],
        )
        self.assertEqual(layer.point_data.active_normals_name, 'Normals')
        np.testing.assert_array_equal(layer.point_data['Normals'], np.tile([0., 0., 1.], (8, 1)))
        for name in mesh.cell_data.keys():
            np.testing.assert_array_equal(mesh.cell_data[name], layer.cell_data[name])
        self.assertEqual(build_finish_layer(mesh, {99: (10, 90)}), (mesh, None))

    def test_native_stock_pbr_distinguishes_finishes_with_cell_rgb_and_clears(self):
        mesh = _flat_display_mesh()
        plotter = pv.Plotter(off_screen=True, window_size=(400, 200), lighting=None)
        self.addCleanup(plotter.close)
        plotter.set_background('black')
        actor, mapper = vtkActor(), vtkPolyDataMapper()
        actor.SetMapper(mapper)
        mapper.SetScalarModeToUseCellFieldData()
        mapper.SetColorModeToDirectScalars()
        mapper.SelectColorArray('AppearanceTestRGB')
        mapper.ScalarVisibilityOn()
        actor.GetProperty().SetInterpolationToPBR()
        plotter.renderer.AddActor(actor)
        plotter.add_light(pv.Light(position=(0., 0., 8.), focal_point=(0., 0., 0.),
                                   positional=False, intensity=1.6))
        plotter.camera_position = [(0., 0., 8.), (0., 0., 0.), (0., 1., 0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 1.1

        def sample(dataset, texture, enabled):
            mapper.SetInputData(dataset)
            set_finish_texture(actor, texture, enabled=enabled)
            plotter.render()
            image = plotter.screenshot().astype(int)
            return np.array([np.median(image[95:106, x-5:x+6, :3], axis=(0, 1)) for x in (125, 275)])

        baseline = sample(mesh, None, False)
        left, right = (8, 0), (78, 86)
        layer, texture = build_finish_layer(mesh, {3: left, 11: right})
        rendered = sample(layer, texture, True)
        flipped, flipped_texture = build_finish_layer(mesh, {3: right, 11: left})
        reversed_render = sample(flipped, flipped_texture, True)
        self.assertGreater(np.max(abs(rendered[0] - rendered[1])), 10)
        np.testing.assert_allclose(rendered, reversed_render[::-1], atol=2)
        for different in ((right[0], left[1]), (left[0], right[1])):
            mixed, mixed_texture = build_finish_layer(mesh, {3: left, 11: different})
            resolved = sample(mixed, mixed_texture, True)
            self.assertGreater(np.max(abs(resolved[0] - resolved[1])), 7)
        np.testing.assert_allclose(sample(layer, texture, False), baseline, atol=2)
        self.assertIsNone(actor.GetProperty().GetTexture('materialTex'))


if __name__ == '__main__':
    unittest.main()
