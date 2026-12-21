"""Analytic cone development, sphere UV seams, placement and portable Appearance."""


import json
from math import cos, degrees, hypot, pi, radians, sin, sqrt, tau
from pathlib import Path
from tempfile import TemporaryDirectory

import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.face_texture_preview import mask_outside_chart
from UI.main.planar_pattern_layer import build_planar_pattern_layer
from UI.main.texture_placement_session import display_pick_ray
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.cylindrical_appearance_pattern import effective_cylinder_pattern
from UI.model.face_appearance import clear_body_face_appearances, validate_face_appearances
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.planar_appearance_pattern import (
    PatternSampling, planar_pattern_frame, sample_planar_pattern, validate_planar_pattern,
)
from UI.model.planar_image_pattern import image_pattern, import_face_image, sample_image_albedo
from UI.model.round_appearance_pattern import (
    CONE_MAPPING, SPHERE_MAPPING, TORUS_MAPPING, ConePatternFrame, SpherePatternFrame, TorusPatternFrame, round_pattern_frame,
)
from UI.model.section_analysis import SectionBook, SectionParameters, SectionPlane, SectionSupport
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.texture_placement import (
    ImagePlacement, chart_anchor, center_placement, exact_texture_hit, fit_image_between,
)
from test_face_image_texture import _rewrite_archive, _source_image
from test_zz_cylindrical_appearance_pattern import face_index, stripe


def primitive(kind, dimensions):
    return FeatureGraph([Feature.create('Test solid', 'primitive', {'type': kind, 'dimensions': dimensions})])


def kind_face(shape, geom=None):
    geom = geom or (cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS)
    if not isinstance(geom, tuple):
        geom = (geom,)
    return next(i for i, face in enumerate(shape.faces()) if face.geom_type in geom)


def cone_frame(bottom=12., top=6., height=16., angle=360.):
    body = cad.Solid.make_cone(bottom, top, height, cad.Plane((3., 8., -4.), z_dir=(0., 1., 0.)), angle=angle)
    face = body.faces()[kind_face(body)]
    return round_pattern_frame(face, body), body, face


def sphere_frame(lat0=-90., lat1=90., sweep=360., radius=10.):
    body = cad.Solid.make_sphere(radius, cad.Plane((3., 8., -4.), x_dir=(0., 1., 0.)),
                                angle1=lat0, angle2=lat1, angle3=sweep)
    face = body.faces()[kind_face(body)]
    return round_pattern_frame(face, body), body, face


def cone_point(frame, longitude, station):
    x, y, z, o = map(np.asarray, (frame.radial_x, frame.radial_y, frame.axis, frame.origin))
    radius = frame.center_radius + station * frame.sine
    angle = radians(longitude)
    return o + radius * (cos(angle) * x + sin(angle) * y) + station * frame.cosine * z


def sphere_point(frame, longitude, latitude):
    x, y, z, o = map(np.asarray, (frame.radial_x, frame.radial_y, frame.axis, frame.origin))
    u, v = radians(longitude), radians(latitude)
    return o + frame.radius * (cos(v) * (cos(u) * x + sin(u) * y) + sin(v) * z)


def pattern_on(body, **overrides):
    idx = kind_face(body)
    index = face_index(body)
    style, = index.edit_pattern([], [idx], stripe(**overrides))
    return idx, (index.pattern_frame(idx, style['pattern']), style['pattern'])


class NativeDevelopedConeTest(unittest.TestCase):
    def test_meridian_distances_and_tangential_arc_are_isometric(self):
        cone, _, _ = cone_frame()
        self.assertIsInstance(cone, ConePatternFrame)
        slant = sqrt(16. ** 2 + (12. - 6.) ** 2)
        self.assertAlmostEqual(cone.slant_length, slant)
        u = degrees(cone.angular_span / 2.)
        run = [cone_point(cone, u, x) for x in (-slant / 2., slant / 2.)]
        developed = cone.project(run)
        self.assertAlmostEqual(np.linalg.norm(developed[1] - developed[0]), slant)
        lat = cone.project([cone_point(cone, 180., 0.), cone_point(cone, 181., 0.)])
        chord = np.linalg.norm(lat[1] - lat[0])
        dev_radius = cone.center_radius / abs(cone.sine)
        self.assertAlmostEqual(chord, 2. * dev_radius * sin(abs(cone.sine) * radians(.5)))
        self.assertAlmostEqual(cone.width, np.ptp(cone.extent_samples[:, 0]))
        self.assertAlmostEqual(cone.height, np.ptp(cone.extent_samples[:, 1]))

    def test_cone_domain_crops_annular_hole_and_keeps_analytic_developed_boundary(self):
        cone, _, _ = cone_frame(10., 7., angle=100.)
        middle = cone.project([cone_point(cone, 50., 0.)])[0]
        self.assertTrue(cone.contains_chart_points(*middle))
        x, y = cone.center_xy
        apex_in_chart = np.array([-x, -y - cone.center_radius / abs(cone.sine)])
        self.assertFalse(cone.contains_chart_points(*apex_in_chart))
        for azimuth in (0., 50., 100.):
            for slant in (-(cone.slant_length / 2), cone.slant_length / 2):
                uv = cone.project([cone_point(cone, azimuth, slant)])[0]
                self.assertTrue(cone.contains_chart_points(*uv))
        with self.assertRaisesRegex(ValueError, 'angular trim'):
            cone.project([cone_point(cone, 140., 0.)])

    def test_true_apex_has_same_chart_coordinate_on_every_generator(self):
        frame, _, _ = cone_frame(10., 0.)
        station = (frame.slant_length / 2) * (1 if frame.singular[1] else -1)
        a, b, c = [cone_point(frame, u, station) for u in (30., 179., 330.)]
        coords = frame.project((a, b, c))
        np.testing.assert_allclose(coords, np.broadcast_to(coords[0], coords.shape), atol=1.e-7)
        with self.assertRaisesRegex(ValueError, 'pole or apex'):
            chart_anchor(frame, a)

    def test_full_seam_splits_chart_coordinates_but_not_apex_or_native_point(self):
        frame, _, _ = cone_frame()
        seam = cone_point(frame, 0., 0.)
        triangles = np.array([[seam, cone_point(frame, 352., 0.), cone_point(frame, 354., 1.)],
                              [seam, cone_point(frame, 5., 0.), cone_point(frame, 4., -1.)]])
        branches = frame.seam_branches(triangles)
        np.testing.assert_array_equal(branches, [[True, False, False], [False, False, False]])
        developed = frame.project(triangles, branches)
        self.assertAlmostEqual(developed[0, 0, 0], -developed[1, 0, 0])
        self.assertAlmostEqual(developed[0, 0, 1], developed[1, 0, 1])
        self.assertGreater(hypot(*(developed[0, 0] - developed[1, 0])), 1.)

    def test_irregular_conical_wall_is_not_recognized_or_silently_textured(self):
        _, body, _ = cone_frame()
        notch = cad.Solid.make_cylinder(2.2, 48., cad.Plane((3., 12., -28.), z_dir=(0., 0., 1.)))
        cut = body - notch
        idx = kind_face(cut, cad.GeomType.CONE)
        index = face_index(cut)
        self.assertIsNone(index.key(idx))
        with self.assertRaisesRegex(ValueError, 'unambiguous'):
            index.edit_pattern([], [idx], stripe())


