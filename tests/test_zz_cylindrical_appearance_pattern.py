"""Native wrap coordinates, texture seams, portable styles and preview controls."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.planar_pattern_layer import build_planar_pattern_layer
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.cylindrical_appearance_pattern import (
    CYLINDER_MAPPING, cylinder_pattern_frame, effective_cylinder_pattern, has_cylinder_pattern_manifest,
)
from UI.model.face_appearance import FaceAppearanceIndex, validate_face_appearances
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.planar_appearance_pattern import PatternSampling, sample_planar_pattern, validate_planar_pattern
from UI.model.planar_image_pattern import image_pattern, import_face_image, sample_image_albedo
from UI.model.snapshot import load_snapshot, save_snapshot
import test_body_appearance as appearance_fixture
from test_face_image_texture import _rewrite_archive, _source_image


def cylindrical_index(shape):
    return next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)


def flat_indices(shape):
    return [i for i, f in enumerate(shape.faces()) if f.geom_type == cad.GeomType.PLANE]


def band(angle=360., radius=9., height=13.):
    return cad.Solid.make_cylinder(radius, height, cad.Plane((3., -2., 4.), x_dir=(0, 1, 0)), angle=angle)


def frame_at(shape):
    return cylinder_pattern_frame(shape.faces()[cylindrical_index(shape)], shape)


def stripe(**overrides):
    return {'kind': 'stripes', 'pitch_mm': 4., 'angle_deg': 0., 'strength': 61, **overrides}


def xyz(frame, degree, station=0.):
    angle = math.radians(degree)
    return (np.asarray(frame.origin) + frame.radius
            * (np.asarray(frame.radial_x) * math.cos(angle) + np.asarray(frame.radial_y) * math.sin(angle))
            + station * np.asarray(frame.axis))


def validate_group(frame, settings):
    return effective_cylinder_pattern(frame, validate_planar_pattern(settings))


def face_index(shape, names=('roll',)):
    from UI.main.body_coloring import body_face_owners
    bodies = list(shape.solids())
    return FaceAppearanceIndex(shape, bodies, names, body_face_owners(shape, bodies))


class CylindricalFrameTest(unittest.TestCase):
    def test_full_band_width_is_circumference_and_origin_is_chart_center(self):
        frame = frame_at(band())
        self.assertTrue(frame.full)
        self.assertAlmostEqual(frame.height, 13.)
        self.assertAlmostEqual(frame.width, 18. * math.pi)
        self.assertAlmostEqual(frame.angular_span, 2 * math.pi)
        coords = frame.project([xyz(frame, 0, -6.5), xyz(frame, 180, 0), xyz(frame, 270, 6.5)])
        np.testing.assert_allclose(coords, [[-frame.width / 2, -6.5], [0, 0], [frame.width / 4, 6.5]], atol=2e-8)

    def test_partial_band_uses_its_native_start_and_both_axial_rims(self):
        frame = frame_at(band(137.))
        self.assertFalse(frame.full)
        self.assertAlmostEqual(frame.width, math.radians(137.) * frame.radius)
        coords = frame.project([xyz(frame, 0, -6.5), xyz(frame, 68.5, 0), xyz(frame, 137., 6.5)])
        np.testing.assert_allclose(coords, [[-frame.width / 2, -6.5], [0, 0], [frame.width / 2, 6.5]], atol=2e-8)

    def test_projection_is_invariant_under_off_axis_rigid_body_placement(self):
        for angle in (85., 360.):
            with self.subTest(angle=angle):
                body = band(angle)
                old = frame_at(body)
                placement = cad.Pos(7., -18., 23.) * cad.Rot(35., -61., 22.)
                moved = body.moved(placement)
                new = frame_at(moved)
                angles = [0, angle / 7, angle / 2, .8 * angle]
                old_uv = old.project([xyz(old, degrees, 2.) for degrees in angles])
                new_uv = new.project([xyz(new, degrees, 2.) for degrees in angles])
                np.testing.assert_allclose(old_uv, new_uv, atol=2e-7, rtol=0.)
                transform = cad.Matrix(placement.wrapped.Transformation())
                moved_vertex = cad.Vector(*xyz(old, angle / 3)).transform(transform)
                np.testing.assert_allclose(new.project([tuple(moved_vertex)]),
                                           old.project([xyz(old, angle / 3)]), atol=2e-7, rtol=0.)

    def test_inward_native_cylindrical_bore_uses_same_metric_width(self):
        stock = cad.Solid.make_cylinder(13, 16)
        tool = cad.Solid.make_cylinder(5, 20, cad.Plane((0, 0, -2)))
        body = (stock - tool).solids()[0]
        inner = next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER
                     and face.area < 2 * math.pi * 8 * 16)
        frame = cylinder_pattern_frame(inner, body)
        self.assertAlmostEqual(frame.radius, 5.)
        self.assertAlmostEqual(frame.width, 10 * math.pi)
        self.assertAlmostEqual(frame.height, 16.)
        np.testing.assert_allclose(frame.project([xyz(frame, 91., 2.)]),
                                   [[5 * math.radians(91) - frame.width / 2, 2]], atol=2e-7)

    def test_planar_cap_is_not_a_cylinder_texture_support(self):
        body = band()
        with self.assertRaisesRegex(ValueError, 'regular cylindrical side'):
            cylinder_pattern_frame(body.faces()[flat_indices(body)[0]], body)

    def test_partial_face_rejects_points_outside_angular_or_axial_trim(self):
        frame = frame_at(band(120))
        for point in (xyz(frame, 122.), xyz(frame, 30, 7.), [0., 0., 0.]):
            with self.subTest(point=point), self.assertRaisesRegex(ValueError, 'outside'):
                frame.project([point])

    def test_native_boundaries_are_invariant_to_rounding_near_zero(self):
        frame = frame_at(band())
        values = frame.project([xyz(frame, 0), xyz(frame, -1.e-6), xyz(frame, 1.e-6)])
        np.testing.assert_allclose(values, [[-frame.width / 2, 0.]] * 3, atol=2e-9)

    def test_two_uv_positions_share_only_the_actual_periodic_seam(self):
        frame = frame_at(band())
        face_corners = np.array([[xyz(frame, 0., -2), xyz(frame, 12., -2), xyz(frame, 0., 2)],
                                 [xyz(frame, 0., -2), xyz(frame, 345., -2), xyz(frame, 0., 2)]])
        corner_flags = frame.seam_branches(face_corners)
        np.testing.assert_array_equal(corner_flags, [[False, False, False], [True, False, True]])
        uv = frame.project(face_corners, corner_flags)
        self.assertAlmostEqual(uv[0, 0, 0], -frame.width / 2)
        self.assertAlmostEqual(uv[1, 0, 0], frame.width / 2)
        self.assertTrue(np.all(np.ptp(uv[:, :, 0], axis=1) < frame.width / 8))

    def test_a_triangle_that_really_crosses_seam_is_refused_not_stretched(self):
        frame = frame_at(band())
        corners = np.array([[xyz(frame, 5, 0), xyz(frame, 355, -1), xyz(frame, 350, 1)]])
        with self.assertRaisesRegex(ValueError, 'crosses the cylindrical texture seam'):
            frame.seam_branches(corners)

    def test_synthetic_shared_seam_vertex_is_split_in_uv_only(self):
        frame = frame_at(band())
        coords = np.array([xyz(frame, 0., -2), xyz(frame, 12., -2), xyz(frame, 0., 2), xyz(frame, 345., -2)])
        mesh = pv.PolyData(coords, [3, 0, 1, 2, 3, 0, 3, 2])
        mesh.cell_data['face_id'] = [7, 7]
        mesh.cell_data['original_cell_ids'] = [102, 110]
        mesh.point_data['source scalar'] = np.arange(4)
        mesh = mesh.compute_normals(cell_normals=False, point_normals=True)
        layer, orm, albedo = build_planar_pattern_layer(mesh, {7: (23, 18)}, {7: (frame, stripe(mapping='cylinder'))})
        self.assertEqual(mesh.n_points, 4)
        self.assertEqual(layer.n_points, 6)
        np.testing.assert_array_equal(layer.cell_data['original_cell_ids'], [102, 110])
        points = layer.faces.reshape((-1, 4))[:, 1:]
        np.testing.assert_allclose(layer.points[points], mesh.points[mesh.faces.reshape((-1, 4))[:, 1:]])
        self.assertEqual(layer.active_normals.shape, (6, 3))
        self.assertEqual(layer.point_data['source scalar'].tolist(), [0, 1, 2, 3, 0, 2])
        atlas_x = layer.active_texture_coordinates[points][:, :, 0]
        self.assertGreater(float(atlas_x[1, 0] - atlas_x[0, 0]), .5)
        self.assertTrue(np.all(np.ptp(atlas_x, axis=1) < .1))
        self.assertIsNone(mesh.active_texture_coordinates)
        self.assertIsNotNone(orm)
        self.assertIsNotNone(albedo)


    def test_native_mixed_mesh_keeps_atlas_alignment_and_canonical_triangle_mapping(self):
        shape = band(360)
        cylinder, cap = cylindrical_index(shape), flat_indices(shape)[0]
        index = face_index(shape)
        records = index.edit_pattern([], [cylinder, cap], stripe(angle_deg=30.))
        styles = index.resolve_styles(records)
        pattern = {i: (index.pattern_frame(i, style['pattern']), style['pattern']) for i, style in styles.items()}
        original = b123d_to_pro_mesh(shape)
        original_faces = original.faces.reshape((-1, 4))[:, 1:]
        output, orm, texture = build_planar_pattern_layer(original, {cylinder: (20, 72), cap: (60, 42)}, pattern)
        np.testing.assert_array_equal(original.cell_data['face_id'], output.cell_data['face_id'])
        np.testing.assert_array_equal(original.cell_data['original_cell_ids'], output.cell_data['original_cell_ids'])
        output_faces = output.faces.reshape((-1, 4))[:, 1:]
        np.testing.assert_allclose(original.points[original_faces], output.points[output_faces], atol=1e-8)
        row = np.asarray(output.cell_data['face_id']) == cylinder
        uv = output.active_texture_coordinates[output_faces[row]]
        self.assertLess(float(np.max(np.ptp(uv[:, :, 0], axis=1))), .08)
        self.assertTrue(np.all(uv >= 0.))
        self.assertTrue(np.all(uv <= 1.))
        self.assertEqual(orm.to_array().shape, texture.to_array().shape)
        self.assertGreater(len(np.unique(texture.to_array())), 12)


class CylinderPatternStyleTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name).resolve()
        source = self.directory / 'local-wrap-preview.png'
        _source_image(source)
        self.image = import_face_image(source)
        source.unlink()
        self.body = band()
        self.frame = frame_at(self.body)

    def test_explicit_repeat_count_sets_arc_pitch_without_overwriting_saved_nominal_width(self):
        recipe = validate_planar_pattern(stripe(mapping=CYLINDER_MAPPING, repeat_count=7))
        shown, period = effective_cylinder_pattern(self.frame, recipe)
        self.assertAlmostEqual(shown['pitch_mm'], self.frame.width / 7)
        self.assertEqual(recipe['pitch_mm'], 4.)
        self.assertIsNone(period)

    def test_repeat_image_has_identical_pixels_on_both_sides_of_the_seam(self):
        pattern = image_pattern(self.image, width=3., x=7.1, y=-.37, placement='repeat')
        recipe, period = validate_group(self.frame, {**pattern, 'mapping': CYLINDER_MAPPING, 'repeat_count': 9})
        self.assertAlmostEqual(recipe['width_mm'], self.frame.width / 9)
        self.assertIsNone(period)
        rows = np.linspace(-6, 6, 49)
        samples = sample_image_albedo([-.5 * self.frame.width, .5 * self.frame.width], rows, recipe)
        np.testing.assert_array_equal(samples[:, 0], samples[:, 1])
        self.assertGreater(len(np.unique(samples.reshape(-1, 3), axis=0)), 4)

    def test_rotated_single_image_can_cross_chart_seam_without_overlap(self):
        center = self.frame.width / 2 - .25
        style = image_pattern(self.image, x=center, y=.7, width=6., angle=35.)
        wrapped, period = validate_group(self.frame, {**style, 'mapping': CYLINDER_MAPPING, 'across_seam': True})
        samples = sample_image_albedo([-self.frame.width / 2, self.frame.width / 2, 0], [.7], wrapped,
                                      periodic_x=period)
        np.testing.assert_array_equal(samples[0, 0], samples[0, 1])
        np.testing.assert_array_equal(samples[0, 2], (255, 255, 255))
        self.assertFalse(np.all(samples[0, 0] == 255))
        original = sample_image_albedo([-self.frame.width / 2], [.7], style)
        np.testing.assert_array_equal(original[0, 0], (255, 255, 255))

    def test_pattern_placement_is_calculated_on_arc_length_not_chord(self):
        doubled = frame_at(band(radius=18.))
        low, high = map(lambda frame: frame.project([xyz(frame, 47.), xyz(frame, 33.)]), [self.frame, doubled])
        self.assertAlmostEqual(high[0][0] - high[1][0], 2 * (low[0][0] - low[1][0]))
        self.assertAlmostEqual(low[0][0] - low[1][0], self.frame.radius * math.radians(14))

    def test_partial_side_refuses_seam_modes_but_keeps_ordinary_texture(self):
        partial = frame_at(band(120.))
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            validate_group(partial, stripe(mapping=CYLINDER_MAPPING, repeat_count=8))
        style = stripe(mapping=CYLINDER_MAPPING, angle_deg=35.)
        value, period = validate_group(partial, style)
        self.assertEqual(value, style)
        self.assertIsNone(period)

    def test_wrapped_decal_refuses_overlap_from_rotated_tall_image(self):
        frame = frame_at(band(radius=3.))
        settings = image_pattern(self.image, width=30., angle=36.)
        with self.assertRaisesRegex(ValueError, 'overlapping across the seam'):
            validate_group(frame, {**settings, 'mapping': CYLINDER_MAPPING, 'across_seam': True})

    def test_mapping_names_and_seam_options_are_validated_as_one_recipe(self):
        records = (
            stripe(mapping='ellipsoid'), stripe(repeat_count=5), stripe(mapping=CYLINDER_MAPPING, repeat_count=True),
            stripe(mapping=CYLINDER_MAPPING, repeat_count=97), stripe(mapping=CYLINDER_MAPPING, repeat_count=0),
            stripe(mapping=CYLINDER_MAPPING, repeat_count=6, angle_deg=7.),
            stripe(mapping=CYLINDER_MAPPING, across_seam=True),
            {**image_pattern(self.image), 'mapping': CYLINDER_MAPPING, 'across_seam': False},
            {**image_pattern(self.image), 'mapping': CYLINDER_MAPPING, 'repeat_count': 8},
            {**image_pattern(self.image, placement='repeat'), 'mapping': CYLINDER_MAPPING, 'across_seam': True},
        )
        for invalid in records:
            with self.subTest(invalid=invalid.keys()), self.assertRaises(ValueError):
                validate_planar_pattern(invalid)

    def test_mixed_ordinary_assignments_get_per_face_mapping_and_preserve_existing_style(self):
        index = face_index(self.body)
        cylinder, cap = cylindrical_index(self.body), flat_indices(self.body)[0]
        colored = index.edit([], [cylinder], '#a6b93a', finish={'roughness': 34, 'metalness': 17})
        records = index.edit_pattern(colored, [cap, cylinder], stripe())
        result = index.resolve_styles(records)
        self.assertEqual(result[cylinder]['color'], '#a6b93a')
        self.assertEqual(result[cylinder]['finish'], colored[0]['finish'])
        self.assertEqual(result[cylinder]['pattern']['mapping'], CYLINDER_MAPPING)
        self.assertNotIn('mapping', result[cap]['pattern'])
        reset = index.edit_pattern(records, [cylinder], None)
        self.assertEqual(index.resolve_styles(reset)[cylinder], colored[0])
        self.assertIn('pattern', index.resolve_styles(reset)[cap])

    def test_mixed_seamless_assignment_is_atomic_and_refuses_flat_face(self):
        index = face_index(self.body)
        cylinder, cap = cylindrical_index(self.body), flat_indices(self.body)[0]
        prior = index.edit_pattern([], [cylinder], stripe())
        with self.assertRaisesRegex(ValueError, 'complete cylindrical'):
            index.edit_pattern(prior, [cap, cylinder], stripe(mapping=CYLINDER_MAPPING, repeat_count=7))
        self.assertEqual(len(prior), 1)
        self.assertNotIn('repeat_count', prior[0]['pattern'])

    def test_pattern_face_identity_survives_moves_but_not_radius_edits(self):
        old = face_index(self.body)
        index = cylindrical_index(self.body)
        records = old.edit_pattern([], [index], stripe())
        moved = self.body.moved(cad.Pos(4, 9, 8) * cad.Rot(31, -21, 17))
        resolved = face_index(moved).resolve_styles(records)
        self.assertIn(cylindrical_index(moved), resolved)
        self.assertEqual(face_index(band(radius=9.0004)).resolve_styles(records), {})

    def test_new_archive_checks_mapping_and_round_trips_without_image_file(self):
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [9., 13.]})
        graph = FeatureGraph([cylinder])
        solid = graph.latest_solid
        index = face_index(solid, graph.body_names[cylinder.id])
        face = cylindrical_index(solid)
        image = {**image_pattern(self.image, width=4., x=27., angle=30.),
                 'mapping': CYLINDER_MAPPING, 'across_seam': True}
        records = index.edit_pattern([], [face], image)
        archive = self.directory / 'wrap.fcad'
        save_snapshot(archive, solid, [], [], feature_graph=graph, view={'face_appearances': records})
        with ZipFile(archive) as file:
            manifest = json.loads(file.read('manifest.json'))
        self.assertEqual(manifest['version'], 262)
        self.assertTrue(has_cylinder_pattern_manifest(manifest))
        self.assertNotIn('local-wrap-preview.png', json.dumps(manifest))
        self.assertEqual(load_snapshot(archive, include_view=True)[-1]['face_appearances'], records)
        old = self.directory / 'old-version.fcad'
        _rewrite_archive(archive, old, lambda m: m.update(version=261))
        with self.assertRaisesRegex(ValueError, 'cylindrical face texture'):
            load_snapshot(old)

    def test_invalid_archive_cannot_relabel_nontexture_feature_as_wrap(self):
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [9., 13.]})
        graph = FeatureGraph([cylinder])
        path = self.directory / 'plain.fcad'
        save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
        wrong = self.directory / 'wrong.fcad'
        _rewrite_archive(path, wrong, lambda m: m.update(version=262))
        with self.assertRaisesRegex(ValueError, 'cylindrical face texture'):
            load_snapshot(wrong)


class CylindricalAppearancePanelTest(unittest.TestCase):
    def setUp(self):
        appearance_fixture.AppearancePanelTest.setUpClass()
        fixture = self.fixture = appearance_fixture.AppearancePanelTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        first = Feature.create('Roller', 'primitive', {'type': 'cylinder', 'dimensions': [8, 12.]})
        graph = FeatureGraph([first])
        fixture.graph = fixture.manager.parametric_graph = graph
        fixture.part = fixture.manager.current_part = graph.latest_solid
        fixture.actor = appearance_fixture.actor_for(fixture.part)
        fixture.manager.plotter.actors['main_part'] = fixture.actor
        fixture.browser.refresh(fixture.manager)
        self.face = cylindrical_index(fixture.part)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name).resolve() / 'texture.png'
        _source_image(self.source)

    def open(self):
        return self.fixture.open([('face', self.face)])

    def test_cylinder_procedural_editor_is_embedded_and_updates_draft_only(self):
        dialog = self.open()
        self.assertTrue(dialog._edit_pattern())
        editor = dialog.pattern_editor
        self.assertIs(editor.parentWidget(), dialog)
        self.assertEqual(editor.title(), 'Cylindrical Face Pattern')
        self.assertIn('Unwrapped size', editor.chart_label.text())
        editor.seamless.setChecked(True)
        editor.repeats.setValue(9)
        self.assertFalse(editor.pitch.isEnabled())
        self.assertFalse(editor.angle.isEnabled())
        editor.use.click()
        self.assertEqual(dialog.faces[0]['pattern']['repeat_count'], 9)
        self.assertFalse(self.fixture.browser.face_appearance_snapshot())
        self.assertIsNotNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))
        dialog.finish_preview(QtWidgets.QDialog.Rejected)
        self.assertIsNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))

    def test_cylinder_image_editor_commits_fitted_repeats_and_reopens_after_source_removed(self):
        dialog = self.open()
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        self.assertEqual(editor.title(), 'Cylindrical Image Texture')
        self.assertTrue(editor._full_selection)
        self.assertTrue(editor._chart.full)
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        editor.placement.setCurrentIndex(1)
        editor.seamless.setChecked(True)
        editor.repeat_count.setValue(6)
        self.assertFalse(editor.width_box.isEnabled())
        editor.request_preview()
        dialog.finish_preview(QtWidgets.QDialog.Accepted)
        self.source.unlink()
        saved, = self.fixture.browser.face_appearance_snapshot()
        self.assertEqual(saved['pattern']['repeat_count'], 6)
        self.assertEqual(saved['pattern']['mapping'], CYLINDER_MAPPING)
        self.assertIsNotNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))
        next_dialog = self.open()
        self.assertTrue(next_dialog._edit_image_pattern())
        reopened = next_dialog.image_pattern_editor
        self.assertEqual(reopened.settings(), saved['pattern'])
        self.assertTrue(reopened.seamless.isChecked())
        self.assertEqual(reopened.repeat_count.value(), 6)

    def test_wrapped_decal_error_keeps_draft_atomic(self):
        dialog = self.open()
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        editor.across_seam.setChecked(True)
        editor.width_box.setValue(110.)
        editor.request_preview()
        self.assertIn('overlapping across the seam', editor.message.text())
        self.assertFalse(dialog.faces)
        self.assertIsNone(self.fixture.actor.GetProperty().GetTexture('albedoTex'))

    def test_dragging_unwrapped_chart_uses_model_scale_without_painting_until_apply(self):
        dialog = self.open()
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        dialog.show()
        QtWidgets.QApplication.processEvents()
        chart = editor.preview
        rect = chart._chart_rect()
        self.assertTrue(rect.isValid())
        center = rect.center().toPoint()
        delta = QtCore.QPoint(11, -7)
        QtTest.QTest.mousePress(chart, QtCore.Qt.LeftButton, pos=center)
        QtTest.QTest.mouseMove(chart, center + delta)
        QtTest.QTest.mouseRelease(chart, QtCore.Qt.LeftButton, pos=center + delta)
        self.assertAlmostEqual(editor.settings()['offset_x_mm'], 11. * editor._chart.width / rect.width(), places=5)
        self.assertAlmostEqual(editor.settings()['offset_y_mm'], 7. * editor._chart.height / rect.height(), places=5)
        self.assertFalse(dialog.faces)
        self.assertFalse(self.fixture.browser.face_appearance_snapshot())

    def test_switching_target_hides_editor_and_cannot_paint_new_face_with_stale_recipe(self):
        dialog = self.open()
        self.assertTrue(dialog._edit_pattern())
        planned = dialog.pattern_editor.settings()
        dialog.targets = {flat_indices(self.fixture.part)[0]}
        dialog._refresh_reset()
        self.assertTrue(dialog.pattern_editor.isHidden())
        self.assertFalse(dialog._apply_procedural_pattern(planned))
        self.assertFalse(dialog.faces)
