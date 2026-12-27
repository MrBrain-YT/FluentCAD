"""Keep validated weighted B-spline feet fixed when the receiving plane moves."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rational_bspline_point_links import design, project
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def receiving_planes(graph, receiver):
    alternatives = (
        Feature.create('Параллельная плоскость', 'datum_plane', {'origin': [2., -1., 9.]}),
        Feature.create('Наклонная плоскость', 'datum_plane', {
            'origin': [-2., 2., 3.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
        }),
    )
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    return graph.inserting(index, alternatives), alternatives


class RedefineRationalBSplinePointTest(TestCase):
    def assert_world(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 2.e-8)

    def test_two_knot_cells_stay_in_world_and_only_the_local_pad_follows_new_plane(self):
        graph, surface, _, _, datum, spare, receiver, full, *_ = design()
        graph, planes = receiving_planes(graph, receiver)
        links = [project(graph, source, full)[0] for source in (datum, spare)]
        graph.edit(receiver.id, parameters={
            'points': {'center': [2., 2.]}, 'entities': [{'type': 'circle', 'center': 'center', 'radius': .6}],
            'links': links,
        })
        key = graph.results[receiver.id].profile_keys[0]
        pad = Feature.create('Локальное выдавливание', 'extrude', {
            'profile_key': key, 'profile_index': 0, 'distance': 2., 'operation': 'new_body',
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [pad])
        original = graph.to_data()
        link_ids = tuple(link['id'] for link in links)
        available = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        for plane in planes:
            with self.subTest(plane=plane.name):
                report = redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True)
                self.assertIn(plane.id, available)
                self.assertEqual(report.fixed_live_points, link_ids)
                self.assertEqual(report.fixed_bspline_projection_points, link_ids)
                self.assertFalse(report.fixed_bezier_projection_points)
                self.assertFalse(report.reprojected_links)
                self.assertEqual(report.extrusions, (pad.name,))
                self.assertFalse(lost_projections(report.graph, receiver.id))
                self.assertEqual(report.graph.feature_step(receiver.id).parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                p, q = report.graph.results[receiver.id].linked_points
                self.assert_world(p, surface.Value(2.7, -.3).Coord())
                self.assert_world(q, surface.Value(4.4, 1.4).Coord())
                plane_frame = report.graph.results[plane.id]
                part = report.graph.results[pad.id]
                self.assert_world(part.center(), plane_frame.from_local_coords((2., 2.))+plane_frame.z_dir)
                self.assertAlmostEqual(part.volume, 2.*math.pi*.6**2, places=8)
        self.assertEqual(graph.to_data(), original)
        with TemporaryDirectory() as folder:
            path = Path(folder)/'Точки B-сплайна на наклонном эскизе.fcad'
            save_snapshot(path, report.graph.latest_solid, [], [], feature_graph=report.graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), report.graph.to_data())
            self.assertFalse(lost_projections(restored, receiver.id))

    def test_lost_equal_distance_branches_block_redefine_instead_of_using_old_foot(self):
        graph, _, folded_chart, _, datum, _, receiver, _, _, _, folded, _ = design()
        graph, (plane, _) = receiving_planes(graph, receiver)
        y = folded_chart.Value(2.65, .5).Y()
        graph.edit(datum.id, parameters=point_params(.35, y, 4.))
        original, _ = project(graph, datum, folded)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(datum.id, parameters=point_params(0., y, 4.))
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live B-spline-face point projection'):
            redefine_sketch_plane(graph, receiver.id, plane.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_source_after_plane_change_can_cross_a_native_knot_without_breaking_link(self):
        graph, surface, _, _, datum, _, receiver, full, *_ = design()
        graph, (_, tilted) = receiving_planes(graph, receiver)
        link, _ = project(graph, datum, full)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        report = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        moved = report.graph
        expected, query = normal_query(surface, (4.4, 1.4), .42)
        moved.edit(datum.id, parameters=point_params(*query))
        self.assertFalse(lost_projections(moved, receiver.id))
        self.assert_world(moved.results[receiver.id].linked_points[0], expected)
        saved, = moved.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'], link['id'])
        self.assertEqual(saved['target_face'], link['target_face'])
