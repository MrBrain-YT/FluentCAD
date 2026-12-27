"""Disk and ring point recipes preserve their selected region across edits."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection,
    make_planar_vertex_projection, rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_ARCHIVE, PLANAR_ROUND_POINT_REGION
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as point_design
from test_sketch_planar_datum_projection import point_params
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_round_point import round_plane
from test_zz_sweep_native_guides import frozen


def make_plate(name, inner=None):
    return frozen(name, cad.Solid.extrude(round_plane(outer=10., inner=inner), (0., 0., -2.)))


def design():
    graph, stock, sketch, datum, receiver, _ = point_design()
    disk, ring = make_plate('Planar disk'), make_plate('Planar ring', 4.)
    moved = Feature.create('Placed ring', 'move', {'translation': ['shift', 0., 0.]}, ring.id)
    graph = graph.inserting(len(graph.features) - 1, [disk, ring, moved], parameters={'shift': 0., 'offset': 4.})
    graph.edit(datum.id, parameters=point_params(2., 0., 8.))
    return graph, stock, sketch, datum, receiver, disk, moved


def face_index(graph, target):
    faces = graph.results[target.id].faces()
    return next(i for i, face in enumerate(faces)
                if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z) < 1.e-7)


def support(graph, target):
    return target.id, graph.results[target.id], face_index(graph, target), graph.body_names[target.id]


def project_datum(graph, datum, target, **settings):
    return make_planar_datum_projection(datum.id, graph.results[datum.id], *support(graph, target), **settings)


class PlanarRoundPointLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - cad.Vector(expected)).length, 2.e-8)

    def test_named_datum_and_vertex_use_admitted_round_or_polygon_semantics(self):
        graph, stock, sketch, datum, receiver, disk, ring = design()
        named, named_geom = make_planar_point_projection(sketch.id, graph.results[sketch.id], 'mark',
                                                         *support(graph, disk))
        typed, typed_geom = project_datum(graph, datum, ring)
        body = graph.results[stock.id]
        vertices = list(body.vertices())
        vertex_index = next(i for i, vertex in enumerate(vertices) if vertex.center().Z > 1.)
        vertex, vertex_geom = make_planar_vertex_projection(stock.id, body, graph.body_names[stock.id], vertex_index,
                                                            *support(graph, disk))
        for link, region, kind in ((named, 'disk', 'sketch_point'), (typed, 'annulus', 'datum_point'),
                                    (vertex, 'disk', 'vertex')):
            self.assertEqual((link[PLANAR_ROUND_POINT_REGION], link['kind']), (region, kind))
            self.assertEqual(link['target_face']['version'], 3)
        self.assert_point(named_geom.points[0], (7., 4., 0.))
        self.assert_point(typed_geom.points[0], (4., 0., 0.))
        start = vertices[vertex_index].center()
        self.assert_point(vertex_geom.points[0], (start.X, start.Y, 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named, typed, vertex]})
        graph.set_parameters({'shift': -1., 'offset': -4.})
        built = graph.results[receiver.id]
        self.assert_point(built.linked_points[0], (7., -4., 0.))
        self.assert_point(built.linked_points[1], (3., 0., 0.))
        self.assertFalse(lost_projections(graph, receiver.id))

    def test_annular_axis_loss_refuses_disk_repair_and_restores_last_exact_point(self):
        graph, _, _, datum, receiver, disk, ring = design()
        link, original = project_datum(graph, datum, ring)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': 2., 'offset': 4.})
        self.assertIn('axis', lost_projections(graph, receiver.id)[0].issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], original.points[0])
        alternate = Feature.create('Alternate axis datum', 'datum_point', point_params(3., 0., 8.))
        graph = graph.inserting(len(graph.features) - 1, [alternate])
        wrong, wrong_geom = project_datum(graph, alternate, disk, link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'original planar point boundary type'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, wrong_geom)
        repaired, geom = project_datum(graph, alternate, ring, link_id=link['id'])
        candidate = relink_lost_projection(graph, receiver.id, link['id'], repaired, geom)
        self.assertFalse(lost_projections(candidate, receiver.id))
        self.assert_point(candidate.results[receiver.id].linked_points[0], (6., 0., 0.))
        self.assertTrue(lost_projections(graph, receiver.id))
        graph.set_parameters({'shift': -1., 'offset': 4.})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (3., 0., 0.))

    def test_live_vector_leaving_material_preserves_exact_hit_without_switching_to_nearest(self):
        graph, _, _, datum, receiver, disk, ring = design()
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'ray misses'):
            project_datum(graph, datum, ring, vector=[0., 0., -1.])
        graph.edit(datum.id, parameters=point_params(6., 0., 8.))
        link, preview = project_datum(graph, datum, ring, vector=[0., 0., -1.])
        other, _ = project_datum(graph, datum, disk, vector=[0., 0., -1.])
        self.assert_point(preview.points[0], (6., 0., 0.))
        self.assertFalse(same_surface_projection(link, other))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': 4., 'offset': 4.})
        self.assertIn('ray misses', lost_projections(graph, receiver.id)[0].issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], (6., 0., 0.))

    def test_v767_keeps_explicit_region_and_legacy_binding_does_not_infer_it_on_replay(self):
        graph, _, _, datum, receiver, disk, ring = design()
        link, _ = project_datum(graph, datum, ring)
        legacy = deepcopy(link)
        legacy.pop(PLANAR_ROUND_POINT_REGION)
        self.assertFalse(same_surface_projection(link, legacy))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'straight-edged'):
            rebuild_surface_projection(legacy, graph.results[datum.id], graph.results[ring.id], graph.body_names[ring.id])
        mismatched = {**link, 'target_face': project_datum(graph, datum, disk)[0]['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original disk or ring'):
            rebuild_surface_projection(mismatched, graph.results[datum.id], graph.results[disk.id],
                                       graph.body_names[disk.id])
        for bad in (None, '', ['disk'], 'polygon'):
            with self.assertRaisesRegex(ValueError, 'fixed disk or ring'):
                validate_surface_projection({**link, PLANAR_ROUND_POINT_REGION: bad})
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Circular region point.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_point(opened.results[receiver.id].linked_points[0], (4., 0., 0.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_ROUND_POINT_ARCHIVE)
                        manifest['version'] = 766
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
