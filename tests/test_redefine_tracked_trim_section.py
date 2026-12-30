"""A tracked intersection stays in the world when only the receiving plane changes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, compatible_redefine_planes, compatible_redefine_surface_supports,
    redefine_sketch_plane, redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.tracked_generic_trim_sections import TRACKED_GENERIC_TRIM
from test_tracked_generic_trim_review import inputs
from test_tracked_generic_trim_sections import frozen, solids


def design():
    cylinder, plate = (frozen(name, body) for name, body in zip(('Цилиндр', 'Пластина'), solids(), strict=True))
    original = Feature.create('Начальная опора', 'datum_plane', {'origin': [0., 0., -5.]})
    later_frame = Feature.create('Ранняя наклонная опора', 'datum_plane', {
        'origin': [3., 2., 15.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    boundary = Feature.create('Прямоугольник для Patch', 'planar_sketch', {
        'points': {'a': [-3., -3.], 'b': [3., -3.], 'c': [3., 3.], 'd': [-3., 3.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, later_frame.id)
    partial = FeatureGraph([cylinder, plate, original, later_frame, boundary])
    patch = Feature.create('Независимая плоская поверхность', PATCH_KIND, {
        'profile_key': partial.results[boundary.id].profile_keys[0],
    }, boundary.id)
    receiving = Feature.create('Эскиз с пересечением', 'planar_sketch', {'entities': []}, original.id)
    graph = partial.inserting(len(partial.features), [patch, receiving])
    link, geometry = make_face_pair_intersection(*inputs(graph, cylinder, plate))
    graph.edit(receiving.id, parameters={'links': [link], 'points': {'p': [6., 4.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': .6}]})
    sketch = graph.results[receiving.id]
    pad = Feature.create('Выдавливание местного круга', 'extrude', {
        'distance': 2., 'profile_index': 0, 'profile_count': 1, 'profile_key': sketch.profile_keys[0],
        'profile_witness': sketch_profile_witness(sketch, 0),
    }, receiving.id)
    guide_name, _ = next((name, edge) for name, edge in geometry.edges if abs(edge.length - 3.) < 1.e-6)
    pipe = Feature.create('Труба по неподвижной ветви', 'pipe', {'path': [[receiving.id, 'derived:' + guide_name]],
                                                              'size': .2}, receiving.id)
    return graph.inserting(len(graph.features), [pad, pipe]), receiving, later_frame, patch, plate, pad, pipe, link


class RedefineTrackedTrimSectionTest(TestCase):
    def assert_world_paths(self, graph, changed, receiver, plate, pipe):
        self.assertEqual(changed.feature_step(plate.id), graph.feature_step(plate.id))
        self.assertEqual(changed.feature_step(pipe.id), graph.feature_step(pipe.id))
        self.assertEqual(changed.body_names[pipe.id], graph.body_names[pipe.id])
        first, second = (item.results[receiver.id] for item in (graph, changed))
        for (key, original), (other, moved) in zip(first.linked_edges, second.linked_edges, strict=True):
            self.assertEqual(key, other)
            self.assertEqual(moved.geom_type, cad.GeomType.LINE)
            for station in (0., .37, 1.):
                self.assertLess((original.position_at(station) - moved.position_at(station)).length, 2.e-7)
        edge, = pipe_input_edges(pipe.parameters, changed.results, changed.body_names)
        self.assertLess((edge.position_at(.5) - cad.Vector(2., 0., 1.5)).length, 2.e-6)
        self.assertFalse(lost_projections(changed, receiver.id))

    def test_earlier_datum_and_root_patch_move_local_profile_not_world_intersection_or_pipe(self):
        graph, receiver, level, patch, plate, pad, pipe, link = design()
        self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
        before = graph.to_data()
        self.assertIn(level.id, [choice.identifier for choice in compatible_redefine_planes(
            graph, receiver.id, allow_reorient=True)])
        surfaces = compatible_redefine_surface_supports(graph, receiver.id, visible_ids=(patch.id,),
                                                         allow_reorient=True)
        self.assertEqual([choice.source_id for choice in surfaces], [patch.id])
        self.assertEqual(compatible_redefine_face_supports(graph, receiver.id, allow_reorient=True), ())
        for support, operation in ((level, redefine_sketch_plane), (patch, redefine_sketch_plane_from_surface)):
            with self.subTest(support=support.name):
                plan = operation(graph, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                self.assert_world_paths(graph, plan.graph, receiver, plate, pipe)
                old_center = graph.results[pad.id].center()
                new_center = plan.graph.results[pad.id].center()
                self.assertGreater((new_center - old_center).length, 10.)
                self.assertAlmostEqual(plan.graph.results[pad.id].volume, graph.results[pad.id].volume, places=7)
                with TemporaryDirectory() as work:
                    path = Path(work) / 'Новая плоскость.fcad'
                    save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    opened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assert_world_paths(graph, opened, receiver, plate, pipe)
        self.assertEqual(graph.to_data(), before)

    def test_lost_donor_is_not_accepted_as_stationary_cached_geometry(self):
        graph, receiver, level, _, plate, _, pipe, _ = design()
        _, mirrored = solids(opposite=True)
        graph.edit(plate.id, parameters={'brep': encode_body(mirrored)})
        before = graph.to_data()
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertNotIn(pipe.id, graph.results)
        with self.assertRaisesRegex(ValueError, 'Restore'):
            redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
