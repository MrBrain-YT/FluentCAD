"""Measure exact overlaps without confusing touching edges with shared faces."""
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import build123d as cad
from OCP.Standard import Standard_Failure

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.interference import InterferenceBody, InterferenceProbe


def box(index, center, size=2.):
    return InterferenceBody(index, f'Body {index + 1}', cad.Pos(*center) * cad.Box(size, size, size))


def results(targets, *, coincident=False):
    probe = InterferenceProbe(targets, include_coincident=coincident)
    if probe.setup_issues:
        raise AssertionError(probe.setup_issues)
    rows = list(probe.checks())
    if issues := [row.issue for row in rows if row.issue]:
        raise AssertionError(issues)
    return [row.result for row in rows if row.result]


class InterferenceGeometryTest(unittest.TestCase):
    def test_one_pair_can_have_both_overlap_and_coincident_surfaces(self):
        pair = box(1, (0., 0., 0.)), box(2, (1.5, 0., 0.))
        overlap, = results(pair, coincident=True)
        self.assertAlmostEqual(overlap.volume_mm3, 2.)
        self.assertAlmostEqual(overlap.contact_area_mm2, 4.)
        self.assertEqual(len(overlap.faces), 4)
        self.assertEqual(results(pair)[0].contact_area_mm2, 0.)

    def test_optional_contact_failure_does_not_discard_exact_overlap(self):
        probe = InterferenceProbe((box(0, (0., 0., 0.)), box(1, (1.5, 0., 0.))), include_coincident=True)

        def fail(*_):
            raise RuntimeError('test face kernel failure')

        probe._intersect_faces = fail
        check, = probe.checks()
        self.assertAlmostEqual(check.result.volume_mm3, 2.)
        self.assertIn('test face kernel failure', check.issue.message)

    def test_exact_overlap_and_containment_return_actual_solid_geometry(self):
        pair = box(8, (0., 0., 0.)), box(4, (1.5, 0., 0.))
        overlap, = results(pair)
        self.assertEqual(overlap.kind, 'overlap')
        self.assertEqual(overlap.key, (4, 8))
        self.assertAlmostEqual(overlap.volume_mm3, 2.)
        self.assertAlmostEqual(overlap.solid.volume, 2.)
        self.assertAlmostEqual(pair[0].solid.volume, 8.)
        inner = box(11, (0., 0., 0.), size=1.)
        contained, = results((pair[0], inner))
        self.assertAlmostEqual(contained.volume_mm3, 1.)

    def test_shared_face_is_optional_and_edge_or_vertex_does_not_count(self):
        base = box(0, (0., 0., 0.))
        adjacent = box(1, (2., .5, 0.))
        self.assertEqual(results((base, adjacent)), [])
        contact, = results((base, adjacent), coincident=True)
        self.assertEqual(contact.kind, 'coincident')
        self.assertEqual(contact.volume_mm3, 0.)
        self.assertEqual(len(contact.faces), 1)
        self.assertAlmostEqual(contact.contact_area_mm2, 3.)
        for center in ((2., 2., 0.), (2., 2., 2.), (2.01, 0., 0.)):
            with self.subTest(center=center):
                self.assertEqual(results((base, box(5, center)), coincident=True), [])

    def test_axis_sweep_filters_spaced_bodies_and_preserves_a_true_overlap(self):
        assembly = [box(i, (0., 10. * i, 0.)) for i in range(65)]
        assembly.extend((box(65, (0., 1.5, 0.)), box(66, (30., 0., 0.))))
        probe = InterferenceProbe(reversed(assembly))
        self.assertEqual(probe.total_pairs, 67 * 66 // 2)
        self.assertEqual(list(probe.candidate_keys()), [(0, 65)])
        row, = probe.checks()
        self.assertAlmostEqual(row.result.volume_mm3, 2.)

    def test_aabb_overlap_does_not_count_without_real_solid_intersection(self):
        first = InterferenceBody(2, 'Round A', cad.Cylinder(2., 3.))
        second = InterferenceBody(3, 'Round B', cad.Pos(3., 3., 0.) * cad.Cylinder(2., 3.))
        probe = InterferenceProbe((first, second), include_coincident=True)
        self.assertEqual(list(probe.candidate_keys()), [(2, 3)])
        row, = probe.checks()
        self.assertIsNone(row.issue)
        self.assertIsNone(row.result)

    def test_coincident_cylindrical_face_reports_actual_surface_area(self):
        shaft = InterferenceBody(0, 'Shaft', cad.Cylinder(2., 4.))
        sleeve = InterferenceBody(1, 'Sleeve', cad.Cylinder(4., 4.) - cad.Cylinder(2., 5.))
        match, = results((shaft, sleeve), coincident=True)
        self.assertAlmostEqual(match.contact_area_mm2, 2 * math.pi * 2. * 4.)
        self.assertEqual(match.faces[0].geom_type, cad.GeomType.CYLINDER)

    def test_kernel_error_is_not_an_empty_interference_result(self):
        probe = InterferenceProbe([box(0, (0., 0., 0.)), box(1, (1., 0., 0.)), box(2, (2., 0., 0.))])
        good = probe._check
        def fail_first(first, second):
            if (first.target.identity, second.target.identity) == (0, 1):
                raise Standard_Failure('Boolean failed.')
            return good(first, second)
        with patch.object(probe, '_check', side_effect=fail_first):
            checks = {row.key: row for row in probe.checks()}
        self.assertEqual(checks[0, 1].issue.names, ('Body 1', 'Body 2'))
        self.assertIn('Boolean failed.', checks[0, 1].issue.message)
        self.assertIsNone(checks[0, 1].result)
        self.assertAlmostEqual(checks[1, 2].result.volume_mm3, 4.)

    def test_duplicate_identity_is_rejected(self):
        body = box(0, (0., 0., 0.))
        with self.assertRaises(ValueError):
            InterferenceProbe([body, body])


if __name__ == '__main__':
    unittest.main()
