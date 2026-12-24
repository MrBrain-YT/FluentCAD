"""Accuracy and ambiguity bounds for selecting an old analytically trimmed rim."""

import math
import unittest

import build123d as cad
import numpy as np

from UI.model.conic_screen_pick import screen_edge_segments, unique_screen_edge


def shift_projection(point):
    x, y, z = point
    depth = 1. + .03 * x + .012 * y
    return (1400. * x / depth + 420., 1200. * y / depth - 100., .45 + .001 * z)


def point_distances(points, path):
    delta = np.diff(path, axis=0)
    numerators = np.sum((points[:, None] - path[None, :-1]) * delta[None, :], axis=2)
    denominator = np.sum(delta * delta, axis=1)
    fractions = np.divide(numerators, denominator, where=denominator > 1.e-20,
                          out=np.zeros_like(numerators)).clip(0, 1)
    closest = path[None, :-1] + fractions[:, :, None] * delta[None, :]
    return np.min(np.linalg.norm(points[:, None] - closest, axis=2), axis=1)


class ConicScreenPickTest(unittest.TestCase):
    def test_long_ellipse_at_zoom_beats_uniform_sixty_four_chords_at_true_rim(self):
        edge = cad.Edge.make_ellipse(13., 3.2, start_angle=316., end_angle=487.)
        path = screen_edge_segments(edge, shift_projection)
        self.assertIsNotNone(path)
        # Compare against many independent analytic stations, not those
        # chosen by the adaptive sampler under test.
        from UI.model.curve_spans import native_curve

        curve, lo, hi = native_curve(edge)
        positions = [curve.Value(s).Coord() for s in np.linspace(lo, hi, 1207)]
        truth = np.array([shift_projection(point)[:2] for point in positions])
        exact_distances = point_distances(truth, path)
        self.assertLess(float(exact_distances.max()), .27)
        coarse = np.array([shift_projection(curve.Value(s).Coord())[:2] for s in np.linspace(lo, hi, 65)])
        coarse_error = point_distances(truth, coarse)
        self.assertGreater(float(coarse_error.max()), .7)
        target = truth[int(np.argmax(coarse_error))]
        self.assertEqual(unique_screen_edge([(42, path)], target, tolerance=.4), 42)
        self.assertIsNone(unique_screen_edge([(42, coarse)], target, tolerance=.4))

    def test_screen_closure_stays_closed_and_is_not_its_chord(self):
        circle = cad.Edge.make_circle(3.)
        path = screen_edge_segments(circle, lambda p: (50. * p[0], 50. * p[1], .1))
        self.assertGreater(len(path), 32)
        np.testing.assert_allclose(path[0], path[-1], atol=1.e-12)
        self.assertIsNone(unique_screen_edge([(10, path)], (0., 0.)))
        self.assertEqual(unique_screen_edge([(10, path)], (0., 150.)), 10)

    def test_bad_projection_clipping_and_budget_are_not_silently_substituted(self):
        arc = cad.Edge.make_circle(4., start_angle=0., end_angle=120.)
        for projection in (lambda p: (math.nan, p[1], .3),
                           lambda p: (p[0], p[1], 1.1),
                           lambda p: (p[0], p[1], .2 if p[0] > 0 else -.1),
                           lambda p: (p[0], p[1])):
            with self.subTest(projection=projection):
                self.assertIsNone(screen_edge_segments(arc, projection))
        self.assertIsNone(screen_edge_segments(arc, lambda p: (1.e6*p[0], 1.e6*p[1], .3), maximum=32))
        self.assertIsNone(screen_edge_segments(arc, shift_projection, tolerance=0.))
        spline = cad.Edge.make_bezier((0., 0., 0.), (3., 4., 1.), (10., 0., 0.))
        self.assertIsNone(screen_edge_segments(spline, shift_projection))

    def test_invalid_cursor_or_bad_preview_shape_cannot_fabricate_a_hit(self):
        line = cad.Edge.make_line((0., 0., 0.), (4., 0., 0.))
        projection = lambda point: (point[0] * 20., point[1] * 20., .6)
        path = screen_edge_segments(line, projection)
        np.testing.assert_array_equal(path, [[0., 0.], [80., 0.]])
        for cursor in ((), (3.,), (3., 1., 4.), (float('nan'), 0.), (float('inf'), 0.)):
            self.assertIsNone(unique_screen_edge([(12, path)], cursor))
        broken = [(9, [0., 0.]), (10, [[0., 0., 0.], [10., 0., 0.]]),
                  (11, [[0., 0.], [np.nan, 0.]]), (25, [[0., 0.]])]
        self.assertIsNone(unique_screen_edge(broken, (25., 0.)))
        self.assertEqual(unique_screen_edge(broken + [(12, path)], (25., 0.)), 12)
        self.assertIsNone(unique_screen_edge([(12, path)], (25., 0.), clearance=-1.))
        self.assertIsNone(screen_edge_segments(line, projection, tolerance=np.nan))
        self.assertIsNone(screen_edge_segments(line, projection, maximum=9.5))

    def test_overlap_tie_refuses_to_guess_and_cursor_moves_make_pick_unique(self):
        lower = np.array([[0., 0.], [30., 0.]])
        upper = np.array([[0., 8.], [30., 8.]])
        choices = [(7, lower), (19, upper), (31, None)]
        for order in (choices, list(reversed(choices))):
            self.assertIsNone(unique_screen_edge(order, (15., 4.)))
            self.assertIsNone(unique_screen_edge(order, (15., 4.4)))
            self.assertEqual(unique_screen_edge(order, (15., 2.)), 7)
            self.assertEqual(unique_screen_edge(order, (15., 7.)), 19)
            self.assertIsNone(unique_screen_edge(order, (15., 22.)))
        self.assertIsNone(unique_screen_edge([(1, lower), (2, lower.copy())], (15., 0.)))


if __name__ == '__main__':
    unittest.main()
