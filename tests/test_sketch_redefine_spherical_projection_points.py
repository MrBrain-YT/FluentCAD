"""Stationary spherical links on redefined sketch planes, with original link order."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_conical_point_projection_links import project as conical
from test_cylindrical_point_projection_links import face_index, project as cylindrical
from test_sketch_planar_datum_projection import point_params
from test_spherical_point_projection_links import design, project


def mixed_links():
    graph, sphere, band, _, cone, cylinder, sketch, datum, _, receiver = design()
    raised = Feature.create('Raised receiver', 'datum_plane', {'origin': [7., 1., 9.]})
    tilted = Feature.create('Tilted receiver', 'datum_plane', {
        'origin': [2., -2., 4.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    graph = graph.inserting(len(graph.features) - 1, [raised, tilted])
    typed = project(graph, datum, band)
    conic = conical(graph, sketch, cone, face_index(graph, cone, cad.GeomType.CONE), point_name='alternate')
    named = project(graph, sketch, sphere, point_name='mark')
    cyl = cylindrical(graph, sketch, cylinder, face_index(graph, cylinder, cad.GeomType.CYLINDER), point_name='mark')
    links, previews = zip(typed, conic, named, cyl, strict=True)
    graph.edit(receiver.id, parameters={
        'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .55}],
        'links': list(links),
    })
    return graph, datum, receiver, raised, tilted, tuple(item['id'] for item in links), tuple(
        geometry.points[0] for geometry in previews)


class RedefineSphericalPointsTest(TestCase):
    def assert_points(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, witness in zip(actual, expected, strict=True):
            self.assertLess((point - witness).length, 2.e-8)

    def test_move_or_tilt_receiver_preserves_order_and_world_points_across_three_surfaces(self):
        graph, _, receiver, raised, tilted, ids, points = mixed_links()
        baseline = graph.to_data()
        choices = {option.identifier for option in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({raised.id, tilted.id} <= choices)
        for support in (raised, tilted):
            with self.subTest(support=support.name):
                plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
                self.assertEqual(plan.fixed_live_points, ids)
                self.assertEqual(plan.fixed_spherical_projection_points, (ids[0], ids[2]))
                self.assertEqual(plan.fixed_conical_projection_points, (ids[1],))
                self.assertEqual(plan.fixed_cylindrical_projection_points, (ids[3],))
                self.assertFalse(plan.reprojected_links)
                result = plan.graph.results[receiver.id]
                self.assert_points(result.linked_points, points)
                self.assertAlmostEqual(result.profiles[0].area, math.pi*.55**2, places=8)
                old_center = graph.results[receiver.id].profiles[0].center()
                self.assertGreater((result.profiles[0].center()-old_center).length, 1.)
                self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Fixed spherical feet.fcad'
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_points(reopened.results[receiver.id].linked_points, points)

    def test_axis_tie_blocks_redefine_without_overwriting_last_approved_projection(self):
        graph, datum, receiver, _, tilted, ids, points = mixed_links()
        graph.edit(datum.id, parameters=point_params(0., 0., 13.))
        self.assertEqual(tuple(graph.link_issues[receiver.id]), (ids[0],))
        self.assert_points(graph.results[receiver.id].linked_points, points)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spherical-face point projection'):
            redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        graph.edit(datum.id, parameters=datum.parameters)
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_live_points, ids)
        self.assert_points(plan.graph.results[receiver.id].linked_points, points)
