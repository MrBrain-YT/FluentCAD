"""Editable T-spline rejection, recovery, linked output and history replay."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane import FORM_PLANE_KIND, form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH as MESH, create_t_mesh, move_t_mesh_anchors
from UI.model.form_t_repair import diagnose_t_mesh, line_draft, move_draft, repair_t_mesh
from UI.model.form_t_repair_output import checked_t_mesh, finish_t_mesh
from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_t_mesh import SEGMENTS, base
from test_form_t_topology import crossing, scipy_lift, source


def small_mesh(axis='u'):
    args = {'origin': [0., 0., 0.], 'span': [12., 14.], 'spans': [2, 2], 'heights': [0.] * 25}
    return create_t_mesh(args, [{'axis': axis, 'at': .25, 'from': 0., 'to': .5}])


def graph_for(args, *, stock=False):
    support = Feature.create('Support', 'datum_plane', {'origin': [1., 2., 4.], 'normal': [0., .6, .8]})
    step = Feature.create('Mesh', FORM_PLANE_KIND, args, support.id)
    steps = [support, step]
    if stock:
        body = cad.Box(1., 2., 3.).translate((100., 0., 0.))
        steps.insert(0, Feature.create('Stock', 'frozen_body', {'brep': encode_body(body)}))
    return FeatureGraph(steps), step


class TMeshRepairTest(TestCase):
    def test_crossed_extensions_and_displaced_anchors_survive_line_repair(self):
        regular = source()
        lines = crossing(regular)
        mesh = create_t_mesh(regular, lines[1:], certified=True)
        args = move_t_mesh_anchors(mesh, [(4, 5)], (.01, -.02, .37))
        graph, step = graph_for(args)
        draft = line_draft(args, 'u', .81, .02, .22)
        fixed = repair_t_mesh(graph, step.id, draft)
        self.assertEqual(fixed.proposal[MESH]['segments'], lines)
        self.assertEqual(len(fixed.proposal[MESH]['offsets_xyz']), 2)
        old, new = form_chart(args), form_chart(fixed.proposal)
        np.testing.assert_allclose(scipy_lift(old, new), scipy_lift(new, old), rtol=0., atol=2.e-9)
        key = (5, 6)
        failed = move_draft(fixed.proposal, [key], (30., 4., .2))
        self.assertIn(key, diagnose_t_mesh(fixed.graph, step.id, failed).anchors)
        corrected = repair_t_mesh(fixed.graph, step.id, failed)
        self.assertGreater(corrected.fraction, 0.)
        self.assertTrue(diagnose_t_mesh(corrected.graph, step.id).passed)

    def test_fold_witness_reduced_group_move_keeps_all_unselected_edits(self):
        args = create_t_mesh(base(edited=True), SEGMENTS)
        a, b, _, c = form_chart(args).t_mesh.junctions
        args = move_t_mesh_anchors(args, [a, c], (.01, .02, .15))
        graph, step = graph_for(args)
        graph = finish_t_mesh(graph, step.id)
        before = graph.to_data()
        draft = move_draft(args, [a, b], (12., -8., .5))
        report = diagnose_t_mesh(graph, step.id, draft)
        self.assertEqual(report.code, 'fold')
        self.assertTrue(report.witnesses)
        self.assertTrue({a, b}.intersection(report.anchors))
        self.assertGreater(report.bound, .85)
        fixed = repair_t_mesh(graph, step.id, draft)
        self.assertTrue(0. < fixed.fraction < 1.)
        self.assertEqual(set(fixed.anchors), {a, b})
        expected = move_t_mesh_anchors(args, [a, b], [x * fixed.fraction for x in (12., -8., .5)])
        self.assertEqual(fixed.proposal, expected)
        self.assertLess(form_chart(fixed.proposal).projection_bound, .85)
        self.assertEqual(graph.to_data(), before)
        surface = graph.features[-1]
        self.assertTrue(inspect_form_body(fixed.graph, surface.id).passed)
        self.assertFalse(fixed.graph.results[surface.id].face.is_same(graph.results[surface.id].face))

    def test_nonuniform_knots_and_out_of_range_height(self):
        args = small_mesh('v')
        args['global_knots'] = {'u': [.68], 'v': [.5]}
        key, = form_chart(args).t_mesh.junctions
        graph, step = graph_for(args)
        draft = move_draft(args, [key], (0., 0., 500.))
        self.assertEqual(diagnose_t_mesh(graph, step.id, draft).code, 'offset')
        result = repair_t_mesh(graph, step.id, draft)
        self.assertGreater(result.fraction, .2)
        self.assertLess(result.fraction, .24)
        self.assertEqual(result.proposal['global_knots'], args['global_knots'])
        self.assertTrue(diagnose_t_mesh(result.graph, step.id).passed)

    def test_touching_lines_and_unterminated_segments_are_repaired_in_both_axes(self):
        for axis in 'uv':
            with self.subTest(axis=axis):
                args = create_t_mesh(base(), [{'axis': axis, 'at': .22, 'from': 0., 'to': 1/6}])
                graph, step = graph_for(args)
                draft = line_draft(args, axis, .22, 1/6, 2/6)
                self.assertEqual(diagnose_t_mesh(graph, step.id, draft).code, 'topology')
                fixed = repair_t_mesh(graph, step.id, draft)
                self.assertEqual(fixed.proposal[MESH]['segments'],
                                 [{'axis': axis, 'at': .22, 'from': 0., 'to': 2/6}])
                dangling = line_draft(args, axis, .44, .21, .48)
                fixed = repair_t_mesh(graph, step.id, dangling)
                self.assertEqual(fixed.proposal[MESH]['segments'][-1],
                                 {'axis': axis, 'at': .44, 'from': 1/6, 'to': .5})
                self.assertEqual(graph.feature_step(step.id).parameters, args)
                with self.assertRaises(ValueError):
                    repair_t_mesh(graph, step.id, line_draft(args, axis, .22, 0., 1/6))

    def test_healthy_noop_unknown_identity_and_changed_base_are_refused(self):
        args = small_mesh()
        graph, step = graph_for(args)
        before = graph.to_data()
        for item in (args, {**args, 'origin': [1., 0., 1.]},
                     {**args, MESH: {**args[MESH], 'offsets_xyz': [{'anchor': [0, 0], 'delta': [2., 0., 1.]}]}}):
            with self.assertRaises(ValueError):
                repair_t_mesh(graph, step.id, item)
        self.assertEqual(graph.to_data(), before)

    def test_repair_existing_mesh_for_thickness_preserves_nonzero_shape(self):
        args = small_mesh('v')
        key, = form_chart(args).t_mesh.junctions
        args = move_t_mesh_anchors(args, [key], (0., 0., 22.))
        graph, step = graph_for(args)
        review = diagnose_t_mesh(graph, step.id, thickness=.4)
        self.assertEqual(review.code, 'thickness')
        self.assertLess(review.tube_distance, .4)
        with self.assertRaises(ValueError):
            finish_t_mesh(graph, step.id, thickness=.4)
        fixed = repair_t_mesh(graph, step.id, thickness=.4)
        self.assertTrue(0. < fixed.fraction < 1.)
        self.assertEqual(fixed.proposal, move_t_mesh_anchors(small_mesh('v'), [key], (0., 0., 22. * fixed.fraction)))
        self.assertTrue(diagnose_t_mesh(fixed.graph, step.id, thickness=.4).passed)
        body = finish_t_mesh(fixed.graph, step.id, thickness=.4)
        self.assertTrue(body.latest_solid.is_valid)
        self.assertGreater(body.latest_solid.volume, 0.)
        self.assertIsNone(graph.latest_solid)

    def test_repaired_move_also_rebuilds_an_existing_dependent_wall(self):
        args = small_mesh()
        key, = form_chart(args).t_mesh.junctions
        graph, step = graph_for(args)
        graph = finish_t_mesh(graph, step.id, thickness=.5)
        target = move_draft(args, [key], (0., 0., 30.))
        self.assertEqual(diagnose_t_mesh(graph, step.id, target).code, 'rebuild')
        fixed = repair_t_mesh(graph, step.id, target)
        self.assertTrue(0. < fixed.fraction < 1.)
        self.assertEqual(fixed.graph.features[-2:], graph.features[-2:])
        self.assertEqual(fixed.graph.body_names, graph.body_names)
        self.assertTrue(fixed.graph.latest_solid.is_valid)
        self.assertNotAlmostEqual(graph.latest_solid.volume, fixed.graph.latest_solid.volume)


class TMeshOutputTest(TestCase):
    def test_exact_surface_reuse_old_stock_and_signed_wall_round_trip(self):
        graph, step = graph_for(small_mesh(), stock=True)
        before = graph.to_data()
        published = finish_t_mesh(graph, step.id)
        surface = published.features[-1]
        self.assertEqual((surface.kind, surface.input_id), (FORM_PLANE_OUTPUT_KIND, step.id))
        self.assertTrue(inspect_form_body(published, surface.id).passed)
        self.assertFalse(published.results[surface.id].face.is_same(graph.results[step.id].face))
        built = finish_t_mesh(published, step.id, thickness=-.25)
        wall = built.features[-1]
        self.assertEqual(wall.kind, FREEFORM_THICKEN_KIND)
        self.assertEqual(wall.parameters, {'base_id': graph.latest_solid_id, 'thickness': -.25, 'symmetric': False})
        self.assertEqual(feature_dependencies(wall), {surface.id, graph.latest_solid_id})
        self.assertEqual(len(built.steps_of_kind(FORM_PLANE_OUTPUT_KIND)), 1)
        stock, solid = built.latest_solid.solids()
        self.assertTrue(stock.is_same(graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(solid.volume, 12. * 14. * .25)
        face = built.results[surface.id].face
        classifier = BRepClass3d_SolidClassifier(solid.wrapped)
        for d, state in ((-.3, TopAbs_OUT), (-.125, TopAbs_IN), (.125, TopAbs_OUT)):
            point = face.position_at(.5, .5) + face.normal_at(.5, .5) * d
            classifier.Perform(gp_Pnt(*point), 1.e-6)
            self.assertEqual(classifier.State(), state)
        self.assertEqual(graph.to_data(), before)
        with TemporaryDirectory() as work:
            path = Path(work) / 'wall.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [before], 'redo': []})
            saved, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
        self.assertEqual(history['undo'], [before])
        self.assertEqual(saved.to_data(), built.to_data())
        self.assertEqual(saved.body_names, built.body_names)
        key, = form_chart(step.parameters).t_mesh.junctions
        changed = move_t_mesh_anchors(step.parameters, [key], (0., 0., .4))
        edited = saved.replacing(replace(step, parameters=changed))
        self.assertTrue(inspect_form_body(edited, surface.id).passed)
        self.assertNotAlmostEqual(edited.latest_solid.volume, saved.latest_solid.volume)
        self.assertEqual(edited.latest_solid_id, wall.id)

    def test_rejects_suppressed_or_damaged_output_and_invalid_wall_settings(self):
        graph, step = graph_for(small_mesh())
        before = deepcopy(graph.to_data())
        for value, symmetric in ((0., False), (-1., True), (True, False), (float('nan'), False), (1., 1)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                finish_t_mesh(graph, step.id, thickness=value, symmetric=symmetric)
        published = finish_t_mesh(graph, step.id)
        output = published.features[-1]
        with self.assertRaises(ValueError):
            finish_t_mesh(published.with_suppression([output.id], True), step.id, thickness=.1)
        published.results[output.id] = published.results[step.id]
        self.assertEqual(diagnose_t_mesh(published, step.id).code, 'rebuild')
        with self.assertRaises(ValueError):
            checked_t_mesh(published, step.id)
        with self.assertRaises(ValueError):
            finish_t_mesh(published, step.id, thickness=.1)
        self.assertEqual(graph.to_data(), before)
