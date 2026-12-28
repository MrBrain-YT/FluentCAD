"""Opened cylindrical closest points are separate live and archived recipes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_cylindrical_opening_point_projection,
    make_cylindrical_point_projection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_cylindrical_opening_point import (
    CYLINDRICAL_OPENING_CLOSEST_ARCHIVE, CYLINDRICAL_OPENING_DATUM_CLOSEST, CYLINDRICAL_OPENING_NAMED_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import face_index
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen


def pierced_cylinder():
    stock = cad.Solid.make_cylinder(5., 10.)
    tool = cad.Solid.make_cylinder(8., 6., angle=math.degrees(1.))
    tool = tool.moved(cad.Pos(0., 0., 2.) * cad.Rot(0., 0., math.degrees(.8)))
    return stock.cut(tool)


def design():
    stock = frozen('Cylinder with radial window', pierced_cylinder())
    plane = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 4.]})
    p = polar(7., .83, 4.)
    source = Feature.create('Named mark', 'planar_sketch', {
        'points': {'mark': [p.X, p.Y]}, 'entities': [],
    }, plane.id)
    datum = Feature.create('Typed point', 'datum_point', point_params(*polar(7., 1.3, 7.9)))
    workplane = Feature.create('Receiving plane', 'datum_plane', {'origin': [0., 0., 12.]})
    target = Feature.create('Linked results', 'planar_sketch', {'entities': []}, workplane.id)
    graph = FeatureGraph([stock, plane, source, datum, workplane, target])
    return graph, stock, source, datum, workplane, target


def project(graph, stock, source, **options):
    return make_cylindrical_opening_point_projection(
        source.id, graph.results[source.id], stock.id, graph.results[stock.id],
        face_index(graph, stock, cad.GeomType.CYLINDER), graph.body_names[stock.id], **options)


class CylindricalOpeningPointLinkTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-7)

    def test_named_and_datum_links_update_rim_and_retain_world_point_when_receiver_moves(self):
        graph, stock, source, datum, workplane, target = design()
        named, named_geometry = project(graph, stock, source, point_name='mark')
        typed, typed_geometry = project(graph, stock, datum)
        for recipe, geometry, mode, kind in (
            (named, named_geometry, CYLINDRICAL_OPENING_NAMED_CLOSEST, 'sketch_point'),
            (typed, typed_geometry, CYLINDRICAL_OPENING_DATUM_CLOSEST, 'datum_point'),
        ):
            self.assertEqual((recipe['direction_mode'], recipe['kind']), (mode, kind))
            self.assertTrue(geometry.spatial and geometry.live)
            self.assertEqual((len(geometry.points), geometry.edges), (1, ()))
            self.assertEqual((recipe['target_face']['version'], recipe['target_face']['track_survivors']), (3, False))
        self.assert_point(named_geometry.points[0], polar(5., .8, 4.))
        self.assert_point(typed_geometry.points[0], polar(5., 1.3, 8.))
        graph.edit(target.id, parameters={'entities': [], 'links': [named, typed]})
        self.assertTrue({stock.id, source.id, datum.id} <= set(feature_dependencies(graph.feature_step(target.id))))
        p = polar(7., 1.77, 4.)
        graph.edit(source.id, parameters={'points': {'mark': [p.X, p.Y]}, 'entities': []})
        graph.edit(workplane.id, parameters={'origin': [-8., 3., -6.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
        self.assertFalse(lost_projections(graph, target.id))
        actual = graph.results[target.id].linked_points
        self.assert_point(actual[0], polar(5., 1.8, 4.))
        self.assert_point(actual[1], polar(5., 1.3, 8.))

    def test_tie_preserves_last_verified_point_and_explicit_relink_refuses_old_mode(self):
        graph, stock, _, datum, _, target = design()
        old, proof = project(graph, stock, datum)
        graph.edit(target.id, parameters={'entities': [], 'links': [old]})
        graph.edit(datum.id, parameters=point_params(*polar(7., 1.3, 5.)))
        row, = lost_projections(graph, target.id)
        self.assertEqual(row.identifier, old['id'])
        self.assertIn('ambiguous', row.issue)
        self.assertTrue(row.can_relink)
        self.assert_point(graph.results[target.id].linked_points[0], proof.points[0])
        alternate = Feature.create('New datum', 'datum_point', point_params(*polar(7., 1.3, 2.1)))
        graph = graph.inserting(len(graph.features) - 1, [alternate])
        replacement, candidate = project(graph, stock, alternate, link_id=old['id'])
        wrong = {**replacement, 'direction_mode': 'closest_cylindrical_datum_point'}
        with self.assertRaisesRegex(ValueError, 'projection direction and mode'):
            relink_lost_projection(graph, target.id, old['id'], wrong, candidate)
        updated = relink_lost_projection(graph, target.id, old['id'], replacement, candidate)
        self.assertFalse(lost_projections(updated, target.id))
        self.assertEqual(updated.feature_step(target.id).parameters['links'][0]['id'], old['id'])
        self.assert_point(updated.results[target.id].linked_points[0], polar(5., 1.3, 2.))
        self.assertTrue(lost_projections(graph, target.id))

    def test_wrong_target_or_recipe_never_falls_back_to_unpierced_wall_or_planar_face(self):
        graph, stock, _, datum, _, target = design()
        link, _ = project(graph, stock, datum)
        cap = face_index(graph, stock, cad.GeomType.PLANE)
        source, shape, names = graph.results[datum.id], graph.results[stock.id], graph.body_names[stock.id]
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'rectangular UV opening'):
            make_cylindrical_opening_point_projection(datum.id, source, stock.id, shape, cap, names)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'without holes'):
            make_cylindrical_point_projection(
                datum.id, source, stock.id, shape, face_index(graph, stock, cad.GeomType.CYLINDER), names)
        for invalid in ({**link, 'vector': [1., 0., 0.]}, {**link, 'kind': 'sketch_point'},
                        {**link, 'target_face': {**link['target_face'], 'track_survivors': True}}):
            with self.assertRaises(ValueError):
                validate_surface_projection(invalid)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(link, source, cad.Solid.make_cylinder(5., 10.), None)
        graph.edit(target.id, parameters={'entities': [], 'links': [link]})
        unpierced = frozen('Unpierced cylinder', cad.Solid.make_cylinder(5., 10.))
        graph.edit(stock.id, parameters=unpierced.parameters)
        row, = lost_projections(graph, target.id)
        self.assertEqual(row.identifier, link['id'])
        self.assert_point(graph.results[target.id].linked_points[0], polar(5., 1.3, 8.))
        graph.edit(stock.id, parameters=stock.parameters)
        self.assertFalse(lost_projections(graph, target.id))

    def test_fcad_roundtrip_preserves_modes_and_rejects_downgrade(self):
        graph, stock, source, datum, _, target = design()
        named, _ = project(graph, stock, source, point_name='mark')
        typed, _ = project(graph, stock, datum)
        graph.edit(target.id, parameters={'entities': [], 'links': [named, typed]})
        with TemporaryDirectory() as work:
            original, downgraded = (Path(work) / name for name in ('Window.fcad', 'Prior archive.fcad'))
            save_snapshot(original, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(original, include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(reopened, target.id))
            self.assertEqual(reopened.to_data(), graph.to_data())
            for actual, expected in zip(reopened.results[target.id].linked_points,
                                        (polar(5., .8, 4.), polar(5., 1.3, 8.)), strict=True):
                self.assert_point(actual, expected)
            with ZipFile(original) as reader, ZipFile(downgraded, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], CYLINDRICAL_OPENING_CLOSEST_ARCHIVE)
                        data = json.dumps({**manifest, 'version': CYLINDRICAL_OPENING_CLOSEST_ARCHIVE - 1})
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(downgraded)
