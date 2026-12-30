"""Independent checks for crossed extensions and exact changes of T topology."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from scipy.interpolate import BSpline

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError, form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_t_mesh import (
    FORM_PLANE_T_MESH as MESH, create_t_mesh, edit_t_mesh_segments, move_t_mesh_anchors, t_mesh_transform,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
import test_form_plane_t_mesh as legacy


def line(axis, at, lo, hi):
    return {'axis': axis, 'at': at, 'from': lo, 'to': hi}


def source(*, nonuniform=True):
    args = {'origin': [7., -13., 5.], 'span': [11., 16.], 'spans': [3, 3],
            'heights': [.03 * ((i * 13) % 17 - 8) for i in range(36)],
            'offsets_uv': [[.01 * (i % 3), -.012 * (i % 5)] for i in range(36)]}
    if nonuniform:
        args['global_knots'] = {'u': [.23, .62], 'v': [.41, .7]}
    return args


def crossing(args):
    knots = args.get('global_knots', {'u': [1/3, 2/3], 'v': [1/3, 2/3]})
    a, b = knots['v']
    return [line('u', .81, 0., knots['u'][0]), line('v', .12, b, 1.),
            line('v', .55, 0., a), line('v', .55, b, 1.)]


def scipy_lift(chart, other):
    """Reconstruct every comparison pole independently of the model's lift."""
    data = np.asarray(chart.native_rows)
    for own, target in ((chart.u_knots, other.u_knots), (chart.v_knots, other.v_knots)):
        spline = BSpline(own, data.swapaxes(0, 1), 3)
        for knot in sorted(set(target) - set(own)):
            spline = spline.insert_knot(knot)
        data = spline.c
    return data