class GeographicSphereTest(unittest.TestCase):
    def test_equatorial_scale_and_meridional_distance_are_explicit(self):
        frame, _, _ = sphere_frame()
        self.assertIsInstance(frame, SpherePatternFrame)
        self.assertAlmostEqual(frame.width, tau * frame.radius)
        self.assertAlmostEqual(frame.height, pi * frame.radius)
        p = [sphere_point(frame, u, v) for u, v in [(180., 0.), (200., 0.), (200., 60.)]]
        xy = frame.project(p)
        np.testing.assert_allclose(xy[0], [0., 0.], atol=1.e-8)
        self.assertAlmostEqual(xy[1, 0], frame.radius * radians(20.))
        self.assertAlmostEqual(xy[2, 1], frame.radius * radians(60.))
        self.assertAlmostEqual(xy[1, 0], xy[2, 0])

    def test_nonpolar_band_and_partial_polar_patch_use_true_trim_bounds(self):
        for lo, hi, sweep in ((-32., 57., 360.), (-90., 54., 115.), (-11., 90., 240.), (-90., 90., 165.)):
            with self.subTest(lo=lo, hi=hi, sweep=sweep):
                frame, _, _ = sphere_frame(lo, hi, sweep)
                self.assertEqual(frame.full, sweep == 360.)
                self.assertEqual(frame.singular, (lo == -90., hi == 90.))
                self.assertAlmostEqual(frame.height, frame.radius * radians(hi - lo))
                self.assertAlmostEqual(frame.width, frame.radius * radians(sweep))
                if sweep != 360.:
                    with self.assertRaisesRegex(ValueError, 'angular trim'):
                        frame.project([sphere_point(frame, sweep + 10., (lo + hi) / 2)])

    def test_pole_corners_use_neighboring_longitudes_and_native_high_seam_branch(self):
        frame, _, _ = sphere_frame()
        pole = sphere_point(frame, 131., 90.)
        points = np.array([[pole, sphere_point(frame, 350., 80.), sphere_point(frame, 0., 80.)],
                           [pole, sphere_point(frame, 10., 80.), sphere_point(frame, 0., 80.)],
                           [pole, pole, sphere_point(frame, 60., 80.)]])
        high, singular, values = frame.branch_data(points)
        self.assertEqual(high.tolist(), [[False, False, True], [False, False, False], [False, False, False]])
        self.assertEqual(singular.tolist(), [[True, False, False], [True, False, False], [True, True, False]])
        np.testing.assert_allclose(values[:, 0], np.radians([355., 5., 60.]), atol=1.e-9)
        chart = frame.project(points, high, values)
        for row in chart:
            self.assertLess(np.ptp(row[:, 0]), 2.)
        with self.assertRaisesRegex(ValueError, 'both poles'):
            frame.branch_data(np.array([[pole, sphere_point(frame, 131., -90.), points[0, 1]]]))

    def test_refuses_triangle_that_crosses_seam_without_a_seam_node(self):
        frame, _, _ = sphere_frame()
        points = np.array([[sphere_point(frame, 352., 10.), sphere_point(frame, 5., 20.),
                            sphere_point(frame, 6., 28.)]])
        with self.assertRaisesRegex(ValueError, 'without a supported boundary'):
            frame.branch_data(points)

    def test_spherical_cavity_has_same_native_coordinates_without_inverting_axes(self):
        block = cad.Solid.make_box(40., 36., 30., cad.Plane((-20., -18., -15.)))
        ball = cad.Solid.make_sphere(9.)
        cavity = (block - ball).solid()
        face = cavity.faces()[kind_face(cavity)]
        frame = round_pattern_frame(face, cavity)
        self.assertAlmostEqual(frame.width, 9. * tau)
        hit = sphere_point(frame, 180., 0.)
        self.assertLess(face.normal_at(cad.Vector(*hit)).dot(cad.Vector(*(hit - np.array(frame.origin)))), 0.)
        np.testing.assert_allclose(frame.project([hit]), [(0., 0.)], atol=1.e-8)

    def test_truncated_sphere_with_non_latitude_hole_cannot_capture_appearance_identity(self):
        ball = cad.Solid.make_sphere(9.)
        cutter = cad.Solid.make_cylinder(2., 28., cad.Plane((2., 0., -14.)))
        body = (ball - cutter).solid()
        face = kind_face(body, cad.GeomType.SPHERE)
        self.assertIsNone(face_index(body).key(face))


class RoundAppearanceArchiveAndAtlasTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.source = self.directory / 'custom.png'
        _source_image(self.source)
        self.image = import_face_image(self.source)

    def test_color_and_pattern_style_marker_survives_reset_swatches_and_move(self):
        for solid in (cone_frame()[1], sphere_frame()[1]):
            idx = kind_face(solid)
            typ = 'cone' if solid.faces()[idx].geom_type == cad.GeomType.CONE else 'sphere'
            old = face_index(solid)
            base = old.edit([], [idx], '#597da9', finish={'roughness': 42, 'metalness': 15})
            self.assertEqual(base[0]['support'], typ)
            mixed = old.edit_pattern(base, [idx], stripe())
            self.assertEqual(mixed[0]['pattern']['mapping'], typ)
            plain = old.edit_pattern(mixed, [idx], None)
            self.assertEqual(plain, base)
            only_pattern = old.edit(mixed, [idx], None)
            self.assertEqual(only_pattern, clear_body_face_appearances(mixed, ['roll'], [0]))
            self.assertEqual(only_pattern[0]['support'], typ)
            pose = cad.Pos(6., -17., 9.) * cad.Rot(31., -42., 55.)
            moved = solid.moved(pose)
            new = face_index(moved)
            self.assertEqual(new.resolve_styles(mixed)[kind_face(moved)]['pattern'], mixed[0]['pattern'])
            self.assertFalse(face_index(moved, ['different']).resolve_styles(mixed))

    def test_new_round_pattern_does_not_retarget_different_topology_or_malformed_support(self):
        full = sphere_frame()[1]
        cut_body = sphere_frame(-30., 85.)[1]
        old = face_index(full)
        rows = old.edit_pattern([], [kind_face(full)], stripe())
        self.assertEqual(face_index(cut_body).resolve_styles(rows), {})
        self.assertFalse(old.resolve_styles([{**rows[0], 'support': 'cone'}]))
        for invalid in (
            {**rows[0], 'support': 'cone'}, {key: value for key, value in rows[0].items() if key != 'support'},
            {**rows[0], 'pattern': stripe()}, {**rows[0], 'support': True},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_face_appearances([invalid])

    def test_mixed_face_selection_writes_each_chart_kind_and_cannot_partially_apply_wrapping(self):
        cone = cone_frame()[1]
        globe = sphere_frame(radius=8.)[1].moved(cad.Pos(55., 0., 0.))
        slab = cad.Box(6, 10, 12).solid().moved(cad.Pos(-30., 0., 0.))
        part = cad.Compound([cone, globe, slab])
        index = face_index(part, ['cone', 'globe', 'slab'])
        p, q = kind_face(part, cad.GeomType.CONE), kind_face(part, cad.GeomType.SPHERE)
        r = next(i for i, face in enumerate(part.faces()) if index.owners[i] == 2)
        rows = index.edit_pattern([], [p, q, r], stripe())
        styles = index.resolve_styles(rows)
        self.assertEqual(styles[p]['pattern']['mapping'], CONE_MAPPING)
        self.assertEqual(styles[q]['pattern']['mapping'], SPHERE_MAPPING)
        self.assertNotIn('mapping', styles[r]['pattern'])
        with self.assertRaisesRegex(ValueError, 'complete cylindrical, spherical or toroidal'):
            index.edit_pattern(rows, [p, q], stripe(mapping=SPHERE_MAPPING, repeat_count=6))
        self.assertNotIn('repeat_count', styles[q]['pattern'])

    def test_mapped_mesh_preserves_all_original_triangles_picks_and_arrays_including_apex_cells(self):
        for solid in [cone_frame(bottom=0., top=10.)[1], cone_frame(top=0.)[1],
                      cone_frame()[1], sphere_frame()[1], sphere_frame(-30., 90., 180.)[1]]:
            with self.subTest(shape=type(solid), faces=len(solid.faces())):
                native = b123d_to_pro_mesh(solid, capture_parameters=True)
                idx, mapping = pattern_on(solid)
                cells = native.faces.copy()
                points = np.array(native.points)
                exact_face = np.array(native.cell_data['face_id'])
                layer, orm, albedo = build_planar_pattern_layer(native, {idx: (36, 15)}, {idx: mapping})
                self.assertEqual(layer.n_cells, native.n_cells)
                self.assertIsNotNone(albedo)
                self.assertIsNotNone(orm)
                np.testing.assert_array_equal(exact_face, layer.cell_data['face_id'])
                np.testing.assert_array_equal(layer.cell_data['original_cell_ids'], np.arange(native.n_cells))
                np.testing.assert_array_equal(native.faces, cells)
                np.testing.assert_array_equal(np.asarray(layer.points)[layer.faces.reshape(-1, 4)[:, 1:]],
                                              points[cells.reshape(-1, 4)[:, 1:]])
                source_name = 'FluentCAD_CADParameters'
                self.assertIn(source_name, layer.point_data)
                self.assertTrue(np.isfinite(layer.active_texture_coordinates).all())
                self.assertIsNone(native.active_texture_coordinates)
                if mapping[0].mapping == SPHERE_MAPPING:
                    self.assertGreater(layer.n_points, native.n_points)

    def test_full_spherical_width_supports_wrap_and_fit_while_partial_and_cone_refuse(self):
        band = sphere_frame(-25., 54.)[0]
        width = band.width
        recipe = validate_planar_pattern({**image_pattern(self.image, x=width / 2 - .1, width=7., angle=22.),
                                          'mapping': SPHERE_MAPPING, 'across_seam': True})
        effective, period = effective_cylinder_pattern(band, recipe)
        self.assertEqual(period, width)
        result = sample_image_albedo([-width / 2, width / 2], [0.], effective, periodic_x=period)
        np.testing.assert_array_equal(result[0, 0], result[0, 1])
        self.assertFalse(np.all(result[0, 0] == 255))
        checked, period = effective_cylinder_pattern(band, stripe(mapping=SPHERE_MAPPING, repeat_count=7))
        self.assertAlmostEqual(checked['pitch_mm'], width / 7.)
        self.assertIsNone(period)
        self.assertRaises(ValueError, effective_cylinder_pattern, sphere_frame(-25., 54., 180.)[0], recipe)
        self.assertRaises(ValueError, validate_planar_pattern, stripe(mapping=CONE_MAPPING, repeat_count=7))

    def test_exact_archive_round_trip_preserves_section_v263_and_new_texture_v264(self):
        graph = primitive('sphere', [8.])
        part = graph.latest_solid
        idx = kind_face(part)
        index = face_index(part)
        data = index.edit_pattern([], [idx], image_pattern(self.image, width=4., x=1.4))
        book = SectionBook().add(SectionPlane.principal('XY'), SectionParameters(),
                                 support=SectionSupport('datum', 'no-longer-visible'))
        path = self.directory / 'new.fcad'
        self.source.unlink()
        save_snapshot(path, part, [], [], feature_graph=graph, view={
            'face_appearances': data, 'section_analyses': book.serialize(),
        })
        with ZipFile(path) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        self.assertEqual(manifest['version'], 264)
        restore = load_snapshot(path, include_view=True)
        self.assertEqual(restore[-1]['face_appearances'], data)
        self.assertEqual(SectionBook.load(restore[-1]['section_analyses']), book)
        self.assertEqual(face_index(restore[0]).resolve_styles(data)[kind_face(restore[0])]['pattern'], data[0]['pattern'])
        old = self.directory / 'forced-263.fcad'
        _rewrite_archive(path, old, lambda manifest: manifest.update(version=263))
        with self.assertRaisesRegex(ValueError, 'round face texture'):
            load_snapshot(old)

    def test_planar_phase_adds_v264_only_when_nonzero_and_keeps_exact_mm_after_reopen(self):
        solid = cad.Box(10., 11., 12.)
        index = face_index(solid)
        settings = stripe(offset_x_mm=1.234567891, offset_y_mm=-2.125)
        shifted = index.edit_pattern([], [0], settings)
        zero = index.edit_pattern([], [0], stripe(offset_x_mm=0., offset_y_mm=-0.))
        self.assertNotIn('offset_x_mm', zero[0]['pattern'])
        for records, expected in ((shifted, 264), (zero, 79)):
            path = self.directory / ('phase-%s.fcad' % expected)
            save_snapshot(path, solid, [], [], view={'face_appearances': records})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], expected)
            saved = load_snapshot(path, include_view=True)[-1]
            self.assertEqual(saved['face_appearances'], records)
        with self.assertRaises(ValueError):
            validate_planar_pattern(stripe(offset_x_mm=1.))
        with self.assertRaises(ValueError):
            validate_planar_pattern(stripe(offset_x_mm=1., offset_y_mm=True))

    def test_pattern_phase_translates_pixels_before_rotation(self):
        params = stripe(kind='grid', angle_deg=35., pitch_mm=3.)
        origin = PatternSampling((-4., -3.), (4., 3.), (30, 27))
        shift = PatternSampling((-2.5, -.5), (5.5, 5.5), (30, 27))
        translated = {**params, 'offset_x_mm': 1.5, 'offset_y_mm': 2.5}
        np.testing.assert_array_equal(sample_planar_pattern(origin, params), sample_planar_pattern(shift, translated))
        self.assertFalse(np.array_equal(sample_planar_pattern(origin, params), sample_planar_pattern(origin, translated)))


