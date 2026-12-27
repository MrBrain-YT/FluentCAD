"""Conical point links keep exact solid identity, source kinds and native archive."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_conical_point_projection, rebuild_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_conical_point_projection import (
    CONICAL_DATUM_POINT_CLOSEST, CONICAL_NAMED_POINT_CLOSEST, CONICAL_POINT_ARCHIVE,
)
from UI.model.sketch_cylindrical_point_projection import CYLINDRICAL_DATUM_POINT_CLOSEST
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as cylinder_design, face_index, project as cylinder_project
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen


def design():
    graph, cylinder, sketch, datum, receiver, cyl_index = cylinder_design()
    cone = frozen('Quarter frustum', cad.Solid.make_cone(4., 5.4, 6., angle=90.))
    spare = Feature.create('Alternative datum', 'datum_point', point_params(0., 8., 10.))
    graph = graph.inserting(len(graph.features) - 1, [cone, spare])
    cone_index = face_index(graph, cone, cad.GeomType.CONE)
    return graph, cone, cone_index, cylinder, cyl_index, sketch, datum, spare, receiver


def project(graph, source, cone, index, **options):
    return make_conical_point_projection(source.id, graph.results[source.id], cone.id,
                                         graph.results[cone.id], index, graph.body_names[cone.id], **options)


class ConicalPointLinkTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - cad.Vector(expected)).length, 2.e-7)

    def test_exact_conical_falls_on_distinct_rims_and_named_point_updates(self):
        graph, cone, face, _, _, sketch, datum, _, receiver = design()
        named, named_geometry = project(graph, sketch, cone, face, point_name='mark')
        typed, typed_geometry = project(graph, datum, cone, face)
        self.assertEqual((named['kind'], named['direction_mode']), ('sketch_point', CONICAL_NAMED_POINT_CLOSEST))
        self.assertEqual((typed['kind'], typed['direction_mode']), ('datum_point', CONICAL_DATUM_POINT_CLOSEST))
        for link, geometry in ((typed, typed_geometry), (named, named_geometry)):
            ref = link['target_face']
            self.assertEqual((ref['feature_id'], ref['version'], ref['body_frame'], ref['track_survivors']),
                             (cone.id, 3, True, False))
            self.assertEqual((geometry.spatial, geometry.live, geometry.edges, len(geometry.points)), (True, True, (), 1))
        self.assert_point(named_geometry.points[0], polar(5.4, math.atan2(4., 7.), 6.))
        # Project the *source* onto the actual sloping generator before clamping.
        self.assert_point(typed_geometry.points[0], (4., 0., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named, typed]})
        graph.set_parameters({'offset': -4.})
        graph.edit(datum.id, parameters=point_params(0., 8., 10.))
        built = graph.results[receiver.id]
        self.assertFalse(graph.link_issues)
        self.assert_point(built.linked_points[0], (5.4, 0., 6.))
        self.assert_point(built.linked_points[1], (0., 5.4, 6.))

    def test_gap_tie_is_unresolved_retains_last_point_and_can_relink_without_switching_type(self):
        graph, cone, face, cylinder, cyl_index, _, datum, spare, receiver = design()
        old, geometry = project(graph, datum, cone, face)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [old]})
        graph.edit(datum.id, parameters=point_params(-8., -8., 4.))
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, old['id'])
        self.assertIn('ambiguous', row.issue)
        self.assertTrue(row.can_relink)
        self.assertTrue(row.can_break)
        self.assertFalse(row.can_group_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], geometry.points[0])
        detached = detach_sketch_links(graph, receiver.id, (old['id'],))
        self.assert_point(detached.results[receiver.id].detached_points[0], geometry.points[0])
        self.assertFalse(detached.results[receiver.id].linked_points)
        wrong, wrong_preview = cylinder_project(graph, spare, cylinder, cyl_index, link_id=old['id'])
        self.assertEqual(wrong['direction_mode'], CYLINDRICAL_DATUM_POINT_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'projection direction and mode'):
            relink_lost_projection(graph, receiver.id, old['id'], wrong, wrong_preview)
        replacement, preview = project(graph, spare, cone, face, link_id=old['id'])
        restored = relink_lost_projection(graph, receiver.id, old['id'], replacement, preview)
        self.assertFalse(lost_projections(restored, receiver.id))
        self.assertEqual(restored.feature_step(receiver.id).parameters['links'][0]['id'], old['id'])
        self.assert_point(restored.results[receiver.id].linked_points[0], (0., 5.4, 6.))
        self.assertTrue(lost_projections(graph, receiver.id))

    def test_wrong_recipe_shapes_invalid_fields_and_apex_cone_fail_closed(self):
        graph, cone, face, cylinder, cyl_index, sketch, datum, _, receiver = design()
        good, _ = project(graph, datum, cone, face)
        for link in (
                {**good, 'kind': 'sketch_point', 'point_name': 'mark'},
                {**good, 'source_id': cone.id},
                {**good, 'target_face': {**good['target_face'], 'track_survivors': True}},
                {**good, 'vector': [0., 0., -1.]}):
            with self.assertRaises(ValueError):
                validate_surface_projection(link)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'without holes or caps'):
            project(graph, datum, cylinder, cyl_index)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'standalone'):
            project(graph, sketch, cone, face, point_name='line_start')
        apex = frozen('Untruncated cone', cad.Solid.make_cone(4., 0., 8.))
        graph = graph.inserting(len(graph.features) - 1, [apex])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'away from the apex'):
            project(graph, datum, apex, face_index(graph, apex, cad.GeomType.CONE))
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(good, graph.results[datum.id], None, None)
        self.assertFalse(graph.feature_step(receiver.id).parameters.get('links'))

    def test_mixed_archives_preserve_all_three_recipes_and_reject_downgrade(self):
        graph, cone, face, cylinder, cyl_index, sketch, datum, _, receiver = design()
        links = [cylinder_project(graph, datum, cylinder, cyl_index)[0], project(graph, datum, cone, face)[0],
                 project(graph, sketch, cone, face, point_name='mark')[0]]
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Round points.fcad', 'Wrong version.fcad'))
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
                        self.assertEqual(manifest['version'], CONICAL_POINT_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
