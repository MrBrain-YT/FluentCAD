"""Weighted native Direction for convex polygon profiles with matched normals."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.gp import gp_Pnt, gp_Vec

from UI.main.loft_dialog import LoftDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.polygon_direction_loft import POLYGON_DIRECTION, POLYGON_DIRECTION_ARCHIVE
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport

OUTLINE = ((-3., -2.), (3., -2.), (4., 1.), (1., 4.), (-3., 2.))


def points(height, scale=1., dx=0., dy=0.):
    return [(x*scale+dx, y*scale+dy, height) for x, y in OUTLINE]


def profile(height, scale=1., dx=0., dy=0., *, reverse=False):
    polygon = points(height, scale, dx, dy)
    return cad.Face(cad.Wire.make_polygon(polygon[::-1] if reverse else polygon, close=True))


def native_slopes(solid, section, *, bore=False):
    rim = section.inner_wires()[0] if bore else section.outer_wire()
    center = cad.Face(rim).center(cad.CenterOf.MASS)
    rows = []
    for face in solid.faces():
        if face.geom_type != cad.GeomType.BEZIER:
            continue
        adaptor = BRepAdaptor_Surface(face.wrapped)
        u = (adaptor.FirstUParameter()+adaptor.LastUParameter())*.5
        for v in (adaptor.FirstVParameter(), adaptor.LastVParameter()):
            p, du, dv, ddu, ddv, mixed = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
            adaptor.D2(u, v, p, du, dv, ddu, ddv, mixed)
            if (abs(p.Z()-center.Z) > 1.e-6 or abs(dv.Z()) <= 1.e-8
                    or rim.distance_to(cad.Vertex(*p.Coord())) > 1.e-6):
                continue
            outward = cad.Vector(du.Y(), -du.X(), 0.).normalized()
            if outward.dot(cad.Vector(p.X()-center.X, p.Y()-center.Y, 0.)) < 0.:
                outward = -outward
            slope = outward.dot(cad.Vector(dv.Coord()))/dv.Z()
            curvature = (outward.dot(cad.Vector(ddv.Coord())) - slope*ddv.Z())/dv.Z()**2
            rows.append((slope, curvature))
    return rows


def graph_fixture(*, bore=False):
    features, sections = [], []
    for height, scale, px, py in ((0., 1., 0., 0.), (8., 1.35, 1.1, -1.), (19., 1.8, -.4, 1.)):
        station = Feature.create('Polygon station', 'datum_plane', {'origin': [0., 0., height]})
        xy = {name: [x, y] for name, (x, y, _) in zip('abcde', points(height, scale, px, py), strict=True)}
        boundaries = [{'type': 'line', 'points': list('abcdea')}]
        if bore:
            xy.update({name: [x+px, y+py] for name, (x, y) in zip('uvw', ((-.5, -.8), (1.2, -.8), (.6, .9)), strict=True)})
            boundaries.append({'type': 'line', 'points': list('uvwu')})
        sketch = Feature.create('Polygon profile', 'planar_sketch', {
            'points': xy, 'entities': boundaries,
        }, station.id)
        features.extend((station, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
    graph = FeatureGraph(features, {'angle': '84 deg', 'weight': 1.2})
    if bore:
        for row in sections:
            row['profile_index'] = next(i for i, face in enumerate(graph.results[row['sketch_id']].profiles)
                                        if face.inner_wires())
    step = Feature.create('Weighted polygon Direction', 'loft', {
        'sections': sections, POLYGON_DIRECTION: True,
        'loft_takeoff': {'start': {'angle': 'angle', 'weight': 'weight'}},
    })
    return graph, sections, step


class PolygonDirectionGeometryTest(unittest.TestCase):
    def test_both_weighted_ends_keep_exact_slope_on_all_five_sides(self):
        sections = [profile(0.), profile(8., 1.4, 1., -.8, reverse=True), profile(18., 1.8, -.5, 1.)]
        solids = [build_sketch_loft(sections, polygon_direction=True,
                                   takeoff={'start': (64., w), 'end': (112., 1./w)}) for w in (.5, 2.)]
        self.assertNotAlmostEqual(solids[0].volume, solids[1].volume, places=4)
        for solid in solids:
            self.assertTrue(solid.is_valid)
            self.assertEqual(len(solid.solids()), 1)
            for section, angle, sign in ((sections[0], 64., 1), (sections[-1], 112., -1)):
                rows = native_slopes(solid, section)
                self.assertEqual(len(rows), len(OUTLINE))
                for slope, curvature in rows:
                    self.assertAlmostEqual(slope, sign/math.tan(math.radians(angle)), places=8)
                    self.assertAlmostEqual(curvature, 0., places=8)

    def test_prism_through_identical_polygons_matches_exact_volume_and_rotates(self):
        placement = cad.Pos(8., -9., 3.) * cad.Rot(17., -27., 48.)
        sections = [profile(0.).moved(placement), profile(12.).moved(placement)]
        solid = build_sketch_loft(sections, polygon_direction=True, takeoff={'start': (90., 2.), 'end': (90., .3)})
        self.assertAlmostEqual(solid.volume, sections[0].area*12., places=6)
        self.assertTrue(solid.is_valid)

    def test_refuses_rotated_mismatched_concave_or_collapsing_side_supports(self):
        start, end = profile(0.), profile(12., 1.3)
        options = {'polygon_direction': True, 'takeoff': {'start': (83., 1.)}}
        with self.assertRaisesRegex(ValueError, 'matching outward side'):
            build_sketch_loft([start, end.rotate(cad.Axis.Z, 12.)], **options)
        concave = cad.Face(cad.Wire.make_polygon(((-3., -2., 12.), (3., -2., 12.), (0., 0., 12.),
                                                  (1., 4., 12.), (-3., 2., 12.)), close=True))
        with self.assertRaisesRegex(ValueError, 'strictly convex'):
            build_sketch_loft([start, concave], **options)
        with self.assertRaisesRegex(ValueError, 'collapse|strictly convex'):
            build_sketch_loft([start, profile(40.)], polygon_direction=True, takeoff={'start': (168., 4.)})
        with self.assertRaisesRegex(ValueError, 'without guides'):
            build_sketch_loft([start, end], guides=[cad.Edge.make_line((3., -2., 0.), (4., -2., 12.))], **options)

    def test_offset_triangular_bore_keeps_openings_and_opposite_endpoint_angles(self):
        def with_bore(height, dx, dy, expansion):
            outer = cad.Wire.make_polygon(points(height, expansion, dx, dy), close=True)
            hole = cad.Wire.make_polygon([(x+dx, y+dy, height) for x, y in ((-.5, -.8), (1.2, -.8), (.6, .9))],
                                         close=True)
            return cad.Face(outer, [hole])

        sections = [with_bore(0., 0., 0., 1.), with_bore(7., .7, -.5, 1.2), with_bore(16., -.45, .6, 1.4)]
        direction = {'start': (85., 1.4), 'end': (97., .7)}
        solid = build_sketch_loft(sections, polygon_direction=True, takeoff=direction)
        self.assertTrue(solid.is_valid)
        caps = [face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE and face.inner_wires()]
        self.assertEqual(len(caps), 2)
        self.assertFalse(solid.is_inside((1.1, -.6, 7.)))
        self.assertTrue(solid.is_inside((-1.2, -.5, 7.)))
        for section, end_sign, angle in ((sections[0], 1., 85.), (sections[-1], -1., 97.)):
            exterior, interior = native_slopes(solid, section), native_slopes(solid, section, bore=True)
            self.assertEqual(len(exterior), 5)
            self.assertEqual(len(interior), 3)
            slope = end_sign/math.tan(math.radians(angle))
            self.assertTrue(all(abs(m-slope)<1.e-7 for m, _ in exterior))
            self.assertTrue(all(abs(m+slope)<1.e-7 for m, _ in interior))

    def test_fixed_polygon_bore_volume_and_interior_wall_crossing(self):
        def cut_section(z, scale=.4):
            outside = cad.Wire.make_polygon(points(z), close=True)
            inside = cad.Wire.make_polygon(points(z, scale), close=True)
            return cad.Face(outside, [inside])

        sections = [cut_section(0.), cut_section(10.)]
        solid = build_sketch_loft(sections, polygon_direction=True, takeoff={'start': (90., 1.)})
        self.assertAlmostEqual(solid.volume, sections[0].area*10., places=6)
        with self.assertRaisesRegex(ValueError, 'same number of polygon bores'):
            build_sketch_loft([sections[0], profile(10.)], polygon_direction=True, takeoff={'start': (90., 1.)})
        with self.assertRaisesRegex(ValueError, 'bore would cross or touch'):
            build_sketch_loft([cut_section(0., .89), cut_section(10., .89)], polygon_direction=True,
                              takeoff={'start': (108., 1.)})

    def test_formula_update_and_legacy_archive_refusal(self):
        graph, sections, step = graph_fixture(bore=True)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {row['sketch_id'] for row in sections})
        with TemporaryDirectory() as loc:
            file = Path(loc, 'polygon-direction.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), POLYGON_DIRECTION_ARCHIVE)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), built.to_data())
            reopened.set_parameters({'angle': '86 deg', 'weight': 2.3})
            end = reopened.results[sections[0]['sketch_id']].profiles[sections[0]['profile_index']]
            self.assertNotAlmostEqual(reopened.latest_solid.volume, built.latest_solid.volume)
            slopes = native_slopes(reopened.latest_solid, end)
            self.assertEqual(len(slopes), len(OUTLINE))
            self.assertTrue(all(abs(slope-1./math.tan(math.radians(86.)))<1.e-7 for slope, _ in slopes))
            with ZipFile(file) as original:
                files = {name: original.read(name) for name in original.namelist()}
            manifest = json.loads(files['manifest.json'])
            manifest['version'] = POLYGON_DIRECTION_ARCHIVE-1
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(file, 'w') as previous:
                for name, data in files.items():
                    previous.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Polygon Direction archive'):
                load_snapshot(file, include_feature_graph=True)
        with self.assertRaisesRegex(ValueError, 'reviewed Takeoff Angle'):
            built.replacing(replace(step, parameters={**step.parameters, 'loft_takeoff': {}}))


class PolygonDirectionViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_docked_loft_preview_history_and_one_undo(self):
        graph, selections, _ = graph_fixture(bore=True)
        manager = self.fixture(graph)
        section_keys = [(row['sketch_id'], row['profile_index']) for row in selections]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(section_keys, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        enabled, angle, weight, _ = dialog.direction_widgets['start']
        enabled.setChecked(True)
        dialog.polygon_direction.setChecked(True)
        angle.setValue(84.)
        weight.setValue(1.8)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        dialog.show_preview.setChecked(False)
        self.assertIsNone(dialog.preview)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        candidate = dialog.candidate
        step = candidate.features[-1]
        self.assertTrue(step.parameters[POLYGON_DIRECTION])
        dialog.accept()
        manager.install_parametric_graph(candidate, record=True)
        edit = LoftDialog(manager, feature_id=step.id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertTrue(edit.polygon_direction.isChecked())
        edit.direction_widgets['start'][2].setValue(.6)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertNotAlmostEqual(edit.candidate.latest_solid.volume, candidate.latest_solid.volume)
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