class TTopologyTest(TestCase):
    def assert_same_surface(self, old, new):
        a, b = form_chart(old), form_chart(new)
        np.testing.assert_allclose(scipy_lift(a, b), scipy_lift(b, a), atol=2.e-9, rtol=0.)
        left, right = legacy.native(old), legacy.native(new)
        for u in (0., .12, .23, .37, .55, .91, 1.):
            for v in (0., .07, .41, .7, .81, .97, 1.):
                self.assertLess(left.Value(u, v).Distance(right.Value(u, v)), 2.e-8)

    def test_interior_crossing_positive_nonconstant_weights_and_local_oracle(self):
        args = source(nonuniform=False)
        segments = crossing(args)
        with self.assertRaisesRegex(ValueError, 'nonintersecting'):
            create_t_mesh(args, segments)
        proposal = list(reversed(deepcopy(segments)))
        result = edit_t_mesh_segments(args, proposal)
        self.assertEqual(proposal, segments[::-1])
        self.assertEqual(result[MESH], {'segments': segments, 'offsets_xyz': []})
        self.assertEqual(result, create_t_mesh(args, segments, certified=True))
        mesh = form_chart(result).t_mesh
        self.assertEqual(mesh.authored_count, 49)
        self.assertIn(('u', 6, 4, 7), mesh.extensions)
        self.assertIn(('v', 6, 3, 7), mesh.extensions)
        self.assertNotIn((6, 6), [a.index for a in mesh.anchors])
        self.assertGreater(mesh.rank_margin, .5)
        self.assertLess(mesh.partition_error, 1.e-12)
        self.assertTrue(all(a.weight > 1.e-8 for a in mesh.anchors))
        self.assertLess(min(a.weight for a in mesh.anchors), .98)
        base = form_chart(args)
        _, matrix, *_ = t_mesh_transform(segments, base.u_knots, base.v_knots, certified=True)
        self.assertEqual(np.linalg.matrix_rank(matrix), mesh.authored_count)
        np.testing.assert_allclose(matrix.sum(axis=1), 1., atol=1.e-12, rtol=0.)
        self.assert_same_surface(args, result)
        moved = move_t_mesh_anchors(result, [(4, 5), (5, 6)], (.01, -.02, .38))
        legacy.TMeshTest.assert_native_oracle(self, moved)
        with self.assertRaises(FormPlaneProjectionError):
            move_t_mesh_anchors(result, [(4, 5)], (90., 0., 0.))

    def test_nonuniform_reexpress_local_xyz_and_reverse_with_exact_coefficient_check(self):
        args = source()
        segments = crossing(args)
        initial = edit_t_mesh_segments(args, segments[1:])
        moved = move_t_mesh_anchors(initial, [(4, 5)], (.01, -.02, .37))
        moved = move_t_mesh_anchors(moved, [(6, 4)], (.007, .01, -.19))
        saved = deepcopy(moved)
        result = edit_t_mesh_segments(moved, segments[::-1])
        self.assertEqual(result['global_knots'], args['global_knots'])
        self.assertEqual([row['anchor'] for row in result[MESH]['offsets_xyz']], [[4, 5], [4, 6], [6, 4]])
        self.assertEqual(moved, saved)
        self.assert_same_surface(moved, result)
        self.assertEqual(result, edit_t_mesh_segments(result, segments[::-1]))
        restored = edit_t_mesh_segments(result, segments[1:])
        self.assert_same_surface(moved, restored)
        self.assertEqual(len(restored[MESH]['offsets_xyz']), 2)
        edited = move_t_mesh_anchors(result, [(5, 6)], (0., 0., .04))
        with self.assertRaisesRegex(ValueError, 'exactly representable'):
            edit_t_mesh_segments(edited, segments[1:])

    def test_non_nested_exchange_remaps_identity_and_rejects_lost_detail_far_from_origin(self):
        args = legacy.base(edited=True)
        args['origin'] = [84000., -63000., 92000.]
        old = create_t_mesh(args, legacy.SEGMENTS)
        moved = move_t_mesh_anchors(old, [(8, 9)], (.01, -.02, .37))
        replace = [line('u', .93, 1/6, 2/6), legacy.SEGMENTS[1]]
        result = edit_t_mesh_segments(moved, replace)
        self.assertEqual(result[MESH]['offsets_xyz'], [{'anchor': [8, 8], 'delta': [.01, -.02, .37]}])
        self.assert_same_surface(moved, result)
        self.assertEqual(edit_t_mesh_segments(result, legacy.SEGMENTS), moved)
        for dz in (.4, 1.e-10):
            local = move_t_mesh_anchors(moved, [(4, 5)], (0., 0., dz))
            before = deepcopy(local)
            with self.assertRaisesRegex(ValueError, 'exactly representable'):
                edit_t_mesh_segments(local, replace)
            self.assertEqual(before, local)

    def test_remove_all_segments_only_if_the_base_can_hold_the_shape(self):
        args = source()
        mesh = edit_t_mesh_segments(args, crossing(args))
        self.assertEqual(edit_t_mesh_segments(mesh, []), args)
        moved = move_t_mesh_anchors(mesh, [(5, 6)], (0., 0., .3))
        with self.assertRaises(ValueError):
            edit_t_mesh_segments(moved, [])
        keys = [a.index for a in form_chart(mesh).t_mesh.anchors]
        translated = move_t_mesh_anchors(mesh, keys, (.03, -.02, .3))
        regular = edit_t_mesh_segments(translated, [])
        self.assertNotIn(MESH, regular)
        self.assert_same_surface(translated, regular)

    def test_disconnected_lines_exceed_legacy_count_within_native_budget(self):
        args = {'origin': [0., 0., 0.], 'span': [12., 15.], 'spans': [8, 1], 'heights': [0.] * 44}
        segments = [line('u', t, k/8, (k + 1)/8)
                    for t in (.05, .12, .4, .6, .87, .94, .98) for k in (0, 2, 4, 6)]
        result = edit_t_mesh_segments(args, segments[::-1])
        mesh = form_chart(result).t_mesh
        self.assertEqual(mesh.authored_count, 107)
        self.assertEqual(len(mesh.junctions), 49)
        self.assert_same_surface(args, result)
        with self.assertRaises(ValueError):
            create_t_mesh(args, segments)
        larger = edit_t_mesh_segments(result, segments + [line('u', .7, 0., 1/8)])
        self.assert_same_surface(result, larger)

    def test_single_patch_and_fine_refinement_keep_the_authored_controls(self):
        from UI.main.form_t_mesh_dialog import supports_t_mesh
        from UI.model.form_t_repair_output import finish_t_mesh
        from UI.model.form_plane_t_mesh import _large_cage

        one = {'origin': [0., 0., 0.], 'span': [120., 150.], 'spans': [1, 1], 'heights': [0.] * 16}
        self.assertTrue(supports_t_mesh(one))
        pair = [line('u', .5, 0., 1.), line('v', .5, .5, 1.)]
        self.assertEqual(len(form_chart(edit_t_mesh_segments(one, pair)).t_mesh.junctions), 1)

        plane = dict(one, spans=[2, 2], heights=[0.] * 25)
        lines = [line(axis, i/32, 0., end) for axis, end in (('u', .5), ('v', 1.))
                 for i in range(1, 32) if i != 16]
        args = edit_t_mesh_segments(plane, lines)
        chart = form_chart(args)
        self.assertEqual((len(chart.native_rows), len(chart.native_rows[0])), (35, 35))
        self.assertEqual(len(chart.t_mesh.junctions), 30)
        self.assertEqual(chart.t_mesh.authored_count, 715)
        key = chart.t_mesh.junctions[-1]
        before = _large_cage.cache_info().hits
        moved = move_t_mesh_anchors(args, [key], (0., 0., .35))
        self.assertGreater(_large_cage.cache_info().hits, before)
        self.assertEqual(args[MESH]['offsets_xyz'], [])
        feature = Feature.create('Fine Form', FORM_PLANE_KIND, moved)
        graph = finish_t_mesh(FeatureGraph([feature]), feature.id)
        self.assertTrue(graph.results[graph.features[-1].id].face.is_valid)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'fine.fcad')
            save_snapshot(path, None, [], [], feature_graph=graph)
            _large_cage.cache_clear()
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
        with self.assertRaisesRegex(ValueError, '32 spans'):
            edit_t_mesh_segments(args, lines + [line('v', 1/64, 0., 1.)])

    def test_crossing_without_unity_and_invalid_input_cannot_be_saved(self):
        args = legacy.base()
        invalid = [line('u', .25, .5, 4/6), line('v', .75, 2/6, .5)]
        with self.assertRaisesRegex(ValueError, 'partition of unity'):
            edit_t_mesh_segments(args, invalid)
        first = legacy.SEGMENTS[0]
        for bad in (None, {}, [], [None], [first, first], [dict(first, at=True)], [dict(first, at=np.nan)],
                    [dict(first, at=10**400)], [dict(first, extra=0)], [line('v', .12, .23, .5)],
                    [line('u', .12, 0., 1.)], [first, line('u', .25, 2/6, .5)],
                    [line('u', .25, .75, 5/6), line('v', .75, 4/6, 5/6)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit_t_mesh_segments(args, bad)
        wrong = create_t_mesh(args, legacy.SEGMENTS)
        wrong[MESH]['segments'].reverse()
        with self.assertRaisesRegex(ValueError, 'canonical order'):
            edit_t_mesh_segments(wrong, legacy.SEGMENTS)
        with self.assertRaises(ValueError):
            edit_t_mesh_segments(dict(args, local_row={}), legacy.SEGMENTS)

    def test_partition_cannot_hide_dependent_or_nearly_dependent_controls(self):
        args = legacy.base()
        chart = form_chart(args)
        _, matrix, *_ = t_mesh_transform(legacy.SEGMENTS, chart.u_knots, chart.v_knots)
        # Give two anchors the same (or almost the same) column. This
        # preserves nonnegativity and all row sums, so only rank detects it.
        for difference in (0., 1.e-10):
            bad = matrix.copy()
            mean = .5 * (matrix[:, 0] + matrix[:, 1])
            bad[:, 0] = mean + difference * (matrix[:, 0] - mean)
            bad[:, 1] = mean + difference * (matrix[:, 1] - mean)
            np.testing.assert_allclose(bad.sum(axis=1), 1., atol=1.e-14, rtol=0.)
            with patch('UI.model.form_plane_t_mesh.extraction_matrix', return_value=bad):
                with self.assertRaisesRegex(ValueError, 'independent'):
                    edit_t_mesh_segments(args, legacy.SEGMENTS)

    def test_v909_roundtrip_after_transfer_and_linked_output_rebuild(self):
        args = source()
        lines = crossing(args)
        moved = move_t_mesh_anchors(edit_t_mesh_segments(args, lines[1:]), [(4, 5)], (.02, -.01, .38))
        params = edit_t_mesh_segments(moved, lines)
        feature = Feature.create('T', FORM_PLANE_KIND, params)
        output = Feature.create('Surface', FORM_PLANE_OUTPUT_KIND, {}, feature.id)
        graph = FeatureGraph([feature, output])
        with TemporaryDirectory() as work:
            path = Path(work, 'topology.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 909)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), graph.to_data())
        loaded = reopened.feature_step(feature.id).parameters
        self.assert_same_surface(moved, loaded)
        reopened.edit(feature.id, parameters=edit_t_mesh_segments(loaded, lines[1:]))
        self.assertTrue(inspect_form_body(reopened, output.id).passed)
        self.assertAlmostEqual(graph.results[output.id].face.area, reopened.results[output.id].face.area, places=7)
