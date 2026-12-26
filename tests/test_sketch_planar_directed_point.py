"""Directed point projections respect forward ray and true finite face trim."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad

from test_sketch_planar_point_projection import design
from test_sketch_planar_datum_projection import datum_design, point_params
from test_sketch_planar_vertex_projection import vertex_design
from test_sketch_polygon_closest import HOLE, OUTER, polygon
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection,
    make_planar_vertex_projection, same_surface_projection,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_point_projection import PLANAR_POINT_VECTOR, PLANAR_POINT_VECTOR_ARCHIVE, directed_planar_point
from UI.model.snapshot import load_snapshot, save_snapshot


class DirectedPlanarPointTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual-cad.Vector(expect)).length, 2.e-8)

    def test_exact_direction_lands_on_material_and_inner_rim_under_rigid_motion(self):
        face = polygon(OUTER, (HOLE,))
        pose = cad.Pos(7., -18., 2.) * cad.Rot(-13., 41., 12.)
        frame = cad.Plane(pose)
        for start, direction, expected in (((1., 1., 4.), (1., 0., -2.), (3., 1., 0.)),
                                           ((2., 5., 4.), (1., 0., -2.), (4., 5., 0.)),
                                           ((12., 10., 0.), (0., 0., -1.), (12., 10., 0.))):
            for target, chart in ((face, cad.Plane.XY), (face.moved(pose), frame)):
                origin = chart.from_local_coords(start)
                unit = (chart.from_local_coords(direction)-chart.origin).normalized()
                hit = directed_planar_point(origin, unit, target)
                self.assert_point(hit, chart.from_local_coords(expected))
                self.assertLess((hit-origin).cross(unit).length, 1.e-8)
                self.assertLess(target.distance_to(cad.Vertex(*hit)), 1.e-8)

    def test_negative_parallel_off_face_and_mid_hole_never_fall_back_to_nearest_rim(self):
        face = polygon(OUTER, (HOLE,))
        cases = (((2., 5., 4.), (2., 0., -2.), 'misses the material'),
                 ((11., 9., 4.), (1., 0., -2.), 'misses the material'),
                 ((2., 2., 4.), (1., 0., 2.), 'forward projection ray'),
                 ((2., 2., -1.e-8), (0., 0., -1.), 'forward projection ray'),
                 ((2., 2., 0.), (1., 0., 0.), 'parallel'),
                 ((2., 2., 4.), (1., 0., 1.e-10), 'parallel'))
        for point, direction, error in cases:
            with self.subTest(point=point, direction=direction), self.assertRaisesRegex(ValueError, error):
                directed_planar_point(cad.Vector(point), cad.Vector(direction).normalized(), face)

    def test_named_and_construction_sources_create_only_one_linked_xyz_point(self):
        graph, surface, source, _, datum, _, _ = datum_design()
        support = surface.id, graph.results[surface.id], 0, graph.body_names.get(surface.id)
        sketch = graph.results[source.id]
        link, named = make_planar_point_projection(source.id, sketch, 'alternate', *support, vector=(0.5, 0., -1.))
        _, closest = make_planar_point_projection(source.id, sketch, 'alternate', *support)
        self.assert_point(closest.points[0], (10., 3., 0.))
        self.assert_point(named.points[0], (11.9, 3., 0.))
        self.assertFalse(named.edges)
        self.assertEqual(link['direction_mode'], PLANAR_POINT_VECTOR)
        scaled, _ = make_planar_point_projection(source.id, sketch, 'alternate', *support, vector=(1., 0., -2.))
        self.assertTrue(same_surface_projection(link, scaled))
        work, directed = make_planar_datum_projection(datum.id, graph.results[datum.id], *support,
                                                       vector=(-1., 0., -2.))
        self.assertEqual(work['kind'], 'datum_point')
        self.assert_point(directed.points[0], (2.4, 5., 0.))
        for forged in ({'vector': [0, 0, 0]}, {'kind': 'sketch_curve'}, {'direction_reference': {}},
                       {'vector': [0, 0, float('nan')]}):
            with self.subTest(forged=forged), self.assertRaises(ValueError):
                validate_sketch_links([{**link, **forged}])

    def test_vertex_same_solid_ray_uses_stable_body_identity_and_finite_face(self):
        graph, _, receiver, _, _, source = vertex_design()
        shape, names = graph.results[source.id], graph.body_names[source.id]
        vertex, = [i for i, v in enumerate(shape.vertices()) if (v.center()-cad.Vector(4.3, 5., 6.)).length < 1.e-7]
        bottom, = [i for i, face in enumerate(shape.faces()) if face.normal_at().Z < -.99]
        link, geometry = make_planar_vertex_projection(source.id, shape, names, vertex,
                                                       source.id, shape, bottom, names, vector=(-.5, -.5, -1.))
        self.assert_point(geometry.points[0], (3.3, 4., 4.))
        self.assertEqual(link['source_vertex']['body_id'], names[0])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, parameters={'translation': [3., 4., 5.]})
        self.assert_point(graph.results[receiver.id].linked_points[0], (6.3, 8., 9.))

    def test_archive_and_last_exact_hit_on_lost_material_then_recover(self):
        graph, surface, source, receiver = design()
        options = surface.id, graph.results[surface.id], 0, graph.body_names.get(surface.id)
        link, checked = make_planar_point_projection(source.id, graph.results[source.id], 'mark',
                                                       *options, vector=(-1., 0., -2.))
        self.assert_point(checked.points[0], (2.4, 5., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        params = dict(source.parameters)
        graph.edit(source.id, parameters={**params, 'points': {**params['points'], 'mark': [7.9, 5.]}})
        row, = lost_projections(graph, receiver.id)
        self.assertTrue(row.can_break)
        self.assertFalse(row.can_relink)
        self.assertIn('misses the material', row.issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], (2.4, 5., 0.))
        detached = detach_sketch_links(graph, receiver.id, (link['id'],))
        self.assert_point(detached.results[receiver.id].detached_points[0], (2.4, 5., 0.))
        self.assertFalse(detached.results[receiver.id].detached_edges)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'misses the material'):
            make_planar_point_projection(source.id, graph.results[source.id], 'mark', *options, vector=(-1., 0., -2.))
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work, name) for name in ('Ray hit.fcad', 'old.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_POINT_VECTOR_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
        opened.edit(source.id, parameters=params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assert_point(opened.results[receiver.id].linked_points[0], (2.4, 5., 0.))
