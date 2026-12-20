"""Cubic section fits certify between-vertex deviation and reopen as native NURBS."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from scipy.interpolate import BSpline
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.document_mesh_section import mesh_section_features
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mesh_section_fit import SectionFitRequest, fit_mesh_section_curve
from UI.model.nurbs import nurbs_curve_from_data
from UI.model.snapshot import load_snapshot, save_snapshot


def contour(width=12., *, origin=(0., 0.)):
    # Nonuniform spacing and inflection: the certificate must bound all
    # source chords, not only the selected vertices or fitted stations.
    t = np.linspace(0., 1., 43) ** 1.65
    return np.column_stack((width*t, 1.8*np.sin(2.2*np.pi*t) + .3*t)) + origin


class MeshSplineFitTest(unittest.TestCase):
    def test_native_curve_matches_preview_and_certified_distance_between_every_pair(self):
        for origin in ((0., 0.), (100000., -250000.)):
            with self.subTest(origin=origin):
                xy = contour(origin=origin)
                fit = fit_mesh_section_curve(xy, 0, len(xy)-1, 'spline', .085)
                self.assertEqual(fit.points[0], tuple(xy[0]))
                self.assertEqual(fit.points[-1], tuple(xy[-1]))
                self.assertGreater(fit.deviation, 0.)
                self.assertLessEqual(fit.deviation, .085)
                self.assertLess(len(fit.points), len(xy))
                points = np.column_stack((fit.points, np.zeros(len(fit.points))))
                spline = BSpline(fit.knots, points, 3)
                native = nurbs_curve_from_data(points, 3, fit.knots, np.ones(len(points)))
                t = np.r_[0., np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
                t /= t[-1]
                worst = 0.
                for i in range(len(xy)-1):
                    along = np.linspace(0., 1., 101)
                    values = t[i] + along*(t[i+1]-t[i])
                    reference = (1.-along[:, None])*xy[i] + along[:, None]*xy[i+1]
                    curve = spline(values)[:, :2]
                    worst = max(worst, float(np.linalg.norm(curve-reference, axis=1).max()))
                    self.assertTrue(np.all(np.diff(curve[:, 0]) >= 0.))
                    np.testing.assert_allclose(native.Value(float(values[41])).Coord()[:2], curve[41], atol=1e-8)
                self.assertLessEqual(worst, fit.deviation + 1.e-9)
                self.assertGreater(worst, .005)

    def test_spline_connects_to_neighboring_lines_in_a_real_solid_profile(self):
        x = np.linspace(0., 9., 29)
        curve = np.column_stack((x, 7. + np.sin(x*.55)))
        xy = np.vstack((curve, [9., 0.], [0., 0.], curve[0]))
        k = len(curve)-1
        requests = [SectionFitRequest(0, 0, k, 'spline', .05),
                    SectionFitRequest(0, k, k+1, 'line', .01),
                    SectionFitRequest(0, k+1, k+2, 'line', .01),
                    SectionFitRequest(0, k+2, 0, 'line', .01)]
        datum, sketch = mesh_section_features('Section with spline', 'XY', 0., (xy,), requests=requests)
        entity, n, _, p = sketch.parameters['entities'][1:]
        self.assertEqual(entity['type'], 'nurbs')
        self.assertEqual(entity['points'][0], p['points'][-1])
        self.assertEqual(entity['points'][-1], n['points'][0])
        graph = FeatureGraph([datum, sketch])
        profile, = graph.results[sketch.id].profiles
        self.assertTrue(any(x.geom_type == cad.GeomType.BSPLINE for x in profile.edges()))
        solid = Feature.create('Extrude spline profile', 'extrude', {'distance': 3.}, sketch.id)
        built = graph.inserting(len(graph.features), [solid])
        controls = [sketch.parameters['points'][name] for name in entity['points']]
        spline = BSpline(entity['knots'], controls, 3)
        nodes, weights = np.polynomial.legendre.leggauss(4)
        knots = np.unique(entity['knots'])
        area = sum((b-a)/2. * np.dot(weights, spline((a+b)/2. + nodes*(b-a)/2.)[:, 1]
                                    * spline.derivative()((a+b)/2. + nodes*(b-a)/2.)[:, 0])
                   for a, b in zip(knots, knots[1:]))
        precise = GProp_GProps()
        BRepGProp.VolumeProperties_s(built.latest_solid.wrapped, precise, 1.e-10, True, False)
        # OCCT surface integration for the extruded NURBS is numerical.
        # Compare with independent exact-per-span Gauss quadrature.
        self.assertAlmostEqual(precise.Mass(), area * 3., delta=area * 3.e-5)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'spline-section.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), built.to_data())

    def test_turnback_tight_tolerance_and_degenerate_inputs_are_refused(self):
        source = contour()
        with self.assertRaisesRegex(ValueError, 'cannot meet this tolerance'):
            fit_mesh_section_curve(source, 0, len(source)-1, 'spline', .000001)
        backward = np.array(((0.,0.), (2.,1.), (1.,2.), (3.,1.), (4.,0.)))
        with self.assertRaisesRegex(ValueError, 'without turning back'):
            fit_mesh_section_curve(backward, 0, 4, 'spline', 10.)
        with self.assertRaisesRegex(ValueError, '3–512'):
            fit_mesh_section_curve(source, 0, 1, 'spline', .1)
