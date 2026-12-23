"""A closed sketch pair uses the profile meridian, not the curves' seams."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_sweep import build_sketch_sweep, sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_model_rail import (
    CIRCULAR_RAIL, CLOSED_CIRCULAR_RAIL, CLOSED_CIRCULAR_RAIL_ARCHIVE, matched_closed_circular_transport,
)
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_sweep_native_guides import round_section
import test_zz_sweep_native_guides as native_fixture


def rings():
    path = cad.Edge.make_circle(12.)
    rail = cad.Edge.make_circle(15., cad.Plane((0., 0., 4.), x_dir=(.6, .8, 0.)))
    return path, rail


def closed_sweep_graph():
    xy = Feature.create('Circle path plane', 'datum_plane', {})
    raised = Feature.create('Raised guide plane', 'datum_plane', {'origin': [0., 0., 4.]})
    phi = math.radians(67.)
    radial = [math.cos(phi), math.sin(phi), 0.]
    meridian = Feature.create('Profile on nonseam meridian', 'datum_plane', {
        'origin': [12.*value for value in radial], 'x_dir': radial,
        'normal': [-radial[1], radial[0], 0.],
    })
    section = Feature.create('Annular section', 'planar_sketch', {
        'points': {'c': [0., 0.], 'h': [.32, .15]},
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 1.7},
                     {'type': 'circle', 'center': 'h', 'radius': .6}],
    }, meridian.id)
    circles = [
        Feature.create(name, 'planar_sketch', {
            'points': {'c': [0., 0.]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': radius}],
        }, plane.id)
        for plane, name, radius in ((xy, 'Full path', 12.), (raised, 'Full guide', 15.))
    ]
    graph = FeatureGraph([xy, raised, meridian, section, *circles], {'travel': 1.})
    path, guide = (next(key for key, _ in sweep_curves(graph.results) if key[0] == circle.id) for circle in circles)
    index = next(i for i, f in enumerate(graph.results[section.id].profiles) if f.inner_wires())
    step = Feature.create('Ring Sweep', 'sweep', {
        'profile': index, 'path': [list(path)], 'guide': [list(guide)], 'fraction': 'travel',
        CIRCULAR_RAIL: True, CLOSED_CIRCULAR_RAIL: True,
    }, section.id)
    return graph, section, index, path, guide, step


class ClosedCircularRailModelTest(unittest.TestCase):
    def test_partial_circle_uses_profile_meridian_and_path_direction_not_stored_seams(self):
        a, b = rings()
        section = round_section().rotate(cad.Axis.Z, 51.)
        target = section.rotate(cad.Axis.Z, -108.)
        for reverse in (False, True):
            path = a.reversed() if reverse else a
            proof = matched_closed_circular_transport(section, [path], [b])
            shape = proof.result(section, .3)
            self.assertTrue(shape.is_valid)
            self.assertAlmostEqual(shape.volume, section.area*12.*math.tau*.3, places=6)
            terminal = target if reverse else section.rotate(cad.Axis.Z, 108.)
            self.assertTrue(any(cap.intersect(terminal) is not None
                                and abs(cap.intersect(terminal).area - section.area) < 1.e-6
                                for cap in shape.faces() if cap.inner_wires()))

    def test_complete_circle_has_no_artificial_cap_and_retains_toroidal_hole(self):
        a, b = rings()
        section = round_section().rotate(cad.Axis.Z, 41.)
        shape = matched_closed_circular_transport(section, [a], [b.reversed()]).result(section, 1.)
        self.assertTrue(shape.is_valid)
        self.assertEqual(len(shape.solids()), 1)
        self.assertAlmostEqual(shape.volume, section.area*12.*math.tau, places=6)
        self.assertTrue(any(face.geom_type == cad.GeomType.TORUS for face in shape.faces()))
        for turn in (0., 41., 147., 283.):
            sphere = cad.Vector(12.*math.cos(math.radians(turn)), 12.*math.sin(math.radians(turn)), 0.)
            self.assertFalse(shape.is_inside(sphere))
            self.assertTrue(shape.is_inside(sphere + cad.Vector(0., 0., 1.2)))

    def test_refuses_open_or_noncoaxial_paths_and_nonmeridian_sections(self):
        a, b = rings()
        section = round_section()
        with self.assertRaisesRegex(ValueError, 'full circles'):
            matched_closed_circular_transport(section, [cad.Edge.make_circle(12., end_angle=110.)], [b])
        with self.assertRaisesRegex(ValueError, 'same rotation axis'):
            matched_closed_circular_transport(section, [a], [b.translate((.3, 0., 0.))])
        with self.assertRaisesRegex(ValueError, 'meridian'):
            matched_closed_circular_transport(section.translate((0., .4, 0.)), [a], [b])
        with self.assertRaisesRegex(ValueError, 'separate'):
            matched_closed_circular_transport(section, [a], [a.reversed()])
        with self.assertRaisesRegex(ValueError, 'sketch circle|finite open model path'):
            build_sketch_sweep(section, [], {}, model_path=[a], model_guide=[b],
                               circular_rail=True, closed_circular_rail=True)

    def test_closed_pair_has_exact_archive_dependency_and_rebuild_guard(self):
        graph, section, index, path, guide, step = closed_sweep_graph()
        face = graph.results[section.id].profiles[index]
        expected = face.area*math.tau*math.hypot(face.center(cad.CenterOf.MASS).X,
                                                face.center(cad.CenterOf.MASS).Y)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {section.id, path[0], guide[0]})
        self.assertAlmostEqual(built.latest_solid.volume, expected, places=6)
        self.assertIn(step.id, built.with_suppression([guide[0]], True).blocked)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'ring.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), CLOSED_CIRCULAR_RAIL_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), built.to_data())
            loaded.set_parameters({'travel': .35})
            self.assertAlmostEqual(loaded.latest_solid.volume, expected*.35, places=6)
            with ZipFile(file) as original:
                files = {name: original.read(name) for name in original.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = CLOSED_CIRCULAR_RAIL_ARCHIVE - 1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(file, 'w') as legacy:
                for name, data in files.items():
                    legacy.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Closed Circular Rail archive'):
                load_snapshot(file, include_feature_graph=True)
        with self.assertRaisesRegex(ValueError, 'sketch circle'):
            built.replacing(replace(step, parameters={key: value for key, value in step.parameters.items()
                                                    if key != CIRCULAR_RAIL}))


class ClosedCircularRailViewportTest(unittest.TestCase):
    setUpClass = classmethod(native_fixture.NativeGuideViewportTest.setUpClass.__func__)
    fixture = native_fixture.NativeGuideViewportTest.fixture
    pick = staticmethod(native_fixture.NativeGuideViewportTest.pick)

    def test_circle_pair_preview_commit_reopen_and_clear_keeps_profile_spine(self):
        graph, section, index, path, rail, _ = closed_sweep_graph()
        manager = self.fixture(graph)
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([(section.id, index)], [path])):
            dialog = SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.toggle_guide()
        self.pick(dialog, rail)
        dialog.exact_round_rail.setChecked(True)
        dialog.closed_round_rail.setChecked(True)
        dialog.fraction.setValue(1.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        self.assertIs(manager.parametric_graph, graph)
        feature, candidate = dialog.edited_feature, dialog.candidate
        self.assertTrue(feature.parameters[CLOSED_CIRCULAR_RAIL])
        dialog.accept()
        manager.install_parametric_graph(candidate, record=True)

        editor = SweepDialog(manager, feature=feature)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.closed_round_rail.isChecked())
        editor.fraction.setValue(.4)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertAlmostEqual(editor.result_shape.volume, candidate.latest_solid.volume*.4, places=6)
        editor.clear_rail.click()
        self.assertFalse(editor.closed_round_rail.isChecked())
        self.assertEqual(editor.profile, (section.id, index))
        self.assertEqual(editor.path, [path])
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
