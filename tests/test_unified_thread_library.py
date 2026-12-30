"""Model and serialize qualified Unified inch thread designations."""
import unittest

import build123d as cad

from UI.model.solid_details import thread_cylinder, thread_face, thread_span
from UI.model.thread_library import group_thread_sizes, match_library_thread, thread_definition


def cylindrical_face(body, *, internal=False):
    for face in body.faces():
        if face.geom_type == cad.GeomType.CYLINDER and thread_cylinder(face)[2] == internal:
            return face
    raise AssertionError('No cylinder with expected orientation')


class UnifiedThreadLibraryTest(unittest.TestCase):
    def test_inch_geometry_and_series_are_distinct(self):
        for size in ('#10', '1/4', '3/8'):
            profiles = group_thread_sizes('unified_inch')[size]
            expected = ['UNC', 'UNF'] if size == '#10' else ['UNC', 'UNF', 'UNEF']
            self.assertEqual([p.family for p in profiles], expected)
            coarse, fine = profiles[:2]
            self.assertEqual((coarse.family, fine.family), ('UNC', 'UNF'))
            self.assertEqual(coarse.diameter, fine.diameter)
            self.assertGreater(coarse.pitch, fine.pitch)
        quarter = thread_definition('unified_inch', '1/4-20 UNC')
        self.assertAlmostEqual(quarter.diameter, 6.35)
        self.assertAlmostEqual(quarter.pitch, 1.27)
        self.assertEqual(match_library_thread('unified_inch', quarter.diameter, False).size, '1/4')
        with self.assertRaisesRegex(ValueError, 'supported.*thread'):
            thread_definition('iso_metric', 'not-an-iso-metric-designation')
        with self.assertRaisesRegex(ValueError, 'basic profile'):
            quarter.blank_range(False, '2A')

    def test_native_unified_modeled_thread_on_internal_and_external_stock(self):
        for designation in ('1/4-20 UNC', '1/4-28 UNF'):
            profile = thread_definition('unified_inch', designation)
            for internal in (False, True):
                with self.subTest(designation=designation, internal=internal):
                    diameter = profile.blank_range(internal)[0 if internal else 1]
                    core = cad.Cylinder(diameter / 2, 9.)
                    stock = cad.Box(15., 15., 9.).cut(core) if internal else core
                    face = cylindrical_face(stock, internal=internal)
                    _, _, _, _, side, pitch, depth, _ = thread_span(
                        face, None, None, .5, 6., designation=designation, standard='unified_inch')
                    self.assertEqual(side, internal)
                    self.assertAlmostEqual(pitch, profile.pitch)
                    self.assertAlmostEqual(depth, profile.cutting_depth(diameter, internal))
                    result = thread_face(stock, face, None, None, .5, 6.,
                                         designation=designation, standard='unified_inch')
                    self.assertTrue(result.is_valid)
                    self.assertEqual(len(result.solids()), 1)
                    self.assertGreater(stock.volume - result.volume, 1.)
                    self.assertTrue(any(f.geom_type == cad.GeomType.BSPLINE for f in result.faces()))
