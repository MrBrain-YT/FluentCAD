"""Comparative OCC interference is a pose check, not continuous collision detection."""

import unittest
from unittest.mock import patch

import build123d as cad

from UI.model.interference import Bounds, InterferenceBody, InterferenceProbe
from UI.model.position_interference import PositionOverlapScan


def _boxes(centers):
    return tuple(InterferenceBody(i, f'Body {i}', cad.Pos(x, y, 0.) * cad.Box(10., 10., 10.).solid())
                 for i, (x, y) in enumerate(centers))


def _scan(before, after, groups, moved):
    review = PositionOverlapScan(before, after, groups, moved)
    while review.advance() is not None:
        pass
    return review.report


class PositionInterferenceTest(unittest.TestCase):
    def test_distinct_exact_volumes_and_group_filter(self):
        before = _boxes(((0., 0.), (1., 0.), (8., 0.), (24., 0.), (3., 40.), (3., 41.)))
        after = _boxes(((4., 0.), (5., 0.), (8., 0.), (13., 0.), (3., 40.), (3., 41.)))
        review = _scan(before, after, ((0, 1), (2, 3)), (0, 1))
        rows = {row.key: row for row in review.rows}
        self.assertNotIn((0, 1), rows, 'bodies in one rigid occurrence are never compared')
        self.assertNotIn((2, 3), rows)
        self.assertNotIn((4, 5), rows, 'neither stationary root body was moved')
        self.assertFalse(review.issues)
        self.assertEqual(review.proposed_count, 4)
        self.assertEqual(rows[0, 2].kind, 'increased')
        self.assertAlmostEqual(rows[0, 2].previous_volume, 200.)
        self.assertAlmostEqual(rows[0, 2].proposed_volume, 600.)
        self.assertEqual(rows[0, 3].kind, 'new')
        self.assertAlmostEqual(rows[0, 3].proposed_volume, 100.)
        self.assertAlmostEqual(rows[0, 3].proposed_result.solid.volume, 100.)
        self.assertEqual(rows[1, 3].kind, 'new')
        self.assertAlmostEqual(rows[1, 3].proposed_volume, 200.)

    def test_resolved_reduced_unchanged_and_tangent_contact(self):
        before = _boxes(((0., 0.), (7., 0.), (-6., 0.), (0., 9.), (20., 0.)))
        after = _boxes(((3., 0.), (10., 0.), (-6., 0.), (0., 10.), (20., 0.)))
        report = _scan(before, after, ((0,), (1,)), (0, 1))
        rows = {row.key: row for row in report.rows}
        self.assertEqual(rows[0, 1].kind, 'unchanged')
        self.assertAlmostEqual(rows[0, 1].proposed_volume, 300.)
        self.assertEqual(rows[0, 2].kind, 'reduced')
        self.assertAlmostEqual(rows[0, 2].proposed_volume, 100.)
        self.assertEqual(rows[0, 3].kind, 'cleared')
        self.assertEqual(rows[0, 3].proposed_volume, 0.)
        self.assertIsNone(rows[0, 3].proposed_result)
        self.assertNotIn((1, 4), rows, 'face contact is not positive solid overlap')

    def test_clear_endpoints_do_not_report_the_swept_intersection(self):
        before = _boxes(((-20., 0.), (40., 0.), (0., 0.)))
        after = _boxes(((20., 0.), (40., 0.), (0., 0.)))
        scan = PositionOverlapScan(before, after, ((0,), (1,)), (0,))
        self.assertIsNone(scan.advance())
        self.assertEqual(scan.report.proposed_count, 0)
        self.assertEqual(scan.report.rows, ())
        self.assertIsNone(scan.advance())

    def test_kernel_failure_never_masquerades_as_resolved(self):
        before = _boxes(((0., 0.), (50., 0.), (3., 0.)))
        after = _boxes(((1., 0.), (50., 0.), (3., 0.)))
        with patch.object(InterferenceProbe, '_check', side_effect=RuntimeError('boom')):
            review = _scan(before, after, ((0,), (1,)), (0,))
        self.assertEqual(review.evaluated, 2)
        self.assertEqual(review.rows, ())
        self.assertEqual(len(review.issues), 1)
        self.assertEqual(review.issues[0].names, ('Body 0', 'Body 2'))
        self.assertEqual(review.issues[0].message, 'boom')
        with patch.object(Bounds, 'from_shape', side_effect=ValueError('invalid geometry')):
            failed = _scan(before, after, ((0,), (1,)), (0,))
        self.assertTrue(failed.issues)
        self.assertEqual(failed.rows, ())

    def test_refuses_mixed_identity_or_overlapping_memberships(self):
        before = _boxes(((0., 0.), (6., 0.), (0., 10.)))
        after = _boxes(((2., 0.), (4., 0.), (6., 0.)))
        with self.assertRaisesRegex(ValueError, 'same identified bodies'):
            PositionOverlapScan(before, after[:-1], ((0,), (1,)), (0, 1))
        for groups, moved in ((((0, 1), (1, 2)), (0,)), (((0,), (1,)), ()), (((0,), (1,)), (2,))):
            with self.assertRaisesRegex(ValueError, 'disjoint'):
                PositionOverlapScan(before, after, groups, moved)