class ExactImagePlacementTest(unittest.TestCase):
    def test_native_hit_is_on_exact_trim_and_not_the_display_mesh_chord(self):
        sphere, _, face = sphere_frame(radius=8.)
        cx, cy, cz = sphere.origin
        x, y = cx + 3., cy - 1.
        expected_z = cz + sqrt(64. - 9. - 1.)
        hit = exact_texture_hit(face, (x, y, cz + 30.), (x, y, cz - 30.),
                                (x, y, expected_z - .015), tolerance=.2)
        np.testing.assert_allclose(hit, (x, y, expected_z), atol=1.e-8)
        back = exact_texture_hit(face, (x, y, cz + 30.), (x, y, cz - 30.),
                                 (x, y, cz - sqrt(54.) + .02), tolerance=.2)
        self.assertAlmostEqual(back[2], cz - sqrt(54.))
        with self.assertRaisesRegex(ValueError, 'inside'):
            exact_texture_hit(face, (x + 10., y, cz + 30.), (x + 10., y, cz - 30.),
                              (x + 10., y, cz + 2.), tolerance=.2)

    def test_approximate_depth_never_switches_to_an_unrelated_back_hit(self):
        sphere, _, face = sphere_frame(radius=5.)
        cx, cy, cz = sphere.origin
        with self.assertRaisesRegex(ValueError, 'inside'):
            exact_texture_hit(face, (cx, cy, cz + 20.), (cx, cy, cz - 20.), sphere.origin, tolerance=.1)
        with self.assertRaisesRegex(ValueError, 'camera'):
            exact_texture_hit(face, sphere.origin, sphere.origin, sphere.origin, tolerance=.1)
        y = cy + 4.999
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            exact_texture_hit(face, (cx, y, cz + 20.), (cx, y, cz - 20.), (cx, y, cz), tolerance=.2)

    def test_placement_uses_chart_not_sphere_chord_and_retains_midline_angle(self):
        frame, _, _ = sphere_frame()
        first = chart_anchor(frame, sphere_point(frame, 150., -20.))
        second = chart_anchor(frame, sphere_point(frame, 210., 20.))
        center = center_placement(first)
        self.assertAlmostEqual(center.x_mm, -frame.radius * radians(30.))
        self.assertAlmostEqual(center.y_mm, -frame.radius * radians(20.))
        self.assertIsNone(center.angle_deg)
        result = fit_image_between(frame, first, second)
        self.assertAlmostEqual(result.x_mm, 0.)
        self.assertAlmostEqual(result.y_mm, 0.)
        self.assertAlmostEqual(result.width_mm, frame.radius * radians(hypot(60., 40.)))
        self.assertAlmostEqual(result.angle_deg, degrees(np.arctan2(40., 60.)))

    def test_wrapped_sphere_fit_requires_explicit_wrap_and_uses_short_edge(self):
        frame, _, _ = sphere_frame()
        left = chart_anchor(frame, sphere_point(frame, 355., 0.))
        right = chart_anchor(frame, sphere_point(frame, 6., 0.))
        with self.assertRaisesRegex(ValueError, 'Enable seam wrap'):
            fit_image_between(frame, left, right)
        result = fit_image_between(frame, left, right, across_seam=True)
        self.assertAlmostEqual(result.width_mm, frame.radius * radians(11.))
        self.assertAlmostEqual(result.angle_deg, 0.)
        self.assertAlmostEqual(result.x_mm, -frame.width / 2 + frame.radius * radians(.5))
        with self.assertRaisesRegex(ValueError, 'seam'):
            chart_anchor(frame, sphere_point(frame, 0., 0.))

    def test_two_conical_points_skip_gap_instead_of_creating_invalid_placement(self):
        frame, _, _ = cone_frame(bottom=16., top=13., height=12.)
        left = chart_anchor(frame, cone_point(frame, 357., 0.))
        right = chart_anchor(frame, cone_point(frame, 4., 0.))
        with self.assertRaisesRegex(ValueError, 'same side'):
            fit_image_between(frame, left, right, across_seam=True)
        # Midline traversing a narrow annular band can pass through its hole.
        left = chart_anchor(frame, cone_point(frame, 100., -frame.slant_length * .49))
        right = chart_anchor(frame, cone_point(frame, 255., -frame.slant_length * .49))
        if frame.sine < 0:
            left = chart_anchor(frame, cone_point(frame, 100., frame.slant_length * .49))
            right = chart_anchor(frame, cone_point(frame, 255., frame.slant_length * .49))
        with self.assertRaisesRegex(ValueError, 'outside the conical development'):
            fit_image_between(frame, left, right)

    def test_trimmed_flat_surface_can_fit_two_centers_but_not_zero_width(self):
        flat = cad.Box(12., 10., 3.).solid()
        face = next(face for face in flat.faces() if face.normal_at().Z > .99)
        chart = planar_pattern_frame(face, flat)
        a = chart_anchor(chart, (1., 1., 1.5))
        b = chart_anchor(chart, (6., 1., 1.5))
        fit = fit_image_between(chart, a, b)
        self.assertAlmostEqual(fit.width_mm, 5.)
        self.assertAlmostEqual(abs(fit.angle_deg), 0.)
        with self.assertRaisesRegex(ValueError, 'width'):
            fit_image_between(chart, a, a)


