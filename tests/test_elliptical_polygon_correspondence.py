"""Finite elliptical polygon correspondence must preserve authored topology."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_elliptical_polygon_loft import (
    ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE, ELLIPTICAL_POLYGON_RING,
    EllipticalRingChart, _has_station_seam, _straight_seam_controls,
    closed_elliptical_polygon_loft,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from test_closed_elliptical_polygon_loft import fixture as fixed_fixture
from test_closed_polygon_corners_recovered import OUTLINES, independent_volume, sections_for_outlines
from test_closed_polygon_resample_recovered import regular
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


MIXED = (regular(3, 2.), regular(5, 1.8), regular(4, 2.1), regular(6, 1.9))
RADII = (13., 7.)
PLANE = cad.Plane((11., -7., 18.), (0., 1., 0.), (1., 0., 1.))


def geometry(outlines, plane=PLANE):
    chart = EllipticalRingChart.from_radii(plane, *RADII)
    circular, anchors, tracks = sections_for_outlines(outlines, major=max(RADII))
    world = [tuple(chart.world(edge.position_at(0.)) for edge in face.outer_wire().order_edges())
             for face in circular]
    faces = [cad.Face(cad.Wire.make_polygon(vertices, close=True)) for vertices in world]
    return chart, faces, [chart.world(point) for point in anchors], tracks


def common_perimeter(tracks):
    """Independent stationing oracle, using 1D interpolation of each axis."""
    courses = []
    for track in tracks:
        vertices = np.asarray([*track, track[0]], dtype=float)
        length = np.linalg.norm(np.diff(vertices, axis=0), axis=1)
        p = np.concatenate(([0.], np.cumsum(length) / length.sum()))
        p[-1] = 1.
        courses.append((p, vertices))
    events = []
    for point in sorted(p for positions, _ in courses for p in positions[:-1]):
        if not events or point - events[-1] > 1.e-10:
            events.append(point)
    return tuple(tuple(zip(np.interp(events, p, xy[:, 0]), np.interp(events, p, xy[:, 1]), strict=True))
                 for p, xy in courses)


def recipe(outlines=MIXED, mode='resample'):
    chart, _faces, _picks, tracks = geometry(outlines)
    datum = Feature.create('Ellipse datum', 'datum_plane', {
        'origin': list(PLANE.origin), 'normal': list(PLANE.z_dir), 'x_dir': list(PLANE.x_dir)})
    steps, sections, refs = [datum], [], []
    for i, track in enumerate(tracks):
        theta = math.tau * i / len(tracks)
        radial = cad.Vector(math.cos(theta), math.sin(theta), 0.)
        center = chart.world(radial * chart.radius)
        ray = center - PLANE.origin
        frame = Feature.create(f'Station {i}', 'datum_plane', {
            'origin': list(center), 'normal': list(PLANE.z_dir.cross(ray)), 'x_dir': list(ray.normalized())})
        labels = 'abcdefghijklmnopqrstuvwxyz'[:len(track)]
        points = {name: [x * ray.length / chart.radius, -y]
                  for name, (x, y) in zip(labels, track, strict=True)}
        sketch = Feature.create(f'Outline {i}', 'planar_sketch', {'points': points, 'entities': [
            {'type': 'line', 'points': list(labels + labels[0])}]}, frame.id)
        steps.extend((frame, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
        refs.append({'kind': 'sketch_point', 'feature_id': sketch.id, 'name': labels[0]})
    graph = FeatureGraph(steps, {'radius_a': '13 mm'})
    operation = Feature.create('Closed ellipse', 'loft', {
        'closed': True, 'sections': sections, 'loft_corner_refs': refs,
        ELLIPTICAL_POLYGON_RING: {'plane': datum.id, 'x_radius': 'radius_a', 'y_radius': '.7 cm',
                                  'correspondence': mode}})
    return graph, operation, datum, chart, tracks


class EllipticalCorrespondenceGeometryTest(unittest.TestCase):
    def test_exact_paired_native_edges_with_and_without_resampling(self):
        for outlines, mode in ((OUTLINES, 'corners'), (MIXED, 'resample')):
            chart, rows, corners, tracks = geometry(outlines)
            expected_tracks = common_perimeter(tracks) if mode == 'resample' else tracks
            expected_volume = chart.determinant * independent_volume(expected_tracks)
            for faces, anchors in ((rows, corners), (rows[::-1], corners[::-1])):
                with self.subTest(mode=mode, reversed=faces is not rows):
                    solid = closed_elliptical_polygon_loft(faces, chart, corners=anchors, correspondence=mode)
                    self.assertTrue(solid.is_valid)
                    self.assertEqual(len(solid.faces()), len(expected_tracks[0]) * len(rows))
                    self.assertAlmostEqual(volume(solid), expected_volume, delta=3.e-5)
                    vertices = tuple(item.center() for item in solid.vertices())
                    for face in rows:
                        for edge in face.outer_wire().edges():
                            for t in (0., .24, .73, 1.):
                                point = edge.position_at(t)
                                self.assertLess(min(skin.distance_to(cad.Vertex(*point))
                                                    for skin in solid.faces()), 1.e-6)
                            self.assertLess(min((edge.position_at(0.) - point).length for point in vertices), 1.e-6)

    def test_refuses_convex_profiles_with_crossed_named_order_and_nonvertex_pins(self):
        chart, rows, corners, _ = geometry((OUTLINES[0],) * 4)
        corners[1] = max((v.center() for v in rows[1].vertices()), key=lambda p: (p - corners[1]).length)
        with self.assertRaisesRegex(ValueError, 'fold or touch'):
            closed_elliptical_polygon_loft(rows, chart, corners=corners, correspondence='corners')
        corners[1] = rows[1].outer_wire().edges()[0].position_at(.5)
        with self.assertRaisesRegex(ValueError, 'missing from its exact polygon'):
            closed_elliptical_polygon_loft(rows, chart, corners=corners, correspondence='resample')
        chart, rows, corners, _ = geometry(MIXED)
        with self.assertRaisesRegex(ValueError, 'same number'):
            closed_elliptical_polygon_loft(rows, chart, corners=corners, correspondence='corners')

    def test_native_rim_witness_rejects_gaps_and_midpoint_only_coincidence(self):
        a,b,c,d = [cad.Vector(*point) for point in ((0,0),(2,0),(2,1),(0,1))]
        m = cad.Vector(1,0)
        stable = tuple(_straight_seam_controls(cad.Edge.make_line(p, q))
                       for p, q in ((b,c),(c,d),(d,a)))
        parts = (_straight_seam_controls(cad.Edge.make_line(a,m)),
                 _straight_seam_controls(cad.Edge.make_line(b,m)))
        self.assertTrue(_has_station_seam((*stable,*parts), (a,b,c,d), 1.e-7))
        self.assertFalse(_has_station_seam((*stable,parts[0]), (a,b,c,d), 1.e-7))
        bow = cad.Edge.make_bezier(a, cad.Vector(.37,.2), cad.Vector(1.63,-.2), b)
        self.assertLess((bow.position_at(.5) - m).length, 1.e-6)
        self.assertFalse(_has_station_seam((*stable,_straight_seam_controls(bow)), (a,b,c,d), 1.e-7))


class EllipticalCorrespondenceHistoryTest(unittest.TestCase):
    def test_roundtrip_preserves_authoring_and_enforces_both_archive_guards(self):
        graph, operation, datum, chart, tracks = recipe()
        built = graph.inserting(len(graph.features), [operation])
        self.assertAlmostEqual(volume(built.latest_solid),
                               chart.determinant * independent_volume(common_perimeter(tracks)), delta=3.e-5)
        self.assertIn(datum.id, feature_dependencies(operation))
        fixed_graph, fixed, _ = fixed_fixture()
        fixed_built = fixed_graph.inserting(len(fixed_graph.features), [fixed])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'station-correspondence.fcad')
            for source, step, bad_version in ((built, operation, 514),
                                              (fixed_built, fixed, ELLIPTICAL_POLYGON_CORRESPONDENCE_ARCHIVE)):
                save_snapshot(file, source.latest_solid, [], [], feature_graph=source)
                loaded = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(loaded.feature_step(step.id), step)
                self.assertAlmostEqual(volume(loaded.latest_solid), volume(source.latest_solid), delta=1.e-7)
                with ZipFile(file) as original:
                    files = {name: original.read(name) for name in original.namelist()}
                manifest = json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'], 532 if step is operation else 514)
                manifest['version'] = bad_version
                files['manifest.json'] = json.dumps(manifest)
                with ZipFile(file, 'w') as archive:
                    for name, data in files.items():
                        archive.writestr(name, data)
                with self.assertRaisesRegex(ValueError, 'correspondence archive'):
                    load_snapshot(file)

    def test_saved_correspondence_requires_supported_mode_and_exact_named_anchors(self):
        graph, operation, _, _, _ = recipe()
        recipe_data = operation.parameters[ELLIPTICAL_POLYGON_RING]
        refs = operation.parameters['loft_corner_refs']
        cases = (
            ({'loft_corner_refs': []}, 'one named corner'),
            ({'loft_corner_refs': [{**refs[0], 'name': 'deleted'}, *refs[1:]]}, 'matched sketch corner'),
            ({ELLIPTICAL_POLYGON_RING: {**recipe_data, 'correspondence': 'approximate'}}, 'supported'),
            ({ELLIPTICAL_POLYGON_RING: {k: v for k,v in recipe_data.items() if k != 'correspondence'}},
             'Fixed elliptical polygons'),
        )
        for params, message in cases:
            with self.subTest(params=params), self.assertRaisesRegex(ValueError, message):
                graph.inserting(len(graph.features), [replace(operation, parameters={**operation.parameters, **params})])


class EllipticalCorrespondenceViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_real_picker_reopens_recipe_and_switch_to_fixed_ignores_stale_anchors(self):
        graph, operation, datum, _, _ = recipe()
        manager = self.fixture(graph)
        keys = [(row['sketch_id'], row['profile_index']) for row in operation.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(keys, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('elliptical_resample'))
        dialog.ellipse_datum.setCurrentIndex(dialog.ellipse_datum.findData(datum.id))
        self.assertTrue(dialog.ellipse_radius_inputs['x_radius'].apply_input('radius_a'))
        self.assertTrue(dialog.ellipse_radius_inputs['y_radius'].apply_input('.7 cm'))
        self.assertTrue(dialog.match_corners.isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        for row, ref in enumerate(operation.parameters['loft_corner_refs']):
            dialog.order.setCurrentRow(row)
            choice = dialog.corner_choices.findData(ref)
            self.assertGreater(choice, 0)
            dialog.corner_choices.setCurrentIndex(choice)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        candidate = dialog.candidate
        authored = candidate.features[-1]
        for key in ('loft_corner_refs', ELLIPTICAL_POLYGON_RING):
            self.assertEqual(authored.parameters[key], operation.parameters[key])
        self.assertIs(manager.parametric_graph, graph)
        dialog.reject()
        manager.install_parametric_graph(candidate, record=True)
        edit = LoftDialog(manager, feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertEqual(edit.ring_sections.currentData(), 'elliptical_resample')
        self.assertEqual(edit.ellipse_datum.currentData(), datum.id)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.ring_sections.setCurrentIndex(edit.ring_sections.findData('elliptical_polygon'))
        self.assertFalse(edit.match_corners.isChecked())
        self.assertIn('matching authored polygon corners', edit.message.text())
        edit.ring_sections.setCurrentIndex(edit.ring_sections.findData('elliptical_resample'))
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
