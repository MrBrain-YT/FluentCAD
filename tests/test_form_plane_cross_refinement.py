"""Crossing exact local row/column edits use one certified native B-spline net."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import (
    FORM_PLANE_KIND, FORM_PLANE_WEIGHTED_METRIC, FormPlaneProjectionError, bake_form_refinement,
    form_chart, insert_local_column_knot, insert_local_knot, set_local_form_column_pole, verify_weighted_form_plane,
)
from UI.model.form_plane_cross_refinement import (
    FORM_PLANE_LOCAL_CROSS, FORM_PLANE_LOCAL_CROSS_ARCHIVE, insert_form_local_cross, move_form_cross_pair, set_form_cross_pole,
)
from UI.model.form_plane_repair import reduce_form_cross_pair_movement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_local_column import sample, surface
from test_form_plane_weighted import non_affine_fixture


def insert(args):
    return insert_form_local_cross(args, row=0, u_at=.31, column=0, v_at=.37)


def base_case(weighted=True):
    args = non_affine_fixture()
    if weighted:
        return verify_weighted_form_plane(args)
    args.pop('offsets_uv')
    return args


def set_pair(cross):
    cross = set_form_cross_pole(cross, 'row', 2, [.05, -.03, .22])
    return set_form_cross_pole(cross, 'column', 2, [-.04, .04, .32])


class FormPlaneCrossRefinementTest(TestCase):
    def assert_point(self, first, second):
        self.assertLess((first - second).length, 2.e-8)

    def test_exact_double_insertion_does_not_change_weighted_or_plain_surface(self):
        for weighted in (True, False):
            with self.subTest(weighted=weighted):
                base = base_case(weighted)
                original = deepcopy(base)
                cross = insert(base)
                frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
                original_surface, exact = surface(base, frame), surface(cross, frame)
                for u, v in ((0., 0.), (.11, .13), (.31, .37), (.74, .82), (1., 1.)):
                    self.assert_point(sample(original_surface, u, v), sample(exact, u, v))
                chart = form_chart(cross)
                self.assertEqual(form_chart(base).control_rows, chart.control_rows)
                self.assertEqual(chart.local_cross.support_u, (0., .5))
                self.assertEqual(chart.local_cross.support_v, (0., 1./3.))
                self.assertEqual((chart.u_knots.count(.31), chart.v_knots.count(.37)), (1, 1))
                self.assertLess(chart.projection_bound, 1.)
                self.assertEqual(base, original)

    def test_joint_edits_match_independent_patches_by_exact_superposition_including_overlap(self):
        base = base_case()
        cross = insert(base)
        both = set_pair(cross)
        row = insert_local_knot(base, 0, .31)
        row['local_row']['offsets'][2] = .22
        row['local_row']['offsets_uv'] = [[0., 0.] for _ in row['local_row']['offsets']]
        row['local_row']['offsets_uv'][2] = [.05, -.03]
        column = set_local_form_column_pole(insert_local_column_knot(base, 0, .37), 2, [-.04, .04, .32])

        old, combo, row_only, column_only, baked = (
            surface(args) for args in (base, both, row, column, bake_form_refinement(both)))
        for u, v in ((.11, .12), (.24, .24), (.31, .29), (.67, .18), (.23, .59), (.74, .66)):
            p, a, b = tuple(sample(part, u, v) for part in (old, row_only, column_only))
            self.assert_point(sample(combo, u, v), a + b - p)
            self.assert_point(sample(baked, u, v), sample(combo, u, v))
        # Neither edit leaks outside its original compact transverse support.
        self.assert_point(sample(combo, .71, .61), sample(old, .71, .61))
        self.assert_point(sample(combo, .71, .17), sample(row_only, .71, .17))
        self.assert_point(sample(combo, .21, .64), sample(column_only, .21, .64))
        self.assertGreater((sample(combo, .2, .14) - sample(row_only, .2, .14)).length, 1.e-3)
        self.assertGreater((sample(combo, .2, .14) - sample(column_only, .2, .14)).length, 1.e-3)
        chart = form_chart(both)
        self.assertEqual(chart.control_rows, form_chart(base).control_rows)
        self.assertEqual(both[FORM_PLANE_WEIGHTED_METRIC], base[FORM_PLANE_WEIGHTED_METRIC])
        self.assertEqual(cross[FORM_PLANE_LOCAL_CROSS]['row']['offsets_xyz'][2], [0., 0., 0.])
        self.assertLess(chart.projection_bound, 1.)

    def test_invalid_refinement_and_large_combined_move_are_refused_without_mutation(self):
        base = base_case()
        cross = set_pair(insert(base))
        original = deepcopy(cross)
        with self.assertRaises(FormPlaneProjectionError):
            set_form_cross_pole(cross, 'column', 2, [30., -30., 0.])
        self.assertEqual(cross, original)
        with self.assertRaisesRegex(ValueError, 'regular cage'):
            insert(insert_local_knot(base, 0, .31))
        with self.assertRaisesRegex(ValueError, 'local support'):
            insert_form_local_cross(base, row=3, u_at=.31, column=0, v_at=.37)
        with self.assertRaisesRegex(ValueError, 'separated internal'):
            insert_form_local_cross(base, row=0, u_at=.5, column=0, v_at=.37)
        broken = deepcopy(cross)
        broken[FORM_PLANE_LOCAL_CROSS]['row']['offsets_xyz'].pop()
        with self.assertRaisesRegex(ValueError, 'one XYZ offset'):
            form_chart(broken)

    def test_paired_move_matches_independent_safe_edits_in_either_order(self):
        cross = set_pair(insert(base_case()))
        before = deepcopy(cross)
        source = form_chart(cross)
        move = dict(row_pole=2, row_delta=(.10, -.04, .08), column_pole=2, column_delta=(-.07, .06, -.05))
        changed = move_form_cross_pair(cross, **move)
        row_end = changed[FORM_PLANE_LOCAL_CROSS]['row']['offsets_xyz'][2]
        col_end = changed[FORM_PLANE_LOCAL_CROSS]['column']['offsets_xyz'][2]
        for first, last in ((('row', row_end), ('column', col_end)), (('column', col_end), ('row', row_end))):
            self.assertEqual(changed, set_form_cross_pole(set_form_cross_pole(cross, first[0], 2, first[1]),
                                                          last[0], 2, last[1]))
        self.assertEqual(cross, before)
        self.assertEqual(form_chart(changed).control_rows, source.control_rows)
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_form_cross_pair_movement(cross, **move)

    def test_jointly_rejected_displacement_previews_one_fraction_on_both_exact_vectors(self):
        cross = set_pair(insert(base_case()))
        cross = set_form_cross_pole(cross, 'row', 4, (0., 0., -.12))
        cross = set_form_cross_pole(cross, 'column', 3, (0., 0., .09))
        original = deepcopy(cross)
        row, col = (.4, 0., .03), (.4, 0., -.02)
        request = dict(row_pole=2, row_delta=row, column_pole=2, column_delta=col)
        for single in (dict(request, row_delta=(0., 0., 0.)), dict(request, column_delta=(0., 0., 0.))):
            move_form_cross_pair(cross, **single)
        with self.assertRaises(FormPlaneProjectionError):
            move_form_cross_pair(cross, **request)
        frame = cad.Plane(origin=(5., 6., 7.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        review = reduce_form_cross_pair_movement(cross, plane=frame, **request)
        self.assertGreater(review.fraction, .7)
        self.assertLess(review.fraction, 1.)
        self.assertEqual(cross, original)
        result = form_chart(review.proposal)
        start = form_chart(cross)
        self.assertEqual(review.proposal[FORM_PLANE_WEIGHTED_METRIC], cross[FORM_PLANE_WEIGHTED_METRIC])
        self.assertEqual((result.u_knots, result.v_knots), (start.u_knots, start.v_knots))
        self.assertEqual(result.control_rows, start.control_rows)
        self.assertEqual((result.local_cross.u_weights, result.local_cross.v_weights),
                         (start.local_cross.u_weights, start.local_cross.v_weights))
        self.assertLess(result.projection_bound, .83)
        for axis, vector in (('row', row), ('column', col)):
            old = cross[FORM_PLANE_LOCAL_CROSS][axis]
            new = review.proposal[FORM_PLANE_LOCAL_CROSS][axis]
            self.assertEqual((new['index'], new['at']), (old['index'], old['at']))
            for i, (after, before) in enumerate(zip(new['offsets_xyz'], old['offsets_xyz'], strict=True)):
                target = [x + review.fraction * d for x, d in zip(before, vector, strict=True)] if i == 2 else before
                self.assertEqual(after, target)
        preview = BRepAdaptor_Surface(review.surface.face.wrapped, True)
        oracle = surface(review.proposal, frame)
        old_surface = surface(cross, frame)
        for u, v in ((.1, .2), (.32, .26), (.79, .76)):
            self.assert_point(sample(preview, u, v), sample(oracle, u, v))
        self.assert_point(sample(preview, .79, .76), sample(old_surface, .79, .76))
        self.assertGreater((sample(preview, .32, .26) - sample(old_surface, .32, .26)).length, .005)

    def test_pair_validation_does_not_substitute_a_different_move(self):
        cross = set_pair(insert(base_case()))
        original = deepcopy(cross)
        request = dict(row_pole=2, row_delta=(.1, .1, 0.), column_pole=2, column_delta=(0., .1, 0.))
        for invalid, error in (
            (dict(request, row_pole=True), 'row pole'),
            (dict(request, column_pole=100), 'column pole'),
            (dict(request, row_delta=(0., 0., 0.), column_delta=(0., 0., 0.)), 'at least one'),
            (dict(request, column_delta=(float('inf'), 0., 0.)), 'displacement'),
            (dict(request, row_delta=(0., 0., 10000.)), 'height'),
        ):
            with self.subTest(error=error):
                for command in (move_form_cross_pair, reduce_form_cross_pair_movement):
                    with self.assertRaisesRegex(ValueError, error):
                        command(cross, **invalid)
                self.assertEqual(cross, original)

    def test_native_version_refuses_downgrade_and_preserves_coarse_recipe(self):
        base = base_case()
        cross = set_pair(insert(base))
        plane = Feature.create('Support', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 1.]})
        sheet = Feature.create('Local crossing', FORM_PLANE_KIND, cross, plane.id)
        graph = FeatureGraph([plane, sheet])
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Crossing.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(opened.feature_step(sheet.id).parameters, cross)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], FORM_PLANE_LOCAL_CROSS_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'local crossing Form Plane archive'):
                load_snapshot(old)


    def test_existing_standard_editor_routes_to_existing_cross_recipe(self):
        from UI.main.form_plane_dialog import open_form_plane

        planet = Feature.create('Support', 'datum_plane', {})
        sheet = Feature.create('Refined crossing', FORM_PLANE_KIND, set_pair(insert(base_case())), planet.id)
        graph = FeatureGraph([planet, sheet])
        statuses = []
        owner = SimpleNamespace(
            _direct_model_allowed=lambda: True, report_status=statuses.append,
            action_manager=SimpleNamespace(parametric_graph=graph, current_part=None, active_component_occurrence=None))
        baseline = graph.to_data()
        with patch('UI.main.form_plane_cross_dialog.open_form_plane_cross', return_value=True) as cross:
            self.assertTrue(open_form_plane(owner, edit_id=sheet.id))
        cross.assert_called_once_with(owner, edit_id=sheet.id)
        self.assertEqual(graph.to_data(), baseline)
        self.assertFalse(statuses)
