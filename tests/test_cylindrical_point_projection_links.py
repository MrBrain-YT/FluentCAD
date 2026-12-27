"""Finite cylindrical point recipes retain one live spatial point on replay."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_cylindrical_point_projection, make_planar_point_projection,
    rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_cylindrical_point_projection import (
    CYLINDRICAL_DATUM_POINT_CLOSEST, CYLINDRICAL_NAMED_POINT_CLOSEST, CYLINDRICAL_POINT_ARCHIVE,
)
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen


def design():
    stock = frozen('Quarter cylinder', cad.Solid.make_cylinder(5., 5., angle=90.))
    source_plane = Feature.create('Raised source', 'datum_plane', {'origin': [0., 0., 7.]})
    sketch = Feature.create('Standalone points', 'planar_sketch', {
        'points': {'mark': [7., 'offset'], 'alternate': [4., 7.], 'line_start': [2., 2.], 'line_end': [3., 2.]},
        'entities': [{'type': 'line', 'points': ['line_start', 'line_end']}],
    }, source_plane.id)
    datum = Feature.create('Below start rim', 'datum_point', point_params(8., -3., -2.))
    receiver_plane = Feature.create('Receiving workplane', 'datum_plane', {'origin': [1., 2., 4.]})
    receiver = Feature.create('Projected point history', 'planar_sketch', {'entities': []}, receiver_plane.id)
    graph = FeatureGraph([stock, source_plane, sketch, datum, receiver_plane, receiver], {'offset': 4.})
    index = face_index(graph, stock, cad.GeomType.CYLINDER)
    return graph, stock, sketch, datum, receiver, index


def face_index(graph, stock, kind):
    return next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == kind)


def project(graph, source, stock, index, **options):
    return make_cylindrical_point_projection(source.id, graph.results[source.id], stock.id,
                                             graph.results[stock.id], index, graph.body_names[stock.id],
                                             **options)


class CylindricalPointLinkTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - cad.Vector(expected)).length, 2.e-7)

    def test_distinct_named_and_typed_datum_keep_body_frame_and_live_positions(self):
        graph, stock, sketch, datum, receiver, index = design()
        named, named_geometry = project(graph, sketch, stock, index, point_name='mark')
        typed, typed_geometry = project(graph, datum, stock, index)
        for link, mode, kind, geometry in (
                (named, CYLINDRICAL_NAMED_POINT_CLOSEST, 'sketch_point', named_geometry),
                (typed, CYLINDRICAL_DATUM_POINT_CLOSEST, 'datum_point', typed_geometry)):
            self.assertEqual((link['direction_mode'], link['kind']), (mode, kind))
            self.assertTrue(geometry.spatial)
            self.assertTrue(geometry.live)
            self.assertEqual((len(geometry.points), geometry.edges), (1, ()))
            axis = link['target_face']
            self.assertEqual((axis['version'], axis['body_frame'], axis['track_survivors']), (3, True, False))
        self.assert_point(named_geometry.points[0], polar(5., math.atan2(4., 7.), 5.))
        self.assert_point(typed_geometry.points[0], (5., 0., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named, typed]})
        self.assertTrue({stock.id, sketch.id, datum.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.set_parameters({'offset': -4.})
        graph.edit(datum.id, parameters=point_params(0., 9., 7.))
        self.assertFalse(graph.link_issues)
        first, second = graph.results[receiver.id].linked_points
        self.assert_point(first, (5., 0., 5.))
        self.assert_point(second, (0., 5., 5.))

    def test_unresolved_tie_retains_last_point_and_explicit_relink_keeps_mode(self):
        graph, stock, sketch, datum, receiver, index = design()
        old, geometry = project(graph, datum, stock, index)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [old]})
        graph.edit(datum.id, parameters=point_params(-8., -8., 7.))
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, old['id'])
        self.assertIn('ambiguous', row.issue)
        self.assertTrue(row.can_relink)
        self.assertTrue(row.can_break)
        self.assertFalse(row.can_group_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], geometry.points[0])
        frozen_graph = detach_sketch_links(graph, receiver.id, (old['id'],))
        self.assertFalse(frozen_graph.results[receiver.id].linked_points)
        self.assert_point(frozen_graph.results[receiver.id].detached_points[0], geometry.points[0])
        graph.edit(datum.id, parameters=point_params(0., 0., 4.))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'cylinder axis'):
            project(graph, datum, stock, index, link_id=old['id'])
        graph.edit(datum.id, parameters=point_params(2., 7., 8.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], polar(5., math.atan2(7., 2.), 5.))
        graph.edit(datum.id, parameters=point_params(-8., -8., 7.))
        spare = Feature.create('New source', 'datum_point', point_params(0., 9., 1.))
        graph = graph.inserting(len(graph.features) - 1, [spare])
        replacement, proof = project(graph, spare, stock, index, link_id=old['id'])
        invalid = {**replacement, 'direction_mode': 'closest_planar_datum_point'}
        with self.assertRaisesRegex(ValueError, 'projection direction and mode'):
            relink_lost_projection(graph, receiver.id, old['id'], invalid, proof)
        updated = relink_lost_projection(graph, receiver.id, old['id'], replacement, proof)
        self.assertEqual(updated.feature_step(receiver.id).parameters['links'][0]['id'], old['id'])
        self.assertFalse(lost_projections(updated, receiver.id))
        self.assert_point(updated.results[receiver.id].linked_points[0], (0., 5., 1.))
        self.assertTrue(lost_projections(graph, receiver.id))

    def test_recipe_rejects_vectors_unstable_sources_and_planar_fallback(self):
        graph, stock, sketch, datum, _, index = design()
        link, _ = project(graph, sketch, stock, index, point_name='mark')
        alternate, _ = project(graph, sketch, stock, index, point_name='alternate')
        self.assertFalse(same_surface_projection(link, alternate))
        for bad in (
                {**link, 'kind': 'datum_point'},
                {**link, 'vector': [0., 0., -1.]},
                {**link, 'source_id': stock.id},
                {**link, 'target_face': {**link['target_face'], 'track_survivors': True}}):
            with self.assertRaises(ValueError):
                validate_surface_projection(bad)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'standalone'):
            project(graph, sketch, stock, index, point_name='line_start')
        planar_index = face_index(graph, stock, cad.GeomType.PLANE)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'without holes or caps'):
            project(graph, datum, stock, planar_index)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_planar_point_projection(sketch.id, graph.results[sketch.id], 'mark', stock.id,
                                         graph.results[stock.id], index, graph.body_names[stock.id])
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(link, graph.results[sketch.id], None, None)

    def test_archive_roundtrip_and_downgrade_refusal_for_both_modes(self):
        graph, stock, sketch, datum, receiver, index = design()
        named, _ = project(graph, sketch, stock, index, point_name='mark')
        typed, _ = project(graph, datum, stock, index)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named, typed]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Cylinders.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            for actual, expected in zip(opened.results[receiver.id].linked_points,
                                        graph.results[receiver.id].linked_points, strict=True):
                self.assert_point(actual, expected)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], CYLINDRICAL_POINT_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
