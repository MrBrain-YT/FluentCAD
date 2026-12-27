"""Stable solid vertices project onto certified analytic curved faces."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_vertex_projection, make_round_vertex_projection, rebuild_surface_projection,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST
from UI.model.sketch_round_vertex_projection import ROUND_VERTEX_CLOSEST, ROUND_VERTEX_CLOSEST_ARCHIVE, ROUND_VERTEX_FAMILY
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as point_design
from test_planar_round_point_links import make_plate, support as planar_support
from test_zz_sweep_native_guides import frozen


def design():
    graph, cylinder, _, _, receiver, _ = point_design()
    box = {'type': 'box', 'dimensions': [2., 2., 2.], 'position': [7., 5., 5.]}
    seed = Feature.create('Original box', 'primitive', box)
    duplicate = Feature.create('Distinct box at same coordinates', 'primitive', box)
    source = Feature.create('Rigid source', 'move', {'translation': [0., 0., 0.]}, seed.id)
    same_cylinder = frozen('Separate cylindrical face', cad.Solid.make_cylinder(5., 5., angle=90.))
    sphere = frozen('Periodic spherical face', cad.Solid.make_sphere(7., cad.Plane.XY))
    cone = frozen('Conical face', cad.Solid.make_cone(6., 3., 8.))
    torus = frozen('Full ring torus', cad.Solid.make_torus(10., 3.))
    torus_patch = frozen('Finite torus', cad.Solid.make_torus(10., 3., start_angle=-45., end_angle=75., major_angle=130.))
    flat = make_plate('Existing circular plane')
    graph = graph.inserting(len(graph.features) - 1, [seed, duplicate, source, same_cylinder, sphere, cone, torus,
                                                       torus_patch, flat])
    return graph, seed, duplicate, source, cylinder, same_cylinder, sphere, cone, torus, torus_patch, flat, receiver


def project(graph, source, target, family, geometry, *, point=(8., 6., 6.), link_id=None):
    body = graph.results[source.id]
    i, = [idx for idx, vertex in enumerate(body.vertices()) if (vertex.center()-cad.Vector(point)).length < 1.e-7]
    result = graph.results[target.id]
    j, = [idx for idx, face in enumerate(result.faces()) if face.geom_type == geometry]
    return make_round_vertex_projection(source.id, body, graph.body_names[source.id], i, target.id, result, j,
                                        graph.body_names[target.id], family=family, link_id=link_id)


class RoundVertexProjectionLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_native_vertex_produces_exact_curved_feet_actual_body_frame_and_distinct_family(self):
        graph, _, _, source, cylinder, _, sphere, cone, torus, patch, _, receiver = design()
        # Independent meridian-line projection for the finite cone. The
        # section goes from (6,0) to (3,8) in radial-distance / Z space.
        t = ((10.-6.)*(-3.)+6.*8.)/(3.**2+8.**2)
        cone_radius, cone_z = 6.-3.*t, 8.*t
        edge_angle = math.radians(75.)
        edge_radius = 10.+3.*math.cos(edge_angle)
        links = []
        for feature, family, geometry, exact in (
                (cylinder, 'cylinder', cad.GeomType.CYLINDER, (4., 3., 5.)),
                (sphere, 'sphere-periodic', cad.GeomType.SPHERE, cad.Vector(8., 6., 6.).normalized()*7.),
                (cone, 'cone', cad.GeomType.CONE, (.8*cone_radius, .6*cone_radius, cone_z)),
                (torus, 'torus', cad.GeomType.TORUS, (8., 6., 3.)),
                (patch, 'torus', cad.GeomType.TORUS, (.8*edge_radius, .6*edge_radius, 3.*math.sin(edge_angle)))):
            with self.subTest(family=family, target=feature.name):
                link, preview = project(graph, source, feature, family, geometry)
                self.assertEqual((link['kind'], link['direction_mode'], link[ROUND_VERTEX_FAMILY]),
                                 ('vertex', ROUND_VERTEX_CLOSEST, family))
                self.assertEqual(link['source_vertex']['body_id'], graph.body_names[source.id][0])
                self.assertEqual(link['target_face']['version'], 3)
                self.assertFalse(preview.edges)
                self.assert_point(preview.points[0], exact)
                links.append(link)
        self.assertEqual([link.get(TOROIDAL_POINT_REGION) for link in links],
                         [None, None, None, 'full-ring', 'bounded-both'])
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        self.assertTrue({source.id, cylinder.id, sphere.id, cone.id, torus.id, patch.id}
                        <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(source.id, parameters={'translation': [-2., 2., 0.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (3., 4., 5.))
        self.assert_point(graph.results[receiver.id].linked_points[3], (6., 8., 3.))

    def test_same_solid_curved_target_preserves_both_body_local_witnesses_through_pose(self):
        graph, _, _, _, cylinder, _, _, _, _, _, _, receiver = design()
        rotated = Feature.create('Placed quarter cylinder', 'move', {'translation': [0., 0., 0.]}, cylinder.id)
        graph = graph.inserting(len(graph.features) - 1, [rotated])
        link, preview = project(graph, rotated, rotated, 'cylinder', cad.GeomType.CYLINDER, point=(5., 0., 5.))
        self.assert_point(preview.points[0], (5., 0., 5.))
        self.assertEqual(link['source_vertex']['body_id'], link['target_face']['body_id'])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertEqual(set(feature_dependencies(graph.feature_step(receiver.id))), {receiver.input_id, rotated.id})
        graph.edit(rotated.id, parameters={'translation': [4., 1., 2.], 'rotation': [0., 0., 90.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 6., 7.))

    def test_lost_vertex_repair_keeps_original_curved_face_and_rejects_an_identical_survivor(self):
        graph, seed, duplicate, source, cylinder, same_cylinder, _, _, _, _, _, receiver = design()
        link, _ = project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, input_id=duplicate.id)
        self.assertNotEqual(graph.body_names[source.id][0], link['source_vertex']['body_id'])
        issue, = lost_projections(graph, receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertFalse(issue.can_group_relink)
        role, previous = lost_vertex_projection_repair(graph, receiver.id, link['id'])
        self.assertEqual((role, previous['target_face']), ('source_vertex', link['target_face']))
        replacement, preview = project(graph, source, same_cylinder, 'cylinder', cad.GeomType.CYLINDER,
                                       link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'only the lost vertex'):
            relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        replacement, preview = project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER, link_id=link['id'])
        repaired = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0], (4., 3., 5.))
        self.assertTrue(lost_projections(graph, receiver.id))
        graph.edit(source.id, input_id=seed.id)
        self.assertFalse(lost_projections(graph, receiver.id))

    def test_lost_face_requires_same_family_and_only_the_original_solid_vertex(self):
        graph, _, duplicate, source, cylinder, replacement_cyl, sphere, _, _, _, _, receiver = design()
        link, _ = project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        data = graph.to_data()
        data['features'] = [step for step in data['features'] if step['id'] != cylinder.id]
        absent = FeatureGraph.from_data(data)
        issue, = lost_projections(absent, receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertEqual(lost_vertex_projection_repair(absent, receiver.id, link['id'])[0], 'target_face')
        self.assert_point(absent.results[receiver.id].linked_points[0], (4., 3., 5.))
        for new_source, target, family, geometry, message in (
                (duplicate, replacement_cyl, 'cylinder', cad.GeomType.CYLINDER, 'only the lost face'),
                (source, sphere, 'sphere-periodic', cad.GeomType.SPHERE, 'original round vertex face family')):
            new, preview = project(absent, new_source, target, family, geometry, link_id=link['id'])
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                relink_lost_projection(absent, receiver.id, link['id'], new, preview)
        new, preview = project(absent, source, replacement_cyl, 'cylinder', cad.GeomType.CYLINDER,
                               link_id=link['id'])
        fixed = relink_lost_projection(absent, receiver.id, link['id'], new, preview)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], (4., 3., 5.))

    def test_775_exact_archive_uses_stable_typed_refs_and_rejects_old_format_or_vector(self):
        graph, _, _, source, cylinder, _, _, _, torus, _, flat, receiver = design()
        link, _ = project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER)
        toroidal, _ = project(graph, source, torus, 'torus', cad.GeomType.TORUS)
        body = graph.results[source.id]
        i, = [idx for idx, v in enumerate(body.vertices()) if (v.center()-cad.Vector(8., 6., 6.)).length < 1.e-7]
        planar, _ = make_planar_vertex_projection(source.id, body, graph.body_names[source.id], i, *planar_support(graph, flat))
        self.assertEqual(planar['direction_mode'], PLANAR_VERTEX_CLOSEST)
        for changes in ({ROUND_VERTEX_FAMILY: {}}, {ROUND_VERTEX_FAMILY: 'plane'}, {'kind': 'datum_point'},
                        {'source_vertex': {**link['source_vertex'], 'body_frame': False}}, {'vector': [0, 0, -1]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_surface_projection({**link, **changes})
        self.assertFalse(same_surface_projection(link, {**link, ROUND_VERTEX_FAMILY: 'cone'}))
        inconsistent = {**link, 'target_face': toroidal['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'cylindrical'):
            rebuild_surface_projection(inconsistent, body, graph.results[torus.id], graph.body_names[torus.id],
                                       source_names=graph.body_names[source.id])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [planar, link, toroidal]})
        graph.edit(source.id, parameters={'translation': [-8., -6., 0.]})
        self.assertEqual(len(lost_projections(graph, receiver.id)), 2)
        self.assertFalse(any(row.can_relink for row in lost_projections(graph, receiver.id)))
        detached = detach_sketch_links(graph, receiver.id, [link['id']])
        self.assert_point(detached.results[receiver.id].detached_points[0], (4., 3., 5.))
        with TemporaryDirectory() as work:
            saved, wrong = (Path(work) / name for name in ('Curved vertex.fcad', 'Wrong version.fcad'))
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            for actual, expected in zip(opened.results[receiver.id].linked_points,
                                        ((0., 0., 0.), (4., 3., 5.), (8., 6., 3.)), strict=True):
                self.assert_point(actual, expected)
            opened.edit(source.id, parameters={'translation': [-2., 2., 0.]})
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[2], (6., 8., 3.))
            with ZipFile(saved) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], ROUND_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(wrong)
