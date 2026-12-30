"""Rebind a receiving sketch while retaining witnessed revolution sections."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION
from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS, pipe_input_edges
from UI.model.sketch_redefine_plane import (
    compatible_redefine_planes, compatible_redefine_surface_supports,
    redefine_sketch_plane, redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION, PHYSICAL_SEAM_JOINS
from test_exact_revolution_plane_section import expected_radius
from test_redefine_physical_open_sections import assert_local_pad_moves
from test_tracked_physical_seam_sections import setup_graph, select, revolved_body


def design(kind='arc'):
    graph, source, target, receiver = setup_graph()
    if kind == 'circle':
        full = cad.Solid.make_box(12., 12., .4, cad.Plane(origin=(-6., -6., 2.4)))
        graph.edit(target.id, parameters={'brep':encode_body(full)})
    move = Feature.create('Положение исходной плиты', 'move',
                          {'translation': [0., 0., .1], 'body_targets': [graph.body_names[target.id][0]]}, target.id)
    graph = graph.inserting(2, [move])
    level = Feature.create('Новая независимая плоскость', 'datum_plane',
                           {'origin': [14., -5., 10.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.]})
    outline = Feature.create('Контур для поверхности', 'planar_sketch',
                             {'points': {'a': [-4., -4.], 'b': [4., -4.], 'c': [4., 4.], 'd': [-4., 4.]},
                              'entities': [{'type': 'line', 'points': list('abcda')}]}, level.id)
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [level, outline])
    patch = Feature.create('Независимая плоская поверхность', 'patch_surface',
                           {'profile_key': graph.results[outline.id].profile_keys[0]}, outline.id)
    graph = graph.inserting(position + 2, [patch])
    link, geometry = make_face_pair_intersection(*select(graph, source, move, z=2.5), exact_revolution_plane=kind!='seam')
    graph.edit(receiver.id, parameters={'links': [link], 'points': {'p': [6., 4.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': .6}]})
    sketch = graph.results[receiver.id]
    pad = Feature.create('Местное выдавливание', 'extrude',
                         {'distance': 1.4, 'profile_index': 0, 'profile_count': 1,
                          'profile_key': sketch.profile_keys[0], 'profile_witness': sketch_profile_witness(sketch, 0)},
                         receiver.id)
    pipe = None
    if kind != 'seam':
        ref = (receiver.id, 'derived:' + geometry.edges[0][0])
        pipe = Feature.create('Труба по исходной окружности' if kind=='circle' else 'Труба по исходной дуге', 'pipe',
                              {'path': [list(ref)], 'size': .08}, receiver.id)
    graph = graph.inserting(len(graph.features), [pad] if pipe is None else [pad, pipe])
    return graph, source, target, move, receiver, level, patch, pad, pipe, link


def assert_stationary(test, before, after, receiver, pipe):
    test.assertFalse(lost_projections(after, receiver.id))
    test.assertEqual(after.feature_step(receiver.id).parameters['links'],
                     before.feature_step(receiver.id).parameters['links'])
    old, new = (item.results[receiver.id].linked_edges for item in (before, after))
    test.assertEqual(len(old),len(new))
    for (name, edge), (other, changed) in zip(old, new, strict=True):
        test.assertEqual(name, other)
        test.assertEqual(edge.geom_type, changed.geom_type)
        test.assertEqual(edge.is_closed, changed.is_closed)
        test.assertAlmostEqual(edge.length, changed.length, places=7)
        for t in (0., .17, .51, .84, 1.):
            test.assertLess((edge.position_at(t) - changed.position_at(t)).length, 2.e-7)
    if pipe is None:
        return
    original = before.feature_step(pipe.id)
    reviewed = after.feature_step(pipe.id)
    test.assertEqual(reviewed.parameters, {**original.parameters, FIXED_SECTION_PIPE_AXIS:[0.,0.,1.]})
    test.assertEqual(after.body_names[pipe.id], before.body_names[pipe.id])
    a, = pipe_input_edges(original.parameters, before.results, before.body_names)
    b, = pipe_input_edges(reviewed.parameters, after.results, after.body_names)
    for t in (0., .4, 1.):
        test.assertLess((a.position_at(t) - b.position_at(t)).length, 2.e-7)
    test.assertAlmostEqual(before.results[pipe.id].volume, after.results[pipe.id].volume, places=8)
    test.assertLess((before.results[pipe.id].center() - after.results[pipe.id].center()).length, 2.e-7)


class RedefineRevolutionSectionTest(TestCase):
    def test_exact_arc_closed_circle_and_periodic_chain_stay_world_fixed_on_two_supports(self):
        for kind in ('arc','circle','seam'):
            with self.subTest(kind=kind):
                graph, source, target, move, receiver, level, patch, pad, pipe, link = design(kind)
                self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION if kind=='seam' else EXACT_REVOLUTION_PLANE_SECTION)
                self.assertIn(level.id, [choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)])
                self.assertIn(patch.id, [choice.source_id for choice in compatible_redefine_surface_supports(
                    graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True)])
                before = graph.to_data()
                for feature, operation in ((level, redefine_sketch_plane), (patch, redefine_sketch_plane_from_surface)):
                    plan = operation(graph, receiver.id, feature.id, allow_reorient=True)
                    self.assertEqual(plan.fixed_pipes, () if pipe is None else (pipe.name,))
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in graph.results[receiver.id].linked_edges))
                    assert_stationary(self, graph, plan.graph, receiver, pipe)
                    assert_local_pad_moves(self, graph, plan.graph, receiver, pad)
                    for donor in (source, target, move):
                        self.assertEqual(plan.graph.feature_step(donor.id), graph.feature_step(donor.id))
                    with TemporaryDirectory() as work:
                        snapshot = Path(work) / 'new-support.fcad'
                        save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                        opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
                    assert_stationary(self, graph, opened, receiver, pipe)
                self.assertEqual(graph.to_data(), before)

    def test_prior_source_motion_and_loss_do_not_reuse_invalid_support_proof(self):
        for kind in ('arc','circle','seam'):
            with self.subTest(kind=kind):
                graph, source, target, move, receiver, level, patch, pad, pipe, link = design(kind)
                graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
                self.assertFalse(lost_projections(graph, receiver.id))
                edges = graph.results[receiver.id].linked_edges
                for _,edge in edges:
                    self.assertAlmostEqual(edge.center().Z, 2.8, places=7)
                    if kind!='seam':
                        self.assertAlmostEqual(edge.radius,expected_radius(2.8),places=7)
                plan = redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
                assert_stationary(self, graph, plan.graph, receiver, pipe)
                graph.edit(source.id, parameters={'brep':encode_body(revolved_body().moved(cad.Pos(.2,0.,0.)))})
                self.assertTrue(lost_projections(graph, receiver.id))
                if pipe is not None:
                    self.assertIn(pipe.id, graph.blocked)
                before = graph.to_data()
                with self.assertRaises(ValueError):
                    redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
                self.assertEqual(compatible_redefine_surface_supports(
                    graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True), ())
                self.assertEqual(graph.to_data(), before)
                graph.edit(source.id, parameters=deepcopy(source.parameters))
                self.assertFalse(lost_projections(graph, receiver.id))
                self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['direction_mode'], link['direction_mode'])
                if kind=='seam':
                    self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0][PHYSICAL_SEAM_JOINS],link[PHYSICAL_SEAM_JOINS])
                if pipe is not None:
                    self.assertNotIn(pipe.id, graph.blocked)
                assert_stationary(self, graph, redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True).graph, receiver, pipe)
