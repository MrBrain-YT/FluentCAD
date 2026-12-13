"""Checked transfer between work planes after Project or Break Link."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import detach_sketch_links
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def projected_model():
    origin = Feature.create('Origin', 'datum_plane', {})
    lifted = Feature.create('Parallel lift', 'datum_plane', {'origin': [0., 0., 6.]})
    tilted = Feature.create('Tilted support', 'datum_plane', {'origin': [1., -2., 4.], 'normal': [0., 1., 1.]})
    source = Feature.create('Exact ellipse and point source', 'planar_sketch', {
        'points': {'o': ['center_x', 2.]},
        'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 2., 'radius_y': 1.}],
    }, origin.id)
    target = Feature.create('Projection only', 'planar_sketch', {'entities': []}, origin.id)
    graph = FeatureGraph([origin, lifted, tilted, source, target], {'center_x': 3.})
    link, _ = make_sketch_link('project', 'sketch_curve', source.id, graph.results[source.id], 0,
                               None, cad.Plane.XY, link_id='outline')
    graph.edit(target.id, parameters={'entities': [], 'links': [link]})
    sketch = graph.results[target.id]
    output = Feature.create('Isolated extrusion', 'extrude', {
        'distance': 2., 'profile_key': sketch.profile_keys[0], 'profile_index': 0,
        'profile_count': 1, 'profile_witness': sketch_profile_witness(sketch, 0),
    }, target.id)
    graph = FeatureGraph([*graph.features, output], graph.parameters, previous=graph)
    return graph, lifted, tilted, source, target, output


class ProjectionPlaneEditTest(unittest.TestCase):
    def test_lossless_parallel_redefinition_keeps_live_projection_and_future_updates(self):
        graph, lifted, _, source, target, output = projected_model()
        before = graph.to_data()
        self.assertIn(lifted.id, [choice.identifier for choice in compatible_redefine_planes(graph, target.id)])
        change = redefine_sketch_plane(graph, target.id, lifted.id)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(change.extrusions, ('Isolated extrusion',))
        result = change.graph
        old = graph.results[target.id]
        new = result.results[target.id]
        self.assertEqual(new.plane.origin.Z, 6.)
        self.assertEqual(new.profile_keys, old.profile_keys)
        self.assertAlmostEqual(result.results[output.id].center().Z, graph.results[output.id].center().Z + 6.)
        selector = result.features[-2].parameters['links'][0]
        self.assertEqual((selector['id'], selector['source_id']), ('outline', source.id))
        self.assertFalse(result.link_issues)
        result.set_parameters({'center_x': 8.})
        self.assertAlmostEqual(result.results[output.id].center().X, 8.)
        self.assertAlmostEqual(result.results[output.id].volume, graph.results[output.id].volume)

    def test_nonisometric_projection_is_refused_then_detached_outline_reorients_exactly(self):
        graph, _, tilted, _, target, output = projected_model()
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'local projected geometry'):
            redefine_sketch_plane(graph, target.id, tilted.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        detached = detach_sketch_links(graph, target.id, ('outline',))
        self.assertFalse(detached.results[target.id].linked_edges)
        result = redefine_sketch_plane(detached, target.id, tilted.id, allow_reorient=True).graph
        moved = result.results[target.id]
        name, ellipse = moved.detached_edges[0]
        self.assertEqual(name, 'outline:link')
        self.assertEqual(ellipse.geom_type, cad.GeomType.ELLIPSE)
        original = graph.results[target.id]
        _, old_ellipse = original.linked_edges[0]
        for station in (0., .1, .47, .77, 1.):
            old_local = original.plane.to_local_coords(old_ellipse.position_at(station))
            new_local = moved.plane.to_local_coords(ellipse.position_at(station))
            self.assertLess((old_local - new_local).length, 1e-8)
        self.assertEqual(moved.profile_keys, original.profile_keys)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'tilted-detached.fcad'
            save_snapshot(filename, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        previous = reopened.results[output.id].center()
        reopened.set_parameters({'center_x': 13.})
        np.testing.assert_allclose(tuple(reopened.results[output.id].center()), tuple(previous))

    def test_missing_source_can_be_detached_but_not_silently_refrozen_at_a_different_height(self):
        graph, lifted, _, source, target, _ = projected_model()
        lost = graph.without_features([source])
        before = lost.to_data()
        self.assertIn('outline', lost.link_issues[target.id])
        with self.assertRaisesRegex(ValueError, 'Resolve the lost projections'):
            redefine_sketch_plane(lost, target.id, lifted.id)
        self.assertEqual(lost.to_data(), before)
        frozen = detach_sketch_links(lost, target.id, ('outline',))
        self.assertFalse(frozen.link_issues.get(target.id))
        moved = redefine_sketch_plane(frozen, target.id, lifted.id).graph
        self.assertAlmostEqual(moved.results[target.id].detached_edges[0][1].arc_center.Z, 6.)