class RoundAppearanceEditorTest(unittest.TestCase):
    def setUp(self):
        from test_body_appearance import AppearancePanelTest, actor_for
        AppearancePanelTest.setUpClass()
        self.fixture = self._mock = AppearancePanelTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.actor_for = actor_for
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / 'portable.png'
        _source_image(self.source)

    def dialog(self, kind, params):
        f = self.fixture
        f.graph = f.manager.parametric_graph = primitive(kind, params)
        f.part = f.manager.current_part = f.graph.latest_solid
        f.actor = self.actor_for(f.part)
        f.manager.plotter.actors['main_part'] = f.actor
        f.browser.refresh(f.manager)
        return f.open([('face', kind_face(f.part))])

    def load(self, dialog):
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        return editor

    def test_conical_image_exposes_fan_only_not_spurious_rectangular_wrap_controls(self):
        dialog = self.dialog('cone', [12., 6., 16.])
        editor = self.load(dialog)
        self.assertEqual(editor.title(), 'Conical Image Texture')
        self.assertIn('Flat development', editor.chart_label.text())
        self.assertTrue(editor.across_seam.isHidden())
        self.assertTrue(editor.seamless.isHidden())
        self.assertEqual(editor.settings()['mapping'], CONE_MAPPING)
        editor.apply_placement(ImagePlacement(2.4, -1.8, 6.2, 12.))
        self.assertAlmostEqual(editor.settings()['offset_x_mm'], 2.4)
        self.assertAlmostEqual(editor.settings()['width_mm'], 6.2)
        self.assertFalse(dialog.faces)
        self.assertFalse(self.fixture.browser.face_appearance_snapshot())
        editor.request_preview()
        self.assertEqual(dialog.faces[0]['support'], CONE_MAPPING)
        self.assertIsNotNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))
        dialog.finish_preview(QtWidgets.QDialog.Rejected)
        self.assertFalse(self.fixture.browser.face_appearance_snapshot())
        self.assertIsNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))

    def test_spherical_fit_wrap_and_editor_reopen_use_same_portable_recipe(self):
        dialog = self.dialog('sphere', [8.])
        editor = self.load(dialog)
        self.assertEqual(editor.title(), 'Spherical Image Texture')
        self.assertIn('equator', editor.chart_label.text())
        editor.placement.setCurrentIndex(1)
        editor.seamless.setChecked(True)
        editor.repeat_count.setValue(5)
        editor.refresh_preview()
        self.assertFalse(editor.pick_width.isEnabled())
        self.assertTrue(editor.pick_center.isEnabled())
        editor.request_preview()
        dialog.finish_preview(QtWidgets.QDialog.Accepted)
        stored, = self.fixture.browser.face_appearance_snapshot()
        self.assertEqual(stored['pattern']['repeat_count'], 5)
        self.assertEqual(stored['support'], SPHERE_MAPPING)
        self.source.unlink()
        again = self.fixture.open([('face', kind_face(self.fixture.part))])
        self.assertTrue(again._edit_image_pattern())
        self.assertEqual(again.image_pattern_editor.settings(), stored['pattern'])

    def test_procedural_drag_moves_phase_and_does_not_apply_until_preview(self):
        dialog = self.dialog('cone', [7., 12., 18.])
        self.assertTrue(dialog._edit_pattern())
        editor = dialog.pattern_editor
        self.assertEqual(editor.title(), 'Conical Face Pattern')
        dialog.show()
        QtWidgets.QApplication.processEvents()
        chart = editor.preview
        rect = chart._chart_rect()
        delta = QtCore.QPoint(11, -7)
        start = rect.center().toPoint()
        QtTest.QTest.mousePress(chart, QtCore.Qt.LeftButton, pos=start)
        QtTest.QTest.mouseMove(chart, start + delta)
        QtTest.QTest.mouseRelease(chart, QtCore.Qt.LeftButton, pos=start + delta)
        self.assertTrue(editor.phase.isChecked())
        self.assertAlmostEqual(editor.settings()['offset_x_mm'], 11. * editor._chart.width / rect.width(), places=5)
        self.assertAlmostEqual(editor.settings()['offset_y_mm'], 7. * editor._chart.height / rect.height(), places=5)
        self.assertFalse(dialog.faces)
        editor.use.click()
        self.assertEqual(dialog.faces[0]['support'], CONE_MAPPING)
        self.assertIn('offset_y_mm', dialog.faces[0]['pattern'])
        self.assertFalse(self.fixture.browser.face_appearance_snapshot())

    def test_image_placement_validation_is_atomic_when_wrapped_width_would_overlap(self):
        dialog = self.dialog('sphere', [3.])
        editor = self.load(dialog)
        editor.width_box.setValue(6.)
        editor.across_seam.setChecked(True)
        initial = editor.settings()
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            editor.apply_placement(ImagePlacement(5., 3., 33., 33.))
        self.assertEqual(editor.settings(), initial)

    def test_cone_preview_mask_distinguishes_fan_and_background_without_touching_pixels(self):
        frame, _, _ = cone_frame(10., 6., angle=135.)
        x = np.linspace(-frame.width / 2, frame.width / 2, 51)
        y = np.linspace(-frame.height / 2, frame.height / 2, 39)
        pixels = np.full((39, 51, 3), 250, dtype=np.uint8)
        output = mask_outside_chart(pixels, x, y, frame, QtGui.QColor('#102030'))
        self.assertTrue(np.any(np.all(output == (16, 32, 48), axis=2)))
        self.assertTrue(np.any(np.all(output == (250, 250, 250), axis=2)))
        self.assertTrue(np.all(pixels == 250))


