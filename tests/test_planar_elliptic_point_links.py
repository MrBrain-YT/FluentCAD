"""A point projection retains an exact elliptical support recipe in the history."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.main.sketch_point_surface_panel import planar_supports
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection,
    make_planar_vertex_projection, rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_ARCHIVE, PLANAR_ELLIPTIC_POINT_REGION
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_REGION
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as point_design
from test_planar_round_point_links import make_plate, support
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen


REGION = PLANAR_ELLIPTIC_POINT_REGION
MIXED = {'circular': 1, 'elliptical': 1}


def ellipse_plate(title, *, hole='none'):
    outer = cad.Wire.make_ellipse(14., 8.)
    circles = (cad.Wire.make_circle(1.2, cad.Plane((4., 3., 0.))),)
    oblong = cad.Wire.make_ellipse(3., 1.7, cad.Plane((-5., -1., 0.)))
    holes = {'none': (), 'mixed': (*circles, oblong),
             'circular': (*circles, cad.Wire.make_circle(1.8, cad.Plane((-5., -1., 0.))))}[hole]
    return frozen(title, cad.Solid.extrude(cad.Face(outer, list(holes)), (0., 0., -2.)))


def design():
    graph, stock, sketch, datum, receiver, _ = point_design()
    disk = ellipse_plate('Solid ellipse')
    mixed = ellipse_plate('Two different openings', hole='mixed')
    wrong = ellipse_plate('Two circular openings', hole='circular')
    moved = Feature.create('Placed perforated ellipse', 'move', {'translation': ['shift', 0., 0.]}, mixed.id)
    axis = Feature.create('Earlier direction axis', 'datum_axis', axis_definition(0., 0., -1.))
    graph = graph.inserting(len(graph.features) - 1, [disk, mixed, wrong, moved, axis], parameters={**graph.parameters, 'shift': 0.})
    graph.edit(datum.id, parameters=point_params(4.5, 3., 8.))
    return graph, stock, sketch, datum, receiver, disk, moved, wrong, axis


def datum_projection(graph, datum, target, **settings):
    return make_planar_datum_projection(datum.id, graph.results[datum.id], *support(graph, target), **settings)


class PlanarEllipticPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual - cad.Vector(expect)).length, 2.e-8)

    def test_named_datum_and_solid_vertex_share_the_same_typed_geometry_without_curve_recipe(self):
        graph, stock, sketch, datum, receiver, disk, moved, _, _ = design()
        named, named_preview = make_planar_point_projection(sketch.id, graph.results[sketch.id], 'mark',
                                                            *support(graph, disk))
        typed, typed_preview = datum_projection(graph, datum, moved)
        body = graph.results[stock.id]
        vertices = list(body.vertices())
        i = next(i for i, v in enumerate(vertices) if v.center().Z > 1.)
        vertex, vertex_preview = make_planar_vertex_projection(stock.id, body, graph.body_names[stock.id], i,
                                                               *support(graph, disk))
        start = vertices[i].center()
        self.assert_point(named_preview.points[0], (7., 4., 0.))
        self.assert_point(typed_preview.points[0], (5.2, 3., 0.))
        self.assert_point(vertex_preview.points[0], (start.X, start.Y, 0.))
        for link, geom, kind, expected in ((named, named_preview, 'sketch_point', {'circular': 0, 'elliptical': 0}),
                                          (typed, typed_preview, 'datum_point', MIXED),
                                          (vertex, vertex_preview, 'vertex', {'circular': 0, 'elliptical': 0})):
            self.assertEqual((link['kind'], link[REGION], link['target_face']['version']), (kind, expected, 3))
            self.assertFalse(geom.edges)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named, typed, vertex]})
        graph.set_parameters({'shift': -.2, 'offset': -4.})
        built = graph.results[receiver.id]
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(built.linked_points[0], (7., -4., 0.))
        self.assert_point(built.linked_points[1], (5., 3., 0.))

    def test_last_good_center_tie_and_repair_requires_same_opening_types_not_just_number(self):
        graph, _, _, datum, receiver, _, moved, wrong, _ = design()
        link, _ = datum_projection(graph, datum, moved)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': .5, 'offset': 4.})
        self.assertIn('center of a circular opening', lost_projections(graph, receiver.id)[0].issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], (5.2, 3., 0.))
        alternate = Feature.create('Replacement source', 'datum_point', point_params(5., 3., 8.))
        graph = graph.inserting(len(graph.features) - 1, [alternate])
        replacement, preview = datum_projection(graph, alternate, wrong, link_id=link['id'])
        self.assertEqual(replacement[REGION], {'circular': 2, 'elliptical': 0})
        with self.assertRaisesRegex(ValueError, 'original planar point boundary type'):
            relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        replacement, preview = datum_projection(graph, alternate, moved, link_id=link['id'])
        healed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assert_point(healed.results[receiver.id].linked_points[0], (5.7, 3., 0.))
        self.assertFalse(lost_projections(healed, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))
        graph.set_parameters({'shift': -.25, 'offset': 4.})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (4.95, 3., 0.))

    def test_fixed_vector_and_live_axis_miss_without_switching_to_nearest_then_recover(self):
        graph, _, _, datum, receiver, _, moved, _, axis = design()
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'ray misses'):
            datum_projection(graph, datum, moved, vector=(0., 0., -1.))
        graph.edit(datum.id, parameters=point_params(7., 3., 8.))
        axis_ref = make_projection_direction(axis.id, 'axis')
        live, _ = datum_projection(graph, datum, moved, vector=PlanarPointConstructionDirection(axis_ref, graph.results))
        fixed, _ = datum_projection(graph, datum, moved, vector=(0., 0., -1.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [fixed, live]})
        self.assertIn(axis.id, feature_dependencies(graph.feature_step(receiver.id)))
        graph.edit(axis.id, parameters=axis_definition(-3., 0., -8.))
        issue, = lost_projections(graph, receiver.id)
        self.assertEqual(issue.identifier, live['id'])
        self.assertIn('ray misses', issue.issue)
        for actual in graph.results[receiver.id].linked_points:
            self.assert_point(actual, (7., 3., 0.))
        graph.edit(axis.id, parameters=axis_definition(2., 0., -8.))
        self.assertFalse(lost_projections(graph, receiver.id))
        for actual, expected in zip(graph.results[receiver.id].linked_points, ((7., 3., 0.), (9., 3., 0.)), strict=True):
            self.assert_point(actual, expected)
        graph.set_parameters({'shift': 3., 'offset': 4.})
        issue, = lost_projections(graph, receiver.id)
        self.assertEqual(issue.identifier, fixed['id'])
        self.assertIn('ray misses', issue.issue)

    def test_target_repair_catalog_distinguishes_solid_ellipse_mixed_openings_and_legacy_flat_faces(self):
        graph, stock, _, _, receiver, disk, moved, wrong, _ = design()
        names = planar_supports(graph, receiver.id, match_planar_region=True, elliptic_region=MIXED)
        self.assertIn(support(graph, moved)[2], names[moved.id][1])
        self.assertNotIn(wrong.id, names)
        self.assertNotIn(disk.id, names)
        self.assertNotIn(stock.id, names)
        names = planar_supports(graph, receiver.id, match_planar_region=True,
                                elliptic_region={'circular': 0, 'elliptical': 0})
        self.assertIn(support(graph, disk)[2], names[disk.id][1])
        self.assertNotIn(moved.id, names)
        names = planar_supports(graph, receiver.id, match_planar_region=True)
        self.assertNotIn(disk.id, names)
        self.assertNotIn(moved.id, names)

    def test_archive_version_requires_strict_shape_metadata_and_never_implicitly_upgrades_old_recipes(self):
        graph, _, _, datum, receiver, disk, moved, wrong, _ = design()
        link, _ = datum_projection(graph, datum, moved)
        legacy = deepcopy(link)
        legacy.pop(REGION)
        self.assertFalse(same_surface_projection(link, legacy))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'straight-edged'):
            rebuild_surface_projection(legacy, graph.results[datum.id], graph.results[moved.id], graph.body_names[moved.id])
        for target in (disk, wrong):
            mismatched = {**link, 'target_face': datum_projection(graph, datum, target)[0]['target_face']}
            with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original opening types and counts'):
                rebuild_surface_projection(mismatched, graph.results[datum.id], graph.results[target.id],
                                           graph.body_names[target.id])
        for invalid in (None, {}, {'circular': 1}, {'circular': True, 'elliptical': 1},
                        {'circular': -1, 'elliptical': 1}, {'circular': 4, 'elliptical': 1}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'valid fixed ellipse'):
                validate_surface_projection({**link, REGION: invalid})
        with self.assertRaisesRegex(ValueError, 'valid fixed ellipse'):
            validate_surface_projection({**link, PLANAR_ROUND_POINT_REGION: 'annulus'})
        circular = make_plate('Existing v767 disk')
        graph = graph.inserting(len(graph.features) - 1, [circular])
        previous, _ = datum_projection(graph, datum, circular)
        self.assertEqual(previous[PLANAR_ROUND_POINT_REGION], 'disk')
        self.assertNotIn(REGION, previous)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link, previous]})
        graph.set_parameters({'shift': .5, 'offset': 4.})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Ellipse point.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_point(opened.results[receiver.id].linked_points[0], (5.2, 3., 0.))
            self.assert_point(opened.results[receiver.id].linked_points[1], (4.5, 3., 0.))
            self.assertIn('center of a circular opening', lost_projections(opened, receiver.id)[0].issue)
            opened.set_parameters({'shift': -.5, 'offset': 4.})
            self.assertFalse(lost_projections(opened, receiver.id))
            self.assert_point(opened.results[receiver.id].linked_points[0], (4.7, 3., 0.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_ELLIPTIC_POINT_ARCHIVE)
                        manifest['version'] = PLANAR_ELLIPTIC_POINT_ARCHIVE - 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
