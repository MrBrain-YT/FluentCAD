"""Certified curved-spine stretch with native caps, holes, and distance trim."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from scipy.integrate import quad
from scipy.optimize import brentq

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_planar_normal_rail import (
    PLANAR_NORMAL_RAIL, PLANAR_NORMAL_RAIL_ARCHIVE, exact_planar_normal_rail, normal_rail_law,
)
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as native_fixture
from test_parallel_sweep_native import volume


def spine_guide(frame=cad.Plane.XY):
    # P=(10t,2t²), D=(.4+.1t)(-4t,10), hence P'·D=0 over
    # the entire parameter interval, not only at the two end planes.
    def curve(points):
        return cad.Edge.make_bezier(*(frame.from_local_coords(point) for point in points))

    spine = curve(((0., 0., 0.), (5., 0., 0.), (10., 2., 0.)))
    guide = curve(((0., 4., 0.), (4.2, 4.5, 0.), (8., 7., 0.)))
    return spine, guide


def quadratic_interval(fn, derivative, start, stop):
    begin, end = cad.Vector(*fn(start)), cad.Vector(*fn(stop))
    middle = begin + cad.Vector(*derivative(start)) * ((stop-start)*.5)
    return tuple(tuple(point) for point in (begin, middle, end))


def section_chains(stations, *, second_slope=.1):
    def spine(t):
        return 10.*t, 2.*t*t, 0.

    def tangent(t):
        return 10., 4.*t, 0.

    path, rail = [], []
    pivot = stations[1]
    for slot, (a, b) in enumerate(zip(stations, stations[1:])):
        slope = .1 if slot == 0 else second_slope
        intercept = .4 + (.1-slope)*pivot

        def guide(t):
            x, y, z = spine(t)
            scale = intercept+slope*t
            return x-4.*t*scale, y+10.*scale, z

        def guide_tangent(t):
            x, y, z = tangent(t)
            return x-4.*intercept-8.*slope*t, y+10.*slope, z

        path.append(quadratic_interval(spine, tangent, a, b))
        rail.append(quadratic_interval(guide, guide_tangent, a, b))
    return path, rail


def profile(frame=cad.Plane.XY, *, width=4.):
    section = cad.Plane(frame.origin, x_dir=frame.y_dir, z_dir=frame.x_dir)
    opening = cad.Plane(section.from_local_coords((.46, .12, 0.)), x_dir=section.x_dir, z_dir=section.z_dir)
    return cad.Face(cad.Wire.make_rect(width, 3., section), [cad.Wire.make_circle(.5, opening)])


def point(t, u, v):
    return 10.*t + (-1.6*t-.4*t*t)*u/4., 2.*t*t + (4.+t)*u/4., v


def distance(t):
    return quad(lambda s: math.hypot(10., 4.*s), 0., t, epsabs=2.e-12, epsrel=2.e-12)[0]


def expected_volume(section, mean_radial, t):
    # Independent 2D Jacobian, in world coordinates of the reference case.
    def determinant(station):
        u = mean_radial
        dxdt = 10.+(-1.6-.8*station)*u/4.
        dydt = 4.*station+u/4.
        dxdu, dydu = (-1.6*station-.4*station*station)/4., 1.+station/4.
        return dxdt*dydu-dydt*dxdu
    return section.area*quad(determinant, 0., t, epsabs=1.e-12)[0]


class PlanarNormalRailTest(unittest.TestCase):
    def test_exact_curved_spine_guide_stretch_preserves_noncentered_opening(self):
        frame = cad.Plane((3., -7., 9.), x_dir=(1., 2., -1.), z_dir=(1., 1., 3.))
        section = profile(frame)
        spine, rail = spine_guide(frame)
        mean = (section.center(cad.CenterOf.MASS)-frame.origin).dot(frame.y_dir)
        for fraction in (.58, 1.):
            with self.subTest(fraction=fraction):
                result = exact_planar_normal_rail(section, [spine], [rail.reversed()], fraction)
                self.assertTrue(result.is_valid)
                self.assertEqual(len(result.solids()), 1)
                tmax = brentq(lambda t: distance(t)-fraction*distance(1.), 0., 1.)
                self.assertAlmostEqual(volume(result), expected_volume(section, mean, tmax), delta=2.e-5)
                for t in (.13, .41, tmax):
                    for u, v in ((-2., -.8), (2., .37), (.96, .12), (.46, -.38)):
                        world = frame.from_local_coords(point(t, u, v))
                        self.assertLess(min(face.distance_to(cad.Vertex(*world)) for face in result.faces()), 3.e-6)
                    if t < tmax:
                        self.assertFalse(result.is_inside(frame.from_local_coords(point(t, .46, .12))))
                        self.assertTrue(result.is_inside(frame.from_local_coords(point(t, -.8, .5))))
                annular_caps = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE and f.inner_wires()]
                self.assertEqual(len(annular_caps), 2)

    def test_prefix_uses_spine_length_and_reproduces_true_profile_boundary(self):
        section = profile()
        spine, rail = spine_guide()
        law = normal_rail_law(section, [spine], [rail])
        (retained_path, retained_delta, end), = law.prefix(.72)
        self.assertGreater(end, .72)
        self.assertAlmostEqual(distance(end), .72*distance(1.), places=8)
        self.assertLess(spine.distance_to(cad.Vertex(*retained_path[-1])), 2.e-7)
        guided = retained_path[-1] + retained_delta[-1]
        self.assertLess(rail.distance_to(cad.Vertex(*guided)), 2.e-7)

    def test_refuses_wrong_interior_normal_twisted_plane_and_wide_foldover(self):
        section = profile()
        spine, guide = spine_guide()
        cases = [
            (section, cad.Edge.make_bezier((0., 4., 0.), (4.5, 4.8, 0.), (8., 7., 0.)), 'throughout'),
            (section, cad.Edge.make_bezier((0., 4., 0.), (4.2, 4.5, 1.), (8., 7., 0.)), 'bending plane'),
            (profile(width=60.), guide, 'fold back|touch or cross'),
        ]
        for section, rail, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_planar_normal_rail(section, [spine], [rail])

    def test_synchronized_chain_distance_hits_exact_joint_without_a_sliver(self):
        section = profile()
        pivot = .37
        raw_path, raw_rail = section_chains((0., pivot, .68, 1.))
        p, g = ([cad.Edge.make_bezier(*controls) for controls in side] for side in (raw_path, raw_rail))
        g = [edge.reversed() for edge in reversed(g)]
        law = normal_rail_law(section, p, g)
        self.assertEqual(len(law.spans), 3)
        exact = distance(pivot)/distance(1.)
        first, = law.prefix(exact)
        self.assertEqual(first[2], 1.)
        self.assertEqual(len(law.prefix(exact+.0001)), 2)
        expected_mean = section.center(cad.CenterOf.MASS).Y
        for fraction in (exact, exact+.02, .83, 1.):
            solid = exact_planar_normal_rail(section, p, g, fraction)
            t = brentq(lambda x: distance(x)-fraction*distance(1.), 0., 1.)
            self.assertAlmostEqual(volume(solid), expected_volume(section, expected_mean, t), delta=2.e-5)
            self.assertTrue(solid.is_valid)
            self.assertEqual(sum(bool(face.inner_wires()) for face in solid.faces()), 2)

    def test_piecewise_rail_change_keeps_one_compatible_section_at_each_joint(self):
        section = profile()
        pivot = .41
        path, rail = section_chains((0., pivot, 1.), second_slope=.22)
        p, g = ([cad.Edge.make_bezier(*controls) for controls in side] for side in (path, rail))
        proof = normal_rail_law(section, p, g)
        before, after = proof.spans
        self.assertLess(math.dist(before.delta[-1], after.delta[0]), 1.e-8)
        self.assertNotAlmostEqual(before.delta[-1][1]-before.delta[-2][1],
                                  after.delta[1][1]-after.delta[0][1])
        result = exact_planar_normal_rail(section, p, g)
        self.assertTrue(result.is_valid)
        opening = cad.Vector(*point(pivot, .46, .12))
        self.assertFalse(result.is_inside(opening))
        self.assertTrue(result.is_inside(cad.Vector(*point(pivot, -.95, .7))))
        with self.assertRaisesRegex(ValueError, 'matching span stations'):
            exact_planar_normal_rail(section, [spine_guide()[0]], g)
        _, wrong = section_chains((0., .59, 1.))
        with self.assertRaisesRegex(ValueError, 'throughout'):
            exact_planar_normal_rail(section, p, [cad.Edge.make_bezier(*controls) for controls in wrong])

    def test_refuses_rational_curve_and_unreviewed_arc_chain(self):
        section = profile()
        spine, guide = spine_guide()
        rational = cad.Edge.make_bezier((0., 4., 0.), (4.2, 4.5, 0.), (8., 7., 0.), weights=[1., .8, 1.])
        with self.assertRaisesRegex(ValueError, 'polynomial'):
            exact_planar_normal_rail(section, [spine], [rational])
        with self.assertRaisesRegex(ValueError, 'finite open chain|connected|valid|span'):
            exact_planar_normal_rail(section, [spine], [guide, guide])


def normal_sweep_graph(*, segmented=False):
    xy = Feature.create('Curve plane', 'datum_plane', {})
    start = Feature.create('Normal section plane', 'datum_plane', {'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
    section = Feature.create('Offset circular opening', 'planar_sketch', {
        'points': {'o': [0., 0.], 'h': [.46, .12]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 'size'},
                     {'type': 'circle', 'center': 'h', 'radius': .5}],
    }, start.id)

    def bezier(name, chain):
        points, entities = {}, []
        for i, poles in enumerate(chain):
            keys = [f'p{i}', f'c{i}', f'p{i+1}']
            points.update(zip(keys, (list(point[:2]) for point in poles), strict=True))
            entities.append({'type': 'nurbs', 'points': keys, 'degree': 2,
                             'knots': [0.] * 3 + [1.] * 3, 'weights': [1., 1., 1.]})
        return Feature.create(name, 'planar_sketch', {'points': points, 'entities': entities}, xy.id)

    if segmented:
        raw_path, raw_rail = section_chains((0., .37, 1.))
    else:
        raw_path = [((0., 0.), (5., 0.), (10., 2.))]
        raw_rail = [((0., 4.), (4.2, 4.5), (8., 7.))]
    spine, rail = bezier('Quadratic spine', raw_path), bezier('Normal rail', raw_rail)
    graph = FeatureGraph([xy, start, section, spine, rail], {'size': 2., 'travel': .58})
    paths, guides = (
        [key for key, _ in sweep_curves(graph.results) if key[0] == row.id] for row in (spine, rail)
    )
    i = next(i for i, f in enumerate(graph.results[section.id].profiles) if f.inner_wires())
    operation = Feature.create('Curved path with normal rail', 'sweep', {
        'profile': i, 'path': list(map(list, paths)), 'guide': list(map(list, guides)), 'fraction': 'travel',
        'rail_scaling': 'stretch', PLANAR_NORMAL_RAIL: True,
    }, section.id)
    return graph, section, i, paths, guides, operation


class NormalRailGraphTest(unittest.TestCase):
    def test_model_rebuild_keeps_both_sketches_and_archive_proof(self):
        graph, section, idx, path, guide, step = normal_sweep_graph(segmented=True)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {section.id, path[0][0], guide[0][0]})
        self.assertIn(step.id, built.with_suppression([guide[0][0]], True).blocked)
        with TemporaryDirectory() as tmp:
            archive = Path(tmp, 'normal rail.fcad')
            save_snapshot(archive, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(archive), PLANAR_NORMAL_RAIL_ARCHIVE)
            saved = load_snapshot(archive, include_feature_graph=True)[-1]
            self.assertEqual(saved.to_data(), built.to_data())
            prior = volume(saved.latest_solid)
            saved.set_parameters({'travel': .72, 'size': 2.1})
            self.assertGreater(volume(saved.latest_solid), prior)
            face = saved.results[section.id].profiles[idx]
            expected_end = brentq(lambda x: distance(x)-.72*distance(1.), 0., 1.)
            mean = face.center(cad.CenterOf.MASS).Y
            self.assertAlmostEqual(volume(saved.latest_solid), expected_volume(face, mean, expected_end), delta=2.e-5)
            with ZipFile(archive) as original:
                files = {name: original.read(name) for name in original.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = PLANAR_NORMAL_RAIL_ARCHIVE - 1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(archive, 'w') as older:
                for name, data in files.items():
                    older.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'exact Normal Rail archive'):
                load_snapshot(archive, include_feature_graph=True)
        before = saved.to_data()
        with self.assertRaisesRegex(ValueError, 'without other rail modes'):
            saved.replacing(replace(step, parameters={**step.parameters, 'rail_scaling': 'scale'}))
        self.assertEqual(saved.to_data(), before)


class NormalRailViewportTest(unittest.TestCase):
    setUpClass = classmethod(native_fixture.NativeGuideViewportTest.setUpClass.__func__)
    fixture = native_fixture.NativeGuideViewportTest.fixture
    pick = staticmethod(native_fixture.NativeGuideViewportTest.pick)

    def test_preview_commit_hide_and_history_edit_curved_normal_rail(self):
        graph, section, index, path, guide, step = normal_sweep_graph(segmented=True)
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(section.id, index)], path)):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.toggle_guide()
        for key in guide:
            self.pick(dialog, key)
        dialog.normal_rail.setChecked(True)
        dialog.fraction.setValue(.58)
        self.assertTrue(dialog.normal_rail.isChecked())
        self.assertFalse(dialog.exact_curved_rail.isChecked())
        self.assertFalse(dialog.exact_round_rail.isChecked())
        self.assertFalse(dialog.scaling.isEnabled())
        self.assertEqual(dialog.scaling.currentData(), 'stretch')
        self.assertIsNotNone(dialog.preview, dialog.message.text())
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.show_preview.setChecked(False)
        self.assertIsNone(dialog.preview)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        operation, result = dialog.edited_feature, dialog.candidate
        self.assertTrue(operation.parameters[PLANAR_NORMAL_RAIL])
        dialog.accept()
        manager.install_parametric_graph(result, record=True)

        editor = SweepDialog(manager, feature=operation)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.normal_rail.isChecked())
        editor.fraction.setValue(.73)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertGreater(volume(editor.result_shape), volume(result.latest_solid))
        editor.clear_rail.click()
        self.assertFalse(editor.normal_rail.isChecked())
        self.assertEqual(editor.path, path)
        editor.reject()
        self.assertIs(manager.parametric_graph, result)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
