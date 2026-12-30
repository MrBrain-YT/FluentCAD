"""Rebind a receiving sketch without moving its live generated face section or native Pipe."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import NATIVE_C1_PIPE_PATH, native_spline_section_candidates, pipe_input_edges
from UI.model.sketch_redefine_plane import (
    compatible_redefine_planes, compatible_redefine_surface_supports,
    redefine_sketch_plane, redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION
from test_tracked_physical_open_sections import setup_graph, select, plate


def design():
    graph, source, target, receiver = setup_graph()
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
    link, geometry = make_face_pair_intersection(*select(graph, source, move, z=2.1))
    graph.edit(receiver.id, parameters={'links': [link], 'points': {'p': [6., 4.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': .6}]})
    sketch = graph.results[receiver.id]
    pad = Feature.create('Местное выдавливание', 'extrude',
                         {'distance': 1.4, 'profile_index': 0, 'profile_count': 1,
                          'profile_key': sketch.profile_keys[0], 'profile_witness': sketch_profile_witness(sketch, 0)},
                         receiver.id)
    ref = (receiver.id, 'derived:' + geometry.edges[1][0])
    if ref not in native_spline_section_candidates(receiver.id, sketch):
        raise ValueError('The fixture must expose its live native C1 branch.')
    pipe = Feature.create('Труба по исходной ветви', 'pipe',
                          {'path': [list(ref)], 'size': .08, NATIVE_C1_PIPE_PATH: True}, receiver.id)
    graph = graph.inserting(len(graph.features), [pad, pipe])
    return graph, source, target, move, receiver, level, patch, pad, pipe, link


def assert_stationary(test, before, after, receiver, pipe):
    test.assertFalse(lost_projections(after, receiver.id))
    test.assertEqual(after.feature_step(receiver.id).parameters['links'],
                     before.feature_step(receiver.id).parameters['links'])
    test.assertEqual(after.feature_step(pipe.id), before.feature_step(pipe.id))
    test.assertEqual(after.body_names[pipe.id], before.body_names[pipe.id])
    old, new = (item.results[receiver.id].linked_edges for item in (before, after))
    test.assertEqual(len(old), 2)
    for (name, edge), (other, changed) in zip(old, new, strict=True):
        test.assertEqual(name, other)
        test.assertEqual(edge.geom_type, cad.GeomType.BSPLINE)
        test.assertEqual(edge.geom_type, changed.geom_type)
        for t in (0., .17, .51, .84, 1.):
            test.assertLess((edge.position_at(t) - changed.position_at(t)).length, 2.e-7)
    a, = pipe_input_edges(pipe.parameters, before.results, before.body_names)
    b, = pipe_input_edges(pipe.parameters, after.results, after.body_names)
    for t in (0., .4, 1.):
        test.assertLess((a.position_at(t) - b.position_at(t)).length, 2.e-7)
    test.assertAlmostEqual(before.results[pipe.id].volume, after.results[pipe.id].volume, places=8)
    test.assertLess((before.results[pipe.id].center() - after.results[pipe.id].center()).length, 2.e-7)


def assert_local_pad_moves(test, before, after, receiver, pad):
    """Compare only the named new body, not the centroid of unrelated stock."""
    name = f'body:{pad.id}'
    old_index = before.body_names[pad.id].index(name)
    new_index = after.body_names[pad.id].index(name)
    old = before.results[pad.id].solids()[old_index]
    new = after.results[pad.id].solids()[new_index]
    old_frame = before.results[receiver.id].plane
    new_frame = after.results[receiver.id].plane
    local = old_frame.to_local_coords(old.center())
    expected = new_frame.from_local_coords(local)
    test.assertGreater((new.center() - old.center()).length, 2.)
    test.assertLess((new.center() - expected).length, 2.e-6)
    test.assertAlmostEqual(new.volume, old.volume, places=7)
    test.assertTrue(new.is_valid)


class RedefinePhysicalOpenSectionTest(TestCase):
    def test_earlier_datum_and_patch_keep_actual_live_sections_and_pipe_while_local_pad_moves(self):
        graph, source, target, move, receiver, level, patch, pad, pipe, link = design()
        self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
        before = graph.to_data()
        self.assertIn(level.id, [choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)])
        self.assertIn(patch.id, [choice.source_id for choice in compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True)])
        for feature, operation in ((level, redefine_sketch_plane), (patch, redefine_sketch_plane_from_surface)):
            with self.subTest(support=feature.name):
                plan = operation(graph, receiver.id, feature.id, allow_reorient=True)
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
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

    def test_real_source_move_is_replayed_and_missing_donor_cannot_be_authorized_by_cache(self):
        graph, source, target, move, receiver, level, patch, pad, pipe, _ = design()
        graph.edit(move.id, parameters={**move.parameters, 'translation': [0., 0., .4]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertAlmostEqual(pipe_input_edges(pipe.parameters, graph.results, graph.body_names)[0].center().Z, 2.4, places=7)
        plan = redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
        assert_stationary(self, graph, plan.graph, receiver, pipe)
        graph.edit(target.id, parameters={'brep': encode_body(plate(2.2, 3.2))})
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertIn(pipe.id, graph.blocked)
        before = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
        self.assertEqual(compatible_redefine_surface_supports(graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True), ())
        self.assertEqual(graph.to_data(), before)
        graph.edit(target.id, parameters=deepcopy(target.parameters))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertNotIn(pipe.id, graph.blocked)
        assert_stationary(self, graph, redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True).graph, receiver, pipe)
