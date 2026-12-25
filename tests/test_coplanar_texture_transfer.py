"""The same planar recipe footprint survives a change of native chart."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_face_image_texture import _source_image
from UI.model.coplanar_texture_transfer import aligned_coplanar_texture
from UI.model.planar_appearance_pattern import PlanarPatternFrame
from UI.model.planar_image_pattern import image_pattern, import_face_image


class CoplanarTextureTransferTest(TestCase):
    def setUp(self):
        self.source = PlanarPatternFrame((0., 0., 5.), (1., 0., 0.), (0., 1., 0.))
        self.target = PlanarPatternFrame((10., 3., 5.), (0., 1., 0.), (-1., 0., 0.))
        self.recipe = {'kind': 'grid', 'pitch_mm': 3.713, 'angle_deg': 23., 'strength': 57,
                       'offset_x_mm': 2., 'offset_y_mm': .75}

    def test_back_and_forth_rotated_charts_keep_one_world_origin_and_direction(self):
        shifted = aligned_coplanar_texture(self.source, self.target, self.recipe)
        self.assertEqual(shifted['pitch_mm'], 3.713)
        self.assertAlmostEqual(shifted['angle_deg'], -67., places=12)
        self.assertEqual((shifted['offset_x_mm'], shifted['offset_y_mm']), (-2.25, 8.))
        restored = aligned_coplanar_texture(self.target, self.source, shifted)
        self.assertAlmostEqual(restored['angle_deg'], self.recipe['angle_deg'], places=12)
        self.assertEqual({**restored, 'angle_deg': self.recipe['angle_deg']}, self.recipe)

    def test_image_keeps_packed_pixels_width_and_tint_recipe(self):
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'fixture.png'
            _source_image(file)
            recipe = image_pattern(import_face_image(file), width=4.315, x=2., y=.75, angle=-20., strength=68)
        mapped = aligned_coplanar_texture(self.source, self.target, recipe)
        self.assertEqual(mapped['image'], recipe['image'])
        self.assertEqual(mapped['width_mm'], 4.315)
        self.assertEqual(mapped['strength'], 68)
        self.assertAlmostEqual(mapped['angle_deg'], -110.)
        self.assertEqual((mapped['offset_x_mm'], mapped['offset_y_mm']), (-2.25, 8.))

    def test_no_flattening_nonplanar_parallel_offset_or_reversed_tangents(self):
        invalid = [None, PlanarPatternFrame((0., 0., 5.01), (1., 0., 0.), (0., 1., 0.)),
                   PlanarPatternFrame((0., 0., 5.), (1., 0., 0.), (0., -1., 0.)),
                   PlanarPatternFrame((0., 0., 5.), (1., 0., 0.), (0., 0., 1.))]
        for target in invalid:
            with self.subTest(target=target), self.assertRaises(ValueError):
                aligned_coplanar_texture(self.source, target, self.recipe)
