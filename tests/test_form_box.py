"""One exact closed six-patch Form Box and stable independent solid lineage."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import (FORM_BOX_KIND, FormBoxPatchError, box_cage_selection, box_patches,
                               box_pick_sites, build_form_box, interior_count, native_form_box_volume, transform_box_cage)
from UI.model.form_plane import adjacent_face_strip, form_chart
from UI.model.snapshot import load_snapshot, save_snapshot


def cube():
    spans = [2, 3, 1]
    return {'origin': [7., 8., 9.], 'size': [10., 20., 30.], 'spans': spans,
            'faces': [[0.] * interior_count(spans, i) for i in range(6)]}


class FormBoxTest(unittest.TestCase):
    def test_exact_native_closed_baseline_and_outward_bulge_volume(self):
        args = cube()
        plain = build_form_box(args)
        self.assertAlmostEqual(plain.volume, 6000., places=6)
        top = deepcopy(args)
        top['faces'][5][0] = 4.
        solid = build_form_box(top)
        patches, expected = box_patches(top)
        self.assertEqual(len(patches), 6)
        self.assertEqual(len(solid.faces()), 6)
        self.assertEqual(len(solid.edges()), 12)
        self.assertEqual(len(solid.vertices()), 8)
        self.assertEqual(len(solid.shells()), 1)
        self.assertTrue(solid.shells()[0].wrapped.Closed())
        self.assertGreater(solid.volume, plain.volume)
        self.assertAlmostEqual(native_form_box_volume(solid), expected, places=5)
        self.assertEqual({tuple(vertex.center()) for vertex in solid.vertices()},
                         {tuple(vertex.center()) for vertex in plain.vertices()})
        self.assertTrue(any(face.geom_type == cad.GeomType.BSPLINE for face in solid.faces()))

    def test_two_adjacent_inward_faces_preserve_the_closed_shell_and_exact_volume(self):
        inward = cube()
        inward['faces'][0][0] = -.5
        inward['faces'][3][1] = -.5
        _, exact = box_patches(inward)
        solid = build_form_box(inward)
        self.assertAlmostEqual(native_form_box_volume(solid), exact, places=5)
        self.assertLess(solid.volume, 6000.)
        self.assertTrue(solid.shells()[0].wrapped.Closed())
        self.assertEqual(len(solid.vertices()), 8)

    def test_excessive_inward_values_or_inconsistent_span_grids_are_rejected(self):
        bad = cube()
        bad['faces'][0][0] = -4.
        with self.assertRaisesRegex(ValueError, 'quarter'):
            build_form_box(bad)
        steep = cube()
        steep['faces'][3][0] = -3.
        with self.assertRaisesRegex(ValueError, 'sharply'):
            build_form_box(steep)
        bad = cube()
        bad['spans'][0] = 3
        with self.assertRaises(ValueError):
            box_patches(bad)

    def test_cage_face_transform_moves_actual_poles_without_moving_shared_edges(self):
        args = cube()
        args['faces'][5][0] = .7
        moved = transform_box_cage(args, 5, 1, 1, 'face', translation=(.1, .05, .1),
                                   rotation_axis='z', degrees=3., factor=1.02)
        self.assertIn('face_uv', moved)
        self.assertEqual(moved['faces'][:5], args['faces'][:5])
        self.assertTrue(any(pair != [0., 0.] for pair in moved['face_uv'][5]))
        _, expected = box_patches(moved)
        solid = build_form_box(moved)
        self.assertAlmostEqual(native_form_box_volume(solid), expected, places=5)
        self.assertEqual(len(solid.edges()), 12)
        self.assertEqual({tuple(v.center()) for v in solid.vertices()},
                         {tuple(v.center()) for v in build_form_box(args).vertices()})
        with self.assertRaisesRegex(ValueError, 'fixed'):
            transform_box_cage(args, 5, 0, 1, 'vertex', translation=(.1, 0., 0.),
                               rotation_axis='z', degrees=0., factor=1.)
        with self.assertRaisesRegex(ValueError, 'folding'):
            transform_box_cage(args, 5, 1, 1, 'vertex', translation=(8., 0., 0.),
                               rotation_axis='z', degrees=0., factor=1.)

    def test_repair_diagnostic_locates_depth_and_slope_failures_without_mutation(self):
        for side, depth, problem, marker_count in ((0, -4., 'quarter', 1), (3, -3., 'sharply', 2)):
            with self.subTest(side=side):
                args = cube()
                args['faces'][side][0] = depth
                before = deepcopy(args)
                with self.assertRaisesRegex(FormBoxPatchError, problem) as raised:
                    build_form_box(args)
                error = raised.exception
                self.assertEqual(error.side, side)
                self.assertEqual(error.pole, (1, 1))
                self.assertEqual(len(error.boundary), 4)
                self.assertEqual(len(set(error.boundary)), 4)
                self.assertEqual(len(error.markers), marker_count)
                self.assertEqual(args, before)
                args['faces'][side][0] = -.2
                solid = build_form_box(args)
                self.assertTrue(solid.is_valid)
                self.assertLess(solid.volume, 6000.)

    def test_native_patch_failure_reports_the_affected_side_and_rim(self):
        from UI.model.form_box import build_form_plane

        checkpoint = 0

        def fail_third(*args, **kwargs):
            nonlocal checkpoint
            checkpoint += 1
            if checkpoint == 3:
                raise ValueError('Native surface rejected by fixture.')
            return build_form_plane(*args, **kwargs)

        with patch('UI.model.form_box.build_form_plane', side_effect=fail_third):
            with self.assertRaisesRegex(FormBoxPatchError, 'fixture') as raised:
                build_form_box(cube())
        error = raised.exception
        self.assertEqual(error.side, 2)
        self.assertEqual({y for x, y, z in error.boundary}, {8.})
        self.assertIsNone(error.pole)
        self.assertEqual(error.markers, ())

    def test_regular_pick_markers_use_actual_cell_centers_and_exclude_fixed_rims(self):
        patches, _ = box_patches(cube())
        chart = form_chart(patches[5].arguments)  # 3 x 4 movable poles.
        markers = dict(box_pick_sites(chart, 'face'))
        self.assertEqual(set(markers), {(j, i) for j in range(1, 4) for i in range(1, 3)})
        corners = [chart.control_rows[j][i] for j, i in ((1, 1), (1, 2), (2, 1), (2, 2))]
        self.assertEqual(markers[1, 1], tuple(sum(values) / 4. for values in zip(*corners, strict=True)))
        self.assertEqual(len(box_pick_sites(chart, 'u_edge')), 8)
        self.assertEqual(len(box_pick_sites(chart, 'v_edge')), 9)
        self.assertEqual(dict(box_pick_sites(chart, 'u_row')), dict(box_pick_sites(chart, 'u_edge')))
        self.assertIsNone(adjacent_face_strip((1, 1), (2, 2)))

    def test_row_and_strip_transforms_touch_only_movable_points_of_one_patch(self):
        args = cube()
        patches, _ = box_patches(args)
        chart = form_chart(patches[5].arguments)
        for anchor, mode, expected in (
                ((2, 1), 'u_row', {(2, i) for i in range(1, 4)}),
                ((1, 2), 'v_col', {(j, 2) for j in range(1, 5)}),
                ((1, 2), adjacent_face_strip((1, 1), (1, 2)),
                 {(j, i) for j in (1, 2) for i in range(1, 4)}),
                ((2, 1), adjacent_face_strip((1, 1), (2, 1)),
                 {(j, i) for j in range(1, 5) for i in (1, 2)})):
            with self.subTest(mode=mode):
                self.assertEqual(set(box_cage_selection(chart, *anchor, mode)), expected)
                edited = transform_box_cage(args, 5, *anchor, mode, translation=(0., 0., .5),
                                            rotation_axis='z', degrees=0., factor=1.)
                self.assertEqual(edited['faces'][:5], args['faces'][:5])
                self.assertEqual(edited['faces'][5], [.5 if (j, i) in expected else 0.
                                                     for j in range(1, 5) for i in range(1, 4)])
                self.assertTrue(build_form_box(edited).shells()[0].wrapped.Closed())
        with self.assertRaisesRegex(ValueError, 'fixed'):
            box_cage_selection(chart, 4, 1, 'faces_u')

    def test_signed_and_transformed_archives_preserve_poles(self):
        signed = cube()
        signed['faces'][0][0] = -.5
        transformed = transform_box_cage(cube(), 5, 1, 1, 'vertex', translation=(.1, .05, .2),
                                         rotation_axis='z', degrees=0., factor=1.)
        with tempfile.TemporaryDirectory() as loc:
            for name, args in (('signed', signed), ('transformed', transformed)):
                step = Feature.create('Form box', FORM_BOX_KIND, args)
                graph = FeatureGraph([step])
                path = Path(loc) / f'box-{name}.fcad'
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 151)
                restored = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(restored.features[-1].parameters, graph.features[-1].parameters)

    def test_native_model_edit_preserves_the_neighbor_and_archive_history(self):
        other = Feature.create('Original box', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
        initial = FeatureGraph([other])
        form = Feature.create('Form', FORM_BOX_KIND, cube(), other.id)
        after = initial.inserting(1, [form])
        old_solid, shaped = after.latest_solid.solids()
        self.assertTrue(old_solid.is_same(initial.latest_solid.solids()[0]))
        names = after.body_names[form.id]
        self.assertEqual(names[1], f'body:{form.id}')
        next_args = cube()
        next_args['faces'][5][2] = 2.
        edited = after.replacing(replace(form, parameters=next_args))
        self.assertEqual(edited.body_names[form.id], names)
        self.assertTrue(edited.latest_solid.solids()[0].is_same(old_solid))
        self.assertGreater(edited.latest_solid.solids()[1].volume, shaped.volume)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'box.fcad')
            save_snapshot(path, edited.latest_solid, [], [], feature_graph=edited,
                          graph_history={'undo': [after.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 151)
            *_, restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(restored.features[-1].parameters, next_args)
        self.assertEqual(history['undo'], [after.to_data()])
