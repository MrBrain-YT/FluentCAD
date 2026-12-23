"""Exact 3D guide-controlled orientation and scale, including asymmetric holes."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from numpy.polynomial import Polynomial

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_sweep import build_sketch_sweep, sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_curved_rail import (
    CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION, SPATIAL_RAIL_ROTATION_ARCHIVE,
    curved_rail_law, exact_curved_rail_sweep, rail_prefix,
)
from test_exact_curved_rail_sweep import line, sample_profile
import test_exact_curved_rail_sweep as prior_fixture
from test_parallel_sweep_native import volume
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def spatial_graph():
    xy = Feature.create('Profile plane', 'datum_plane', {})
    section = Feature.create('Offset opening', 'planar_sketch', {
        'points': {'c': [0., 0.], 'h': [.4, .2]},
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 'radius'},
                     {'type': 'circle', 'center': 'h', 'radius': .7}],
    }, xy.id)
    path, rail = (
        Feature.create('Spine', 'spatial_sketch', {'points': [[0., 0., 0.], [0., 0., 10.]]}),
        Feature.create('Spatial guide', 'spatial_sketch', {
            'curve': 'fit_spline', 'points': [[4., 0., 0.], [6., 'rise', 5.], [-3., 5., 10.]],
        }),
    )
    graph = FeatureGraph([xy, section, path, rail], {'radius': 2., 'rise': 4., 'travel': .65})
    path_key, = (key for key, _ in sweep_curves(graph.results) if key[0] == path.id)
    rail_keys = tuple(key for key, _ in sweep_curves(graph.results) if key[0] == rail.id)
    index = next(i for i, face in enumerate(graph.results[section.id].profiles) if face.inner_wires())
    step = Feature.create('Spatial guide sweep', 'sweep', {
        'profile': index, 'path': [list(path_key)], 'guide': list(map(list, rail_keys)), 'fraction': 'travel',
        'rail_scaling': 'scale', CURVED_RAIL_SCALE: True, SPATIAL_RAIL_ROTATION: True,
    }, section.id)
    return graph, section, index, path_key, rail_keys, step


class ExactSpatialGuideGeometryTest(unittest.TestCase):
    def test_exact_volume_and_hole_rotation_on_nonaxial_polynomial_rail(self):
        frame = cad.Plane((2., -5., 4.), x_dir=(0, 1, 1), z_dir=(1, -1, 1))
        profile = sample_profile(frame)
        path = [line(frame)]
        poles = [(4., 0., 0.), (6., 6., 5.), (-3., 5., 10.)]
        rail = cad.Edge.make_bezier(*(frame.from_local_coords(p) for p in poles)).reversed()
        a = Polynomial([1., 1., -2.75])
        b = Polynomial([0., 3., -1.75])
        integral = (a*a+b*b).integ()
        for fraction in (.55, 1.):
            with self.subTest(fraction=fraction):
                result = exact_curved_rail_sweep(profile, path, [rail], 'scale', fraction, spatial=True)
                self.assertTrue(result.is_valid)
                self.assertEqual(len(result.solids()), 1)
                self.assertAlmostEqual(volume(result), profile.area*10.*integral(fraction), delta=2.e-5)
                for t in (.14, .39, fraction):
                    def mapped(x, y):
                        return frame.from_local_coords((a(t)*x-b(t)*y, b(t)*x+a(t)*y, t*10.))
                    hole = mapped(.4, .2)
                    if t < fraction:
                        self.assertFalse(result.is_inside(hole))
                        self.assertTrue(result.is_inside(mapped(-.95, .18)))
                    for point in (mapped(2., 0.), mapped(-2., 0.), mapped(1.1, .2), mapped(.4, -.5)):
                        self.assertLess(min(face.distance_to(cad.Vertex(*point)) for face in result.faces()), 4.e-6)
                self.assertEqual(sum(bool(face.inner_wires()) for face in result.faces()), 2)

    def test_convex_certificate_subdivides_rational_guide_and_keeps_native_trim(self):
        profile = sample_profile()
        # A control point crosses the axis, but the exact curve passes around
        # it. One half-plane cannot certify the whole original control hull.
        guide = cad.Edge.make_bezier((4, 0, 0), (-9, 2, 5), (4, 0, 10), weights=[1., 1.3, 1.])
        proof = curved_rail_law(profile, [line()], [guide], spatial=True)
        kept = rail_prefix(proof, .79)
        station = kept[-1].poles[-1]
        self.assertAlmostEqual(station.Z, 7.9, places=7)
        self.assertLess(guide.distance_to(cad.Vertex(*station)), 1.e-7)
        result = exact_curved_rail_sweep(profile, [line()], [guide], 'scale', .79, spatial=True)
        self.assertTrue(result.is_valid)
        self.assertGreater(volume(result), 0.)

    def test_path_crossing_near_zero_scale_and_mismatched_modes_fail_closed(self):
        profile = sample_profile()
        real_cross = cad.Edge.make_line((4., 0., 0.), (-4., 0., 10.))
        nearly_zero = cad.Edge.make_line((4., 0., 0.), (-4., .0004, 10.))
        for rail in (real_cross, nearly_zero):
            with self.subTest(rail=rail), self.assertRaisesRegex(ValueError, 'path|certify'):
                exact_curved_rail_sweep(profile, [line()], [rail], 'scale', spatial=True)
        oblique = cad.Edge.make_line((4., 0., 0.), (-4., 2., 10.))
        with self.assertRaisesRegex(ValueError, 'with Scale'):
            build_sketch_sweep(profile, [], {}, model_path=[line()], model_guide=[oblique], scaling='scale',
                              spatial_rail_rotation=True)
        with self.assertRaisesRegex(ValueError, 'with Scale'):
            exact_curved_rail_sweep(profile, [line()], [oblique], 'stretch', spatial=True)


class ExactSpatialGuidePersistenceTest(unittest.TestCase):
    def test_spatial_sketch_dependencies_parameter_replay_and_archive_guard(self):
        graph, section, _, path, rail, step = spatial_graph()
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {section.id, path[0], rail[0][0]})
        self.assertIn(step.id, built.with_suppression([rail[0][0]], True).blocked)
        with TemporaryDirectory() as loc:
            archive = Path(loc, 'spatial-rail.fcad')
            save_snapshot(archive, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(archive), SPATIAL_RAIL_ROTATION_ARCHIVE)
            reopened = load_snapshot(archive, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), built.to_data())
            with ZipFile(archive) as source:
                files = {name: source.read(name) for name in source.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = SPATIAL_RAIL_ROTATION_ARCHIVE - 1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(archive, 'w') as target:
                for name, data in files.items():
                    target.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'spatial rail rotation archive'):
                load_snapshot(archive, include_feature_graph=True)
        before = volume(reopened.latest_solid)
        reopened.set_parameters({'rise': 5., 'radius': 2.1, 'travel': .8})
        self.assertGreater(volume(reopened.latest_solid), before)
        before = reopened.to_data()
        with self.assertRaisesRegex(ValueError, 'with Scale'):
            reopened.replacing(replace(step, parameters={**step.parameters, 'rail_scaling': 'stretch'}))
        self.assertEqual(reopened.to_data(), before)


class ExactSpatialGuideViewportTest(unittest.TestCase):
    setUpClass=classmethod(prior_fixture.CurvedRailViewportTest.setUpClass.__func__)
    fixture=prior_fixture.CurvedRailViewportTest.fixture
    pick=staticmethod(prior_fixture.CurvedRailViewportTest.pick)

    def test_3d_guide_turns_asymmetric_hole_and_reopens_exact_rotation(self):
        graph, section, index, path, rail, step = spatial_graph()
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(section.id, index)], [path])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.toggle_guide()
        for key in rail:
            self.pick(dialog, key)
        dialog.exact_curved_rail.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIn('axial plane', dialog.message.text())
        dialog.spatial_rail.setChecked(True)
        dialog.fraction.setValue(.65)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertFalse(dialog.scaling.isEnabled())
        self.assertTrue(dialog.edited_feature.parameters[SPATIAL_RAIL_ROTATION])
        candidate, feature = dialog.candidate, dialog.edited_feature
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNotNone(dialog.preview)
        dialog.accept()
        manager.install_parametric_graph(candidate, record=True)
        editor = SweepDialog(manager, feature=feature)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.spatial_rail.isChecked())
        self.assertEqual(editor.scaling.currentData(), 'scale')
        editor.show_preview.setChecked(False)
        editor.fraction.setValue(.8)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertIsNone(editor.preview)
        self.assertGreater(volume(editor.result_shape), volume(candidate.latest_solid))
        editor.clear_rail.click()
        self.assertFalse(editor.spatial_rail.isChecked())
        self.assertTrue(editor.scaling.isEnabled())
        self.assertFalse(editor.guide)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
