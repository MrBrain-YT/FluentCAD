"""Section configuration and accurate displayed caps are independent of CAD history."""
from dataclasses import replace
import math
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.section_analysis import SectionBook, SectionParameters, SectionPlane
from UI.model.section_cap import SectionCap, section_hatch


class SectionDefinitionTest(unittest.TestCase):
    def test_selected_axes_are_orthogonal_and_rotation_and_flip_are_independent(self):
        basis = SectionPlane((1, 2, 3), (0, 0, 2), (3, 0, 2))
        options = SectionParameters(offset=5., angle_x=90., angle_y=30.)
        cut = options.orient(basis)
        flipped = replace(options, flip=True).orient(basis)
        np.testing.assert_allclose(cut.normal, (0.5, -math.sqrt(3) / 2, 0.), atol=1e-10)
        np.testing.assert_allclose(np.cross(cut.x_axis, cut.y_axis), cut.normal, atol=1e-10)
        np.testing.assert_allclose(cut.origin, np.array(basis.origin) + 5. * np.asarray(cut.normal))
        self.assertEqual(flipped.origin, cut.origin)
        np.testing.assert_allclose(flipped.retained_normal, -np.asarray(cut.retained_normal))
        points = np.asarray(cut.origin) + np.asarray([cut.normal, -np.asarray(cut.normal)])
        np.testing.assert_allclose(cut.depth(points), (-1., 1.))
        np.testing.assert_allclose(flipped.depth(points), (1., -1.))

    def test_named_cuts_serialize_update_hide_and_remove_without_mutating_previous_state(self):
        first = SectionBook().add(SectionPlane.principal('XY'), SectionParameters(offset=1.5))
        second = first.add(SectionPlane.principal('YZ'), SectionParameters(color_mode='custom', color='#AA2244'))
        selected = second.visible
        self.assertEqual(selected.name, 'Section 2')
        self.assertEqual(selected.settings.color, '#aa2244')
        self.assertEqual(SectionBook.load(second.serialize()), second)
        self.assertEqual(first.visible.name, 'Section 1')
        with self.assertRaises(ValueError):
            second.editing(selected.identity, name='section 1')
        changed = second.editing(selected.identity, name='Side cut', settings=replace(selected.settings, hatch=False))
        self.assertEqual(changed.visible.name, 'Side cut')
        self.assertFalse(changed.visible.settings.hatch)
        self.assertEqual(second.visible, selected)
        old_id = first.visible.identity
        self.assertIsNone(changed.set_visible(selected.identity, False).visible)
        self.assertEqual(changed.set_visible(old_id).visible, first.visible)
        self.assertIsNone(changed.remove(selected.identity).visible)

    def test_invalid_nonfinite_corrupt_or_unbounded_options_are_rejected(self):
        with self.assertRaises(ValueError):
            SectionPlane((0., 0., 0.), (0, 0, 1), (0, 0, 1))
        with self.assertRaises(ValueError):
            SectionPlane.load({'origin': (0., float('nan'), 0.)})
        for malformed in ({'offset': float('nan')}, {'offset': 10 ** 400}, {'flip': 0},
                          {'angle_x': 362.}, {'color': 'transparent'}, {'color_mode': ['body']}):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                SectionParameters.load(malformed)
        for malformed in ({'active': []}, {'active': 'old'}, {'entries': 'Sections'}, {'entries': [None]}):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                SectionBook.load(malformed)


class SectionCapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.part = cad.Box(20, 15, 8) - cad.Cylinder(3, 10)
        cls.mesh = b123d_to_pro_mesh(cls.part)

    def test_cap_uses_existing_mesh_and_excludes_the_through_hole(self):
        pipeline = SectionCap()
        self.assertTrue(pipeline.update_source(self.mesh))
        self.assertFalse(pipeline.update_source(self.mesh))
        before = self.mesh.copy()
        plane = SectionParameters(offset=1.).orient(SectionPlane.principal('XY'))
        cap = pipeline.cap(plane)
        np.testing.assert_allclose(cap.points[:, 2], 1.)
        self.assertAlmostEqual(cap.area, 300. - math.pi * 9., delta=.03)
        self.assertIs(cap, pipeline.cap(plane))
        self.assertEqual(self.mesh, before)
        self.assertAlmostEqual(self.part.volume, (300. - math.pi * 9.) * 8.)
        out = SectionParameters(offset=6.).orient(SectionPlane.principal('XY'))
        self.assertIsNone(pipeline.cap(out))
        below = SectionParameters(offset=-1., flip=True).orient(SectionPlane.principal('XY'))
        np.testing.assert_allclose(pipeline.cap(below).points[:, 2], -1.)

    def test_hatch_is_clipped_to_cap_and_never_draws_through_bore(self):
        pipe = SectionCap()
        pipe.update_source(self.mesh)
        plane = SectionParameters().orient(SectionPlane.principal('XY'))
        hatch = section_hatch(pipe.cap(plane), plane, max_lines=24)
        self.assertGreater(hatch.n_lines, 12)
        np.testing.assert_allclose(hatch.points[:, 2], 0.)
        lines = hatch.lines.reshape(-1, 3)
        ends = hatch.points[lines[:, 1:]]
        midpoints = np.mean(ends, axis=1)
        self.assertTrue(np.all(np.linalg.norm(midpoints[:, :2], axis=-1) >= 2.98))
        self.assertTrue(np.all(np.abs(midpoints[:, 0]) <= 10.))
        self.assertTrue(np.all(np.abs(midpoints[:, 1]) <= 7.5))

    def test_open_surfaces_do_not_generate_false_solid_caps(self):
        source = pv.Plane()
        pipe = SectionCap()
        pipe.update_source(source)
        plane = SectionParameters().orient(SectionPlane.principal('XY'))
        self.assertIsNone(pipe.cap(plane))
        pipe.update_source(self.mesh)
        self.assertIsNotNone(pipe.cap(plane))
        pipe.update_source(source)
        self.assertIsNone(pipe.cap(plane))


if __name__ == '__main__':
    unittest.main()
