"""Native two-map viewport proof including mesh identity and geographic seams."""
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.finish_rendering import set_finish_texture
from UI.model.viewport_actor_mirror import copy_viewport_property
from UI.main.planar_pattern_layer import build_planar_pattern_layer, _pack
from UI.model.planar_appearance_pattern import PlanarPatternFrame


FRAME = PlanarPatternFrame((0., 0., 0.), (1., 0., 0.), (0., 1., 0.))


def rectangle_mesh():
    mesh = pv.PolyData(np.asarray([[-32., -16., 0.], [0., -16., 0.], [0., 16., 0.],
                                  [-32., 16., 0.], [32., -16., 0.], [32., 16., 0.]]),
                       faces=[3, 0, 1, 2, 3, 0, 2, 3, 3, 1, 4, 5, 3, 1, 5, 2])
    mesh.point_data['Normals'] = np.tile([0., 0., 1.], (6, 1)).astype(np.float32)
    mesh.point_data.active_normals_name = 'Normals'
    mesh.cell_data['face_id'] = [2, 2, 20, 20]
    mesh.cell_data['original_cell_ids'] = [3, 5, 6, 9]
    mesh.cell_data['rgb'] = np.tile([168, 127, 82], (4, 1)).astype(np.uint8)
    return mesh


def pattern(pitch=4., angle=0.):
    return FRAME, {'kind':'stripes','pitch_mm':pitch,'angle_deg':angle,'strength':88}


class PlanarPatternLayerTest(unittest.TestCase):
    def test_atlas_budget_and_deterministic_non_overlapping_slots(self):
        sizes = [(3, 3), (128, 90), (110, 90), (60, 178), (59, 179)]
        shape, slots = _pack(sizes, limit=384)
        self.assertEqual((shape,slots), _pack(sizes, limit=384))
        mask = np.zeros(shape[::-1], bool)
        for index, (w,h) in enumerate(sizes):
            x,y = slots[index]
            target = mask[y:y+h,x:x+w]
            self.assertEqual(target.shape,(h,w))
            self.assertFalse(np.any(target))
            target[:]=True
        with self.assertRaisesRegex(ValueError,'Too many planar pattern pixels'):
            _pack([(250,250)]*4, limit=384)

    def test_native_uv_layer_does_not_reorder_cells_or_mutate_seed_arrays(self):
        original = rectangle_mesh()
        copy, orm, albedo = build_planar_pattern_layer(original, {20:(33,26)}, {20:pattern()})
        self.assertIsNone(original.active_texture_coordinates)
        self.assertEqual(original.n_points,6)
        self.assertEqual(copy.n_points,8)
        self.assertEqual(copy.GetPointData().GetNormals().GetName(),'Normals')
        for attr in original.cell_data.keys():
            np.testing.assert_array_equal(copy.cell_data[attr],original.cell_data[attr])
        old, new = (m.points[m.faces.reshape((-1,4))[:,1:]] for m in (original,copy))
        np.testing.assert_array_equal(old,new)
        self.assertFalse(orm.GetUseSRGBColorSpace())
        self.assertTrue(albedo.GetUseSRGBColorSpace())
        self.assertEqual(orm.GetInput().GetDimensions(),albedo.GetInput().GetDimensions())
        self.assertEqual(build_planar_pattern_layer(original,{}, {11:pattern()}), (original,None,None))

    def test_multiple_actors_register_both_texture_references(self):
        copy, orm, albedo = build_planar_pattern_layer(rectangle_mesh(), {}, {20:pattern()})
        source, target = vtkActor(), vtkActor()
        set_finish_texture(source,orm,enabled=True,albedo=albedo)
        initial = (orm.GetReferenceCount(),albedo.GetReferenceCount())
        for _ in range(2):
            copy_viewport_property(target.GetProperty(),source.GetProperty())
            self.assertEqual(target.GetProperty().GetTexture('materialTex'),orm)
            self.assertEqual(target.GetProperty().GetTexture('albedoTex'),albedo)
            self.assertEqual((orm.GetReferenceCount(),albedo.GetReferenceCount()),tuple(n+1 for n in initial))
        set_finish_texture(source,orm,enabled=False,albedo=albedo)
        copy_viewport_property(target.GetProperty(),source.GetProperty())
        self.assertEqual((orm.GetReferenceCount(),albedo.GetReferenceCount()),tuple(n-1 for n in initial))

    def test_native_millimeter_pitch_angle_and_neighbor_pixels(self):
        mesh = rectangle_mesh()
        plotter = pv.Plotter(off_screen=True,window_size=(640,320),lighting=None)
        self.addCleanup(plotter.close)
        plotter.set_background('black')
        mapper, actor = vtkPolyDataMapper(), vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetInterpolationToPBR()
        prop.SetRoughness(1.)
        prop.SetMetallic(1.)
        mapper.SetScalarModeToUseCellFieldData()
        mapper.SetColorModeToDirectScalars()
        mapper.SelectColorArray('rgb')
        mapper.ScalarVisibilityOn()
        plotter.renderer.AddActor(actor)
        plotter.add_light(pv.Light(position=(0.,0.,64.), focal_point=(0.,0.,0.), positional=False,intensity=1.6))
        plotter.camera_position=[(0.,0.,64.),(0.,0.,0.),(0.,1.,0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale=16.
        neighbor = []
        for pitch,angle,axis,periods in ((4.,0.,0,6),(8.,0.,0,3),(4.,90.,1,6)):
            layer, orm, albedo = build_planar_pattern_layer(mesh, {20:(33,26)}, {20:pattern(pitch,angle)})
            mapper.SetInputData(layer)
            set_finish_texture(actor,orm,enabled=True,albedo=albedo)
            plotter.render()
            px = plotter.screenshot()[:,:,0].astype(float)
            center = px[40:280,360:600]  # 24 mm square
            amplitudes=[]
            for dim in (axis, 1-axis):
                profile = center.mean(dim)
                spectrum = np.abs(np.fft.rfft(profile-profile.mean()))
                if dim==axis:
                    self.assertEqual(np.argmax(spectrum),periods)
                amplitudes.append(spectrum[periods])
            self.assertGreater(amplitudes[0],amplitudes[1]*2.5)
            neighbor.append(px[40:280,40:280])
        np.testing.assert_array_equal(neighbor[0],neighbor[1])
        np.testing.assert_array_equal(neighbor[0],neighbor[2])


if __name__ == '__main__':
    unittest.main()
