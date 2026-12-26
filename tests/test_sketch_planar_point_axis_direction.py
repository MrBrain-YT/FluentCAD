"""Planar point projection driven by an earlier real construction direction."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from test_sketch_planar_datum_projection import datum_design
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_point_projection import (
    PLANAR_POINT_AXIS_VECTOR, PLANAR_POINT_AXIS_VECTOR_ARCHIVE, PlanarPointConstructionDirection,
)
from UI.model.sketch_projection_direction import make_projection_direction, make_projection_line_direction
from UI.model.snapshot import load_snapshot, save_snapshot


def axis_definition(x, y, z):
    return {'method': 'two_points', 'references': [{'kind': 'coordinates', 'point': [0., 0., 0.]},
                                                   {'kind': 'coordinates', 'point': [x, y, z]}]}


def design():
    graph, surface, sketch, receiver, datum, _, _ = datum_design()
    axis = Feature.create('Live axis', 'datum_axis', axis_definition(-1., 0., -2.))
    plane = Feature.create('Live plane', 'datum_plane', {'origin': [2., 4., 7.]})
    later = Feature.create('Later direction', 'datum_axis', axis_definition(-1., 0., -2.))
    receiver_index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(receiver_index, [axis, plane])
    graph = graph.inserting(len(graph.features), [later])
    return graph, surface, sketch, receiver, datum, axis, plane, later


def project(graph, source, target, reference):
    support = target.id, graph.results[target.id], 0, graph.body_names.get(target.id)
    vector = PlanarPointConstructionDirection(reference, graph.results)
    if source.kind == 'datum_point':
        return make_planar_datum_projection(source.id, graph.results[source.id], *support, vector=vector)
    return make_planar_point_projection(source.id, graph.results[source.id], 'alternate', *support, vector=vector)


class PlanarPointAxisDirectionTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual-cad.Vector(expect)).length, 2.e-8)

    def test_native_axis_updates_ray_and_retains_last_valid_direction_and_point_on_a_miss(self):
        graph, surface, _, receiver, datum, axis, _, _ = design()
        ref = make_projection_direction(axis.id, 'axis')
        link, geometry = project(graph, datum, surface, ref)
        self.assertEqual(link['direction_mode'], PLANAR_POINT_AXIS_VECTOR)
        self.assertEqual(link['direction_reference'], ref)
        self.assertFalse(geometry.edges)
        self.assert_point(geometry.points[0], (2.4, 5., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({axis.id, datum.id, surface.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        saved = graph.feature_step(receiver.id).parameters['links'][0]['vector']
        graph.edit(axis.id, parameters=axis_definition(1., 0., -2.))
        row, = lost_projections(graph, receiver.id)
        self.assertIn('misses the material', row.issue)
        self.assertTrue(row.can_break)
        self.assertFalse(row.can_relink)
        self.assertIsNone(row.missing_direction)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['vector'], saved)
        self.assert_point(graph.results[receiver.id].linked_points[0], (2.4, 5., 0.))
        detached = detach_sketch_links(graph, receiver.id, (link['id'],))
        self.assert_point(detached.results[receiver.id].detached_points[0], (2.4, 5., 0.))
        graph.edit(axis.id, parameters=axis_definition(3., 0., -2.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (10., 5., 0.))
        healed = graph.feature_step(receiver.id).parameters['links'][0]
        self.assertNotEqual(healed['vector'], saved)
        self.assertEqual(healed['direction_reference'], ref)

    def test_oriented_native_plane_axis_and_wrong_later_or_named_curve_witness_fail_closed(self):
        graph, surface, sketch, receiver, datum, axis, plane, later = design()
        ref = make_projection_direction(plane.id, 'z', reverse=True)
        link, geometry = project(graph, sketch, surface, ref)
        self.assertEqual(link['direction_reference']['sense'], -1)
        self.assert_point(geometry.points[0], (10., 3., 0.))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'forward projection ray'):
            project(graph, sketch, surface, make_projection_direction(plane.id, 'z'))
        with self.assertRaisesRegex(ValueError, 'construction axis'):
            project(graph, sketch, surface, make_projection_line_direction(sketch.id, 'curve'))
        with self.assertRaisesRegex(ValueError, 'later feature'):
            future, _ = project(graph, datum, surface, make_projection_direction(later.id, 'axis'))
            graph.edit(receiver.id, parameters={'entities': [], 'links': [future]})
        with self.assertRaises(ValueError):
            validate_sketch_links([{**link, 'direction_reference': make_projection_direction(surface.id, 'axis')}])
        with self.assertRaises(ValueError):
            validate_sketch_links([{k: v for k, v in link.items() if k != 'direction_reference'}])
        with self.assertRaises(ValueError):
            validate_sketch_links([{**link, 'direction_mode': 'vector_planar_typed_point'}])

    def test_missing_axis_archive_keeps_last_point_and_does_not_infer_a_replacement(self):
        graph, surface, _, receiver, datum, axis, _, _ = design()
        link, _ = project(graph, datum, surface, make_projection_direction(axis.id, 'axis'))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        serialized = graph.to_data()
        serialized['features'] = [step for step in serialized['features'] if step['id'] != axis.id]
        absent = FeatureGraph.from_data(serialized)
        issue, = lost_projections(absent, receiver.id)
        self.assertIn('construction feature', issue.issue)
        self.assert_point(absent.results[receiver.id].linked_points[0], (2.4, 5., 0.))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work, name) for name in ('Construction direction.fcad', 'old.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=absent)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), absent.to_data())
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_POINT_AXIS_VECTOR_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
