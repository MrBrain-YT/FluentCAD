"""One-sided Form repair keeps the other authored displacement exactly."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import FORM_PLANE_KIND, FORM_PLANE_WEIGHTED_METRIC, FormPlaneProjectionError, form_chart
from UI.model.form_plane_cross_refinement import (
    FORM_PLANE_LOCAL_CROSS, FORM_PLANE_LOCAL_CROSS_ARCHIVE, form_cross_pair_displacement, move_form_cross_pair,
)
from UI.model.form_plane_repair import reduce_form_cross_movement_preserving, reduce_form_cross_pair_movement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_cross_refinement import base_case, insert, set_pair
from test_form_plane_local_column import sample, surface


_REQUEST = {'row_pole': 2, 'row_delta': (.4, 0., .03), 'column_pole': 2, 'column_delta': (.4, 0., -.02)}


def offsets(parameters, axis):
    return parameters[FORM_PLANE_LOCAL_CROSS][axis]['offsets_xyz']


class ProtectedFormCrossMovementTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_both_protected_choices_keep_all_three_coordinates_of_one_move_in_full(self):
        args = set_pair(insert(base_case()))
        before = deepcopy(args)
        frame = cad.Plane(origin=(4., -7., 13.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        with self.assertRaises(FormPlaneProjectionError):
            move_form_cross_pair(args, **_REQUEST)
        proposals = {}
        for protected in ('row', 'column'):
            with self.subTest(protected=protected):
                reviewed = reduce_form_cross_movement_preserving(args, protected=protected, plane=frame, **_REQUEST)
                self.assertEqual(reviewed.protected, protected)
                self.assertEqual(reviewed.proposal[FORM_PLANE_WEIGHTED_METRIC], args[FORM_PLANE_WEIGHTED_METRIC])
                self.assertEqual(form_chart(reviewed.proposal).u_knots, form_chart(args).u_knots)
                self.assertEqual(form_chart(reviewed.proposal).v_knots, form_chart(args).v_knots)
                self.assertLessEqual(form_chart(reviewed.proposal).projection_bound, .830000001)
                for axis, factor in (('row', reviewed.row_fraction), ('column', reviewed.column_fraction)):
                    if axis == protected:
                        self.assertEqual(factor, 1.)
                    else:
                        self.assertGreater(factor, 0.)
                        self.assertLess(factor, 1.)
                    actual, original = offsets(reviewed.proposal, axis), offsets(args, axis)
                    expected = list(original)
                    expected[2] = [old+factor*step for old, step in zip(
                        original[2], _REQUEST[f'{axis}_delta'], strict=True)]
                    self.assertEqual(actual, expected)
                preview = BRepAdaptor_Surface(reviewed.surface.face.wrapped, True)
                untouched = surface(args, frame)
                for u, v in ((.8, .83), (.66, .72), (1., 1.)):
                    self.assert_point(sample(preview, u, v), sample(untouched, u, v))
                _, draft = form_cross_pair_displacement(args, **_REQUEST)
                solely_protected = (draft(1., column_fraction=0.) if protected == 'row'
                                    else draft(0., column_fraction=1.))
                original_side = surface(solely_protected, frame)
                u, v = (.73, .13) if protected == 'row' else (.21, .71)
                self.assert_point(sample(preview, u, v), sample(original_side, u, v))
                proposals[protected] = reviewed.proposal
        self.assertNotEqual(proposals['row'], proposals['column'])
        self.assertEqual(args, before)
        common = reduce_form_cross_pair_movement(args, **_REQUEST)
        self.assertLess(common.fraction, 1.)
        self.assertNotIn(common.proposal, proposals.values())

    def test_requested_direction_and_pole_identity_do_not_change_on_an_unweighted_repair(self):
        args = set_pair(insert(base_case(weighted=False)))
        request = {**_REQUEST, 'row_delta': (.27, -.06, .12), 'column_delta': (.8, .1, -.18)}
        result = reduce_form_cross_movement_preserving(args, protected='row', **request)
        self.assertEqual(result.row_fraction, 1.)
        self.assertGreater(result.column_fraction, 0.)
        self.assertLess(result.column_fraction, 1.)
        original = offsets(args, 'column')[2]
        adjusted = offsets(result.proposal, 'column')[2]
        move = cad.Vector(adjusted)-cad.Vector(original)
        self.assert_point(move, result.column_fraction*cad.Vector(request['column_delta']))
        self.assertNotIn(FORM_PLANE_WEIGHTED_METRIC, result.proposal)
        self.assertTrue(result.surface.face.is_valid)
        self.assertEqual(form_chart(result.proposal).control_rows, form_chart(args).control_rows)

    def test_does_not_reduce_a_certified_full_move_or_change_an_uncertified_protected_move(self):
        args = set_pair(insert(base_case()))
        baseline = deepcopy(args)
        with self.assertRaisesRegex(ValueError, 'already passes'):
            reduce_form_cross_movement_preserving(args, protected='row', **{
                **_REQUEST, 'row_delta': (.05, 0., .05), 'column_delta': (.03, 0., -.02)})
        with self.assertRaisesRegex(ValueError, 'could not be certified on its own'):
            reduce_form_cross_movement_preserving(args, protected='column', **{
                **_REQUEST, 'column_delta': (.8, .1, -.18)})
        with self.assertRaisesRegex(ValueError, 'nonzero movements for both'):
            reduce_form_cross_movement_preserving(args, protected='row', **{
                **_REQUEST, 'row_delta': (0., 0., 0.)})
        with self.assertRaisesRegex(ValueError, 'must stay at its full length'):
            reduce_form_cross_movement_preserving(args, protected='both', **_REQUEST)
        self.assertEqual(args, baseline)

    def test_affine_draft_validates_fractions_and_common_calls_remain_identical(self):
        args = set_pair(insert(base_case()))
        _, draft = form_cross_pair_displacement(args, **_REQUEST)
        self.assertEqual(draft(.33), draft(.33, column_fraction=.33))
        self.assertEqual(draft(0.), args)
        for row, column in ((-.02, .4), (.3, 1.01), (float('nan'), .3), (0., float('inf')), (True, .4), (.4, '0.2')):
            with self.subTest(row=row, column=column), self.assertRaisesRegex(ValueError, 'movement fraction'):
                draft(row, column_fraction=column)

    def test_only_final_offsets_are_persisted_and_native_surface_reopens_at_same_locations(self):
        args = set_pair(insert(base_case()))
        proposal = reduce_form_cross_movement_preserving(args, protected='column', **_REQUEST)
        sheet = Feature.create('Проверочное пересечение Form', FORM_PLANE_KIND, proposal.proposal)
        graph = FeatureGraph([sheet])
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Reviewed crossing repair.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], FORM_PLANE_LOCAL_CROSS_ARCHIVE)
        self.assertEqual(opened.feature_step(sheet.id).parameters, proposal.proposal)
        self.assertEqual(set(proposal.proposal), set(args))
        actual = BRepAdaptor_Surface(opened.results[sheet.id].face.wrapped, True)
        preview = BRepAdaptor_Surface(proposal.surface.face.wrapped, True)
        for u, v in ((.07, .16), (.22, .31), (.37, .1), (.58, .69), (1., 1.)):
            self.assert_point(sample(actual, u, v), sample(preview, u, v))
