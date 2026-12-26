"""Fit Point routes keep native exact stations and continuous source-frame roll."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.mixed_spatial_path import (
    MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_ARCHIVE, SPLINE_SPATIAL_PATH_END, mixed_spatial_path_references,
)
from UI.model.plane_along_path import PATH_CHAIN, native_path_length, resolve_path_chain
from UI.model.snapshot import load_snapshot, save_snapshot


LEAD = 'inline3d:straight-lead:0'
FIT = 'inline3d:twisted-fit:0'
TAIL = 'inline3d:straight-tail:0'
ROUTE = LEAD, FIT, TAIL
FIT_POINTS = [(0., 0., 0.), (3., 1., 2.), (6., 4., 1.), (10., 4., 3.)]


def design(*, reverse_tail=False):
    curve = cad.Edge.make_spline([cad.Vector(point) for point in FIT_POINTS])
    first = curve.position_at(0.) - 5. * curve.tangent_at(0.)
    last = curve.position_at(1.) + (-4. if reverse_tail else 4.) * curve.tangent_at(1.)
    datum = Feature.create('Original fit path plane', 'datum_plane', {})
    raw = [
        {'id': 'straight-lead', 'kind': 'line', 'points': [list(first), list(FIT_POINTS[0])]},
        {'id': 'twisted-fit', 'kind': 'fit_spline', 'points': [list(value) for value in FIT_POINTS]},
        {'id': 'straight-tail', 'kind': 'line', 'points': [list(FIT_POINTS[-1]), list(last)]},
    ]
    sketch = Feature.create('Original fit route', 'planar_sketch',
                            {'entities': [], 'inline_spatial_curves': raw}, datum.id)
    return FeatureGraph([datum, sketch]), sketch


def station(kind, refs, **measure):
    return Feature.create(f'Transported route {kind}', f'datum_{kind}', {
        'method': f'{kind}_along_path', 'references': refs, PATH_CHAIN: True, **measure,
    })


def _independent_fraction(edge, fraction):
    adaptor = edge.geom_adaptor()
    start, end = adaptor.FirstParameter(), adaptor.LastParameter()
    nodes, weights = np.polynomial.legendre.leggauss(16)

    def integral(a, b):
        result = 0.
        breaks = np.linspace(a, b, 41)
        for low, high in zip(breaks, breaks[1:]):
            scale = (high - low) / 2.
            center = (high + low) / 2.
            for node, weight in zip(nodes, weights):
                datapoint, derivative = gp_Pnt(), gp_Vec()
                adaptor.D1(float(center + node * scale), datapoint, derivative)
                result += scale * weight * derivative.Magnitude()
        return result

    distance = integral(start, end) * fraction
    lo, hi = start, end
    for _ in range(34):
        mid = (lo + hi) / 2.
        if integral(start, mid) < distance:
            lo = mid
        else:
            hi = mid
    point, derivative = gp_Pnt(), gp_Vec()
    adaptor.D1((lo + hi) / 2., point, derivative)
    return point.Coord(), derivative.Normalized().Coord()


class TransportedSpatialPathStationTest(TestCase):
    def witness(self, design_graph, sketch):
        refs = mixed_spatial_path_references(design_graph.results[sketch.id], sketch.id, [TAIL, FIT, LEAD])
        self.assertEqual(tuple(ref['curve'] for ref in refs[:-1]), ROUTE)
        self.assertEqual(refs[-1]['kind'], SPLINE_SPATIAL_PATH_END)
        self.assertEqual(refs[-1]['families'], ['line', 'fit_spline', 'line'])
        self.assertEqual(refs[-1]['first_curve'], LEAD)
        return refs

    def test_spline_middle_matches_independent_quadrature_and_roll_is_continuous_across_joins(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        route, _ = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        a, b, _ = map(native_path_length, route)
        fractions = (.23, .51, .82)
        measures = [a + b * fraction for fraction in fractions]
        middle_steps = [station('plane', refs, distance=measure) for measure in measures]
        joins = (a, a + b)
        nearby = [station('plane', refs, distance=measure + delta)
                  for measure in (*joins, *measures) for delta in (-1.e-4, 1.e-4)]
        exact = [station('plane', refs, distance=measure) for measure in joins]
        built = graph.inserting(len(graph.features), [*middle_steps, *nearby, *exact])
        for fraction, step in zip(fractions, middle_steps):
            expected_position, expected_tangent = _independent_fraction(route[1], fraction)
            plane = built.results[step.id]
            np.testing.assert_allclose(tuple(plane.origin), expected_position, atol=2.e-6, rtol=0.)
            np.testing.assert_allclose(tuple(plane.z_dir), expected_tangent, atol=2.e-6, rtol=0.)
            self.assertAlmostEqual(plane.x_dir.dot(plane.z_dir), 0., places=9)
        for before, after in zip(nearby[::2], nearby[1::2]):
            anterior, posterior = (built.results[step.id] for step in (before, after))
            self.assertGreater(anterior.x_dir.dot(posterior.x_dir), .99999)
            self.assertGreater(anterior.z_dir.dot(posterior.z_dir), .99999)
        for expected, step in zip((FIT_POINTS[0], FIT_POINTS[-1]), exact):
            np.testing.assert_allclose(tuple(built.results[step.id].origin), expected, atol=1e-8)

    def test_exact_join_and_true_reversal_keep_point_but_never_invent_normal_or_roll(self):
        graph, sketch = design(reverse_tail=True)
        refs = self.witness(graph, sketch)
        route, _ = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        joint = native_path_length(route[0]) + native_path_length(route[1])
        point = station('point', refs, distance=joint)
        after = station('point', refs, distance=joint + 1.)
        built = graph.inserting(len(graph.features), [point, after])
        np.testing.assert_allclose(tuple(built.results[point.id]), FIT_POINTS[-1], atol=1e-8)
        np.testing.assert_allclose(tuple(built.results[after.id]), tuple(route[2].position_at(.25)), atol=1e-8)
        for distance, reason in ((joint, 'sharp path corner'), (joint + 1., 'reverses its tangent')):
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, reason):
                graph.inserting(len(graph.features), [station('plane', refs, distance=distance)])

    def test_existing_spline_route_survives_nonsingular_edit_but_corner_plane_is_refused(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        route, _ = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        joint = native_path_length(route[0])
        point = station('point', refs, distance=joint)
        plane = station('plane', refs, distance=joint)
        built = graph.inserting(len(graph.features), [point, plane])
        lead, fit, tail = sketch.parameters['inline_spatial_curves']
        changed = {**fit, 'points': [list(FIT_POINTS[0]), [3., 5., -4.],
                                     *map(list, FIT_POINTS[2:])]}
        update = replace(sketch, parameters={**sketch.parameters, 'inline_spatial_curves': [lead, changed, tail]})
        with self.assertRaisesRegex(ValueError, 'sharp path corner'):
            built.replacing(update)
        surviving = graph.inserting(len(graph.features), [point]).replacing(update)
        self.assertEqual(surviving.feature_step(point.id).parameters['references'], refs)
        np.testing.assert_allclose(tuple(surviving.results[point.id]), FIT_POINTS[0], atol=1e-8)
        wrong_archive_mode = [*refs[:-1], {**refs[-1], 'kind': MIXED_SPATIAL_PATH_END}]
        with self.assertRaisesRegex(ValueError, 'saved order'):
            resolve_path_chain(wrong_archive_mode, graph.results, graph.body_names, allow_inline=True)

    def test_roundtrip_v688_retains_frame_and_rejects_v687_downgrade(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        point = station('point', refs, relative=.44)
        plane = station('plane', refs, relative=.44)
        built = graph.inserting(len(graph.features), [point, plane])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Transported fit path.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=built)
            original = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], SPLINE_SPATIAL_PATH_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest).encode()
            with ZipFile(snapshot, 'w') as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported construction archive data'):
                load_snapshot(snapshot, include_feature_graph=True)
        self.assertEqual(original.to_data(), built.to_data())
        np.testing.assert_allclose(tuple(original.results[point.id]), tuple(built.results[point.id]), atol=1e-8)
        for attr in ('origin', 'x_dir', 'z_dir'):
            np.testing.assert_allclose(tuple(getattr(original.results[plane.id], attr)),
                                       tuple(getattr(built.results[plane.id], attr)), atol=1e-8)

    def test_interior_fit_target_plus_offset_uses_native_length_not_spline_parameter(self):
        graph, sketch = design()
        refs = self.witness(graph, sketch)
        route, _ = resolve_path_chain(refs, graph.results, graph.body_names, allow_inline=True)
        a, b, _ = map(native_path_length, route)
        point = station('point', refs, distance=a + .3 * b)
        target = {'kind': 'datum_point', 'feature_id': point.id}
        plane = station('plane', [*refs, target], object_offset=.2 * b)
        built = graph.inserting(len(graph.features), [point, plane])
        expected, direction = _independent_fraction(route[1], .5)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), expected, atol=2.e-6, rtol=0.)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), direction, atol=2.e-6, rtol=0.)