class NativeTexturePickWorkflowTest(unittest.TestCase):
    def setUp(self):
        from test_rendered_measure import RenderedMeasureTest
        from UI.main.model_browser import ModelBrowser
        RenderedMeasureTest.setUpClass()
        fixture = self.fixture = RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.manager, self.owner, self.plotter = fixture.manager, fixture.layout, fixture.native
        self.owner.model_browser = ModelBrowser(self.owner.window)
        self.owner.model_browser.refresh(self.manager)
        self.addCleanup(fixture.close_active)
        self.plotter.show(auto_close=False)
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.source = Path(self.folder.name) / 'portable.png'
        _source_image(self.source)

    def texture_editor(self, face):
        self.assertTrue(self.owner.open_appearance([('face', face)]))
        dialog = self.owner.active_operation_dialog
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        return dialog, editor

    def set_pixel_for(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        rounded = round(x), round(y)
        self.plotter.iren.interactor.SetEventPosition(*rounded)
        return display_pick_ray(renderer, rounded)

    def test_fit_uses_two_real_camera_rays_then_escape_cancels_the_next_unfinished_pick(self):
        part = self.manager.current_part
        face = next(i for i, f in enumerate(part.faces()) if f.geom_type == cad.GeomType.PLANE and f.normal_at().Z > .99)
        dialog, editor = self.texture_editor(face)
        center = np.asarray(self.fixture.center)
        a, b = center + (-1.5, -.6, 1.5), center + (1.4, .7, 1.5)
        editor.pick_width.click()
        self.assertIsNotNone(dialog.texture_placement.draft)
        self.set_pixel_for(a)
        self.manager._on_click()
        marker = dialog.texture_placement.marker
        self.assertIsNotNone(marker)
        self.assertFalse(marker.GetPickable())
        self.assertFalse(marker.GetUseBounds())
        self.assertFalse(dialog.faces)
        self.set_pixel_for(b)
        self.manager._on_click()
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertNotIn('texture_placement_first_point', self.plotter.actors)
        self.assertAlmostEqual(editor.settings()['width_mm'], hypot(*(b-a)[:2]), delta=.08)
        self.assertFalse(dialog.faces)
        before = editor.settings()
        editor.pick_width.click()
        self.set_pixel_for(a)
        self.manager._on_click()
        self.owner.cancel_selection()
        self.assertIs(self.owner.active_operation_dialog, dialog)
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertNotIn('texture_placement_first_point', self.plotter.actors)
        self.assertEqual(editor.settings(), before)
        editor.request_preview()
        self.assertEqual(len(dialog.faces), 1)
        self.assertFalse(self.owner.model_browser.face_appearance_snapshot())

    def test_on_sphere_real_pick_produces_native_chart_anchor_and_retains_cursor_ray(self):
        graph = primitive('sphere', [8.])
        self.manager.install_parametric_graph(graph)
        self.owner.model_browser.refresh(self.manager)
        part = self.manager.current_part
        face = kind_face(part)
        frame = face_index(part).pattern_frame(face)
        self.plotter.camera_position = [(27., 19., 23.), (0., 0., 0.), (0., 0., 1.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 14.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        _, editor = self.texture_editor(face)
        nominal = sphere_point(frame, 40., 28.)
        self.set_pixel_for(nominal)
        editor.pick_center.click()
        self.manager._on_click()
        x, y = editor.settings()['offset_x_mm'], editor.settings()['offset_y_mm']
        expected = chart_anchor(frame, nominal)
        self.assertAlmostEqual(x, expected.chart[0], delta=.12)
        self.assertAlmostEqual(y, expected.chart[1], delta=.12)
        self.assertFalse(self.owner.model_browser.face_appearance_snapshot())


def torus_frame(start=0., end=360., sweep=360.):
    body = cad.Solid.make_torus(12., 4., cad.Plane((6., -8., 3.), x_dir=(0., 1., 0.)),
                               start_angle=start, end_angle=end, major_angle=sweep)
    face = body.faces()[kind_face(body, cad.GeomType.TORUS)]
    return round_pattern_frame(face, body), body, face


def torus_point(frame, longitude, meridian):
    x, y, z, o = map(np.asarray, (frame.radial_x, frame.radial_y, frame.axis, frame.origin))
    u, v = radians(longitude), radians(meridian) + frame.meridian_start
    return o + (frame.major + frame.minor * cos(v)) * (cos(u) * x + sin(u) * y) + frame.minor * sin(v) * z


class ToroidalAppearanceTest(unittest.TestCase):
    def test_full_ring_encodes_both_sides_of_both_native_seams(self):
        frame, _, _ = torus_frame()
        self.assertIsInstance(frame, TorusPatternFrame)
        self.assertAlmostEqual(frame.width, 16. * tau)
        self.assertAlmostEqual(frame.height, 4. * tau)
        seam = torus_point(frame, 0., 0.)
        points = np.array([[seam, torus_point(frame, 355., 355.), torus_point(frame, 356., 355.)],
                           [seam, torus_point(frame, 5., 355.), torus_point(frame, 4., 355.)],
                           [seam, torus_point(frame, 355., 5.), torus_point(frame, 354., 5.)],
                           [seam, torus_point(frame, 5., 5.), torus_point(frame, 4., 5.)]])
        branches = frame.seam_branches(points)
        np.testing.assert_array_equal(branches[:, 0], [3, 2, 1, 0])
        projected = frame.project(points, branches)
        np.testing.assert_allclose(projected[:, 0], [
            [frame.width / 2, frame.height / 2], [-frame.width / 2, frame.height / 2],
            [frame.width / 2, -frame.height / 2], [-frame.width / 2, -frame.height / 2],
        ], atol=1.e-8)
        self.assertTrue(np.all(np.ptp(projected, axis=1) < 2.))

    def test_ring_seam_duplication_preserves_exact_cells_and_3d_points(self):
        frame, body, _ = torus_frame()
        s = torus_point(frame, 0., 0.)
        points = np.array([s, torus_point(frame, 352., 354.), torus_point(frame, 353., 356.),
                           torus_point(frame, 8., 9.), torus_point(frame, 10., 11.)])
        mesh = pv.PolyData(points, faces=[3, 0, 1, 2, 3, 0, 3, 4])
        mesh.cell_data['face_id'] = [0, 0]
        mesh.cell_data['original_cell_ids'] = [50, 72]
        layer, _, _ = build_planar_pattern_layer(mesh, {}, {0: (frame, stripe(mapping=TORUS_MAPPING))})
        self.assertEqual(layer.n_points, mesh.n_points + 1)
        np.testing.assert_array_equal(layer.cell_data['original_cell_ids'], [50, 72])
        facets = layer.faces.reshape(-1, 4)[:, 1:]
        np.testing.assert_allclose(np.asarray(layer.points)[facets], points[[[0, 1, 2], [0, 3, 4]]])
        first_uv, second_uv = layer.active_texture_coordinates[facets[:, 0]]
        self.assertTrue(np.all(first_uv > second_uv))
        self.assertFalse(np.array_equal(layer.active_texture_coordinates[facets[0, 0]],
                                        layer.active_texture_coordinates[facets[1, 0]]))
        indexed_face, recipe = pattern_on(body)
        original = b123d_to_pro_mesh(body)
        real, _, _ = build_planar_pattern_layer(original, {}, {indexed_face: recipe})
        self.assertEqual(real.n_cells, original.n_cells)
        self.assertTrue(np.isfinite(real.active_texture_coordinates).all())

    def test_partial_torus_limits_both_coordinates_and_refuses_nonperiodic_repeat(self):
        frame, _, _ = torus_frame(-40., 65., 120.)
        self.assertFalse(frame.full or frame.full_meridian)
        self.assertAlmostEqual(frame.width, 16. * radians(120.))
        self.assertAlmostEqual(frame.height, 4. * radians(105.))
        points = [torus_point(frame, 60., 52.5), torus_point(frame, 120., 105.)]
        np.testing.assert_allclose(frame.project(points), [(0., 0.), (frame.width / 2, frame.height / 2)], atol=1.e-8)
        with self.assertRaisesRegex(ValueError, 'angular trim'):
            frame.project([torus_point(frame, 60., 125.)])
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            effective_cylinder_pattern(frame, stripe(mapping=TORUS_MAPPING, repeat_count=4))

    def test_grid_repeats_fit_native_ring_and_tube_independently(self):
        torus, _, _ = torus_frame()
        selected = validate_planar_pattern(stripe(mapping=TORUS_MAPPING, kind='grid', repeat_count=9, repeat_count_v=7))
        settings, period = effective_cylinder_pattern(torus, selected)
        self.assertAlmostEqual(settings['pitch_mm'], torus.width / 9.)
        self.assertAlmostEqual(settings['pitch_y_mm'], torus.height / 7.)
        self.assertIsNone(period)
        sample = PatternSampling((-torus.width, -torus.height), (torus.width, torus.height), (90, 70))
        pixels = sample_planar_pattern(sample, settings)
        np.testing.assert_array_equal(pixels[:-35, :-45], pixels[35:, 45:])
        for wrong in [stripe(mapping=SPHERE_MAPPING, kind='grid', repeat_count=9, repeat_count_v=7),
                      stripe(mapping=TORUS_MAPPING, repeat_count=9, repeat_count_v=7),
                      stripe(mapping=TORUS_MAPPING, kind='grid', repeat_count_v=7),
                      stripe(mapping=TORUS_MAPPING, kind='grid', repeat_count=9, repeat_count_v=True)]:
            with self.assertRaises(ValueError):
                validate_planar_pattern(wrong)

    def test_image_fit_refuses_to_cross_second_seam_without_supported_placement(self):
        frame, _, _ = torus_frame()
        a = chart_anchor(frame, torus_point(frame, 90., 351.))
        b = chart_anchor(frame, torus_point(frame, 88., 5.))
        with self.assertRaisesRegex(ValueError, 'tube seam'):
            fit_image_between(frame, a, b, across_seam=True)

    def test_two_meridian_trims_cannot_silently_share_the_same_saved_style(self):
        old, original, _ = torus_frame()
        _, updated, _ = torus_frame(-40., 65., 360.)
        index = face_index(original)
        assigned = index.edit_pattern([], [kind_face(original)], stripe())
        self.assertFalse(face_index(updated).resolve_styles(assigned))
        with self.assertRaisesRegex(ValueError, 'Meridian'):
            effective_cylinder_pattern(torus_frame(-40., 65.)[0],
                                       stripe(mapping=TORUS_MAPPING, kind='grid', repeat_count=8, repeat_count_v=8))

    def test_actual_torus_grid_editor_reports_and_saves_two_repeat_controls(self):
        from test_body_appearance import AppearancePanelTest, actor_for
        AppearancePanelTest.setUpClass()
        fixture = AppearancePanelTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.graph = fixture.manager.parametric_graph = primitive('torus', [12., 4.])
        fixture.part = fixture.manager.current_part = fixture.graph.latest_solid
        fixture.actor = actor_for(fixture.part)
        fixture.manager.plotter.actors['main_part'] = fixture.actor
        fixture.browser.refresh(fixture.manager)
        dialog = fixture.open([('face', kind_face(fixture.part))])
        self.assertTrue(dialog._edit_pattern())
        editor = dialog.pattern_editor
        self.assertEqual(editor.title(), 'Toroidal Face Pattern')
        editor.pattern.setCurrentIndex(editor.pattern.findData('grid'))
        editor.seamless.setChecked(True)
        self.assertFalse(editor.fit_meridian.isHidden())
        editor.fit_meridian.setChecked(True)
        editor.repeats.setValue(7)
        editor.meridian_repeats.setValue(5)
        editor.use.click()
        self.assertEqual(dialog.faces[0]['pattern']['repeat_count_v'], 5)
        self.assertIsNotNone(fixture.actor.GetProperty().GetTexture('albedoTex'))
        dialog.finish_preview(QtWidgets.QDialog.Accepted)
        reopened = fixture.open([('face', kind_face(fixture.part))])
        self.assertTrue(reopened._edit_pattern())
        self.assertEqual(reopened.pattern_editor.settings()['repeat_count_v'], 5)
        self.assertEqual(reopened.pattern_editor.settings()['repeat_count'], 7)
