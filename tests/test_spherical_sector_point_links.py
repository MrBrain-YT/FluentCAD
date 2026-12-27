"""Typed spherical-sector point dependencies and exact archive recovery."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_spherical_point_projection, make_spherical_sector_point_projection,
    rebuild_surface_projection, same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_round_point_recipe import (
    SPHERICAL_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE, SPHERICAL_SECTOR_POINT_RECIPE,
)
from UI.model.sketch_spherical_point_projection import SPHERICAL_DATUM_POINT_CLOSEST, SPHERICAL_POINT_ARCHIVE
from UI.model.sketch_spherical_sector_point import (
    SPHERICAL_SECTOR_DATUM_POINT_CLOSEST, SPHERICAL_SECTOR_NAMED_POINT_CLOSEST, SPHERICAL_SECTOR_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_point_projection_links import design as point_design
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_zz_sweep_native_guides import frozen


def design():
    graph, stock, named, datum, receiver, _ = point_design()
    sector = frozen('Two meridians', cad.Solid.make_sphere(13., cad.Plane.XY, -90., 90., 240.))
    complete = frozen('Periodic sphere', cad.Solid.make_sphere(13., cad.Plane((40., 0., 0.))))
    cap = frozen('Restricted latitude', cad.Solid.make_sphere(13., cad.Plane((0., 35., 0.)), -25., 90., 150.))
    spare = Feature.create('Alternative construction point', 'datum_point',
                           point_params(*geographic(cad.Plane.XY, 18., 330., 25.)))
    graph = graph.inserting(len(graph.features) - 1, [sector, complete, cap, spare])
    graph.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 270., 25.)))
    return graph, sector, complete, cap, named, datum, spare, receiver


def support(graph, solid):
    shape = graph.results[solid.id]
    i = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.SPHERE)
    return solid.id, shape, i, graph.body_names[solid.id]


def project(graph, source, target, constructor=make_spherical_sector_point_projection, **settings):
    return constructor(source.id, graph.results[source.id], *support(graph, target), **settings)


def expected(u, angle):
    foot_u = math.radians(u)
    src = geographic(cad.Plane.XY, 18., angle, 25.)
    radial = cad.Vector(math.cos(foot_u), math.sin(foot_u), 0.)
    native = (radial * src.dot(radial) + cad.Vector(0., 0., src.Z)).normalized()
    return native*13.


class SphericalSectorPointLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual) - cad.Vector(expect)).length, 2.e-8)

    def test_graph_preserves_modes_for_named_and_datum_points_and_rebuilds_live(self):
        graph, sector, complete, _, named, datum, spare, receiver = design()
        first, a = project(graph, named, sector, point_name='mark')
        second, b = project(graph, datum, sector)
        old, c = project(graph, spare, complete, make_spherical_point_projection)
        self.assertEqual((first['kind'], first['direction_mode']), ('sketch_point', SPHERICAL_SECTOR_NAMED_POINT_CLOSEST))
        self.assertEqual((second['kind'], second['direction_mode']), ('datum_point', SPHERICAL_SECTOR_DATUM_POINT_CLOSEST))
        self.assertEqual(old['direction_mode'], SPHERICAL_DATUM_POINT_CLOSEST)
        for link, geom in ((first, a), (second, b), (old, c)):
            self.assertEqual(link['target_face']['version'], 3)
            self.assertFalse(geom.edges)
        self.assert_point(a.points[0], cad.Vector(7., 4., 7.).normalized()*13.)
        self.assert_point(b.points[0], expected(240., 270.))
        with self.assertRaisesRegex(ValueError, 'stable spherical sector'):
            validate_surface_projection({**first, 'direction_mode': SPHERICAL_SECTOR_DATUM_POINT_CLOSEST})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'complete spherical face'):
            project(graph, datum, sector, make_spherical_point_projection)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'two native meridians'):
            project(graph, datum, complete)
        self.assertFalse(same_surface_projection(second, {**second, 'direction_mode': SPHERICAL_DATUM_POINT_CLOSEST}))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [first, second, old]})
        self.assertTrue({named.id, datum.id, sector.id, complete.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 330., 25.)))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[1], expected(0., 330.))
        self.assert_point(graph.results[receiver.id].linked_points[2], c.points[0])

    def test_excluded_wedge_tie_keeps_last_point_and_explicit_repair_cannot_change_family(self):
        graph, sector, complete, _, _, datum, spare, receiver = design()
        link, preview = project(graph, datum, sector)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 300., 25.)))
        issue, = lost_projections(graph, receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertIn('ambiguous on the selected spherical sector', issue.issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], preview.points[0])
        wrong, geom = project(graph, spare, complete, make_spherical_point_projection, link_id=link['id'])
        tampered = {**link, 'target_face': wrong['target_face']}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'two native meridians'):
            rebuild_surface_projection(tampered, graph.results[datum.id], graph.results[complete.id],
                                       graph.body_names[complete.id])
        with self.assertRaisesRegex(ValueError, 'original surface projection direction and mode'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geom)
        replacement, geom = project(graph, spare, sector, link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, geom)
        self.assert_point_in_history(fixed, receiver, expected(0., 330.))
        self.assertTrue(lost_projections(graph, receiver.id))
        graph.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 330., 25.)))
        self.assert_point_in_history(graph, receiver, expected(0., 330.))

    def assert_point_in_history(self, graph, receiver, point):
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], point)

    def test_exact_v771_reload_restores_both_families_and_rejects_a_downgrade(self):
        graph, sector, complete, _, _, datum, spare, receiver = design()
        link, preview = project(graph, datum, sector)
        legacy, older = project(graph, spare, complete, make_spherical_point_projection)
        with TemporaryDirectory() as folder:
            original, exact, downgraded = (Path(folder) / name for name in ('Periodic.fcad', 'Mixed.fcad', 'Wrong.fcad'))
            graph.edit(receiver.id, parameters={'entities': [], 'links': [legacy]})
            save_snapshot(original, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(original) as reader:
                self.assertEqual(json.loads(reader.read('manifest.json'))['version'], SPHERICAL_POINT_ARCHIVE)
            graph.edit(receiver.id, parameters={'entities': [], 'links': [link, legacy]})
            graph.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 300., 25.)))
            save_snapshot(exact, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(exact, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertIn('ambiguous', lost_projections(opened, receiver.id)[0].issue)
            self.assert_point(opened.results[receiver.id].linked_points[0], preview.points[0])
            self.assert_point(opened.results[receiver.id].linked_points[1], older.points[0])
            opened.edit(datum.id, parameters=point_params(*geographic(cad.Plane.XY, 18., 330., 25.)))
            self.assert_point_in_history(opened, receiver, expected(0., 330.))
            with ZipFile(exact) as reader, ZipFile(downgraded, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], SPHERICAL_SECTOR_POINT_ARCHIVE)
                        manifest['version'] = SPHERICAL_SECTOR_POINT_ARCHIVE - 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(downgraded)

    def test_same_geometry_enum_does_not_make_full_sphere_and_sector_interchangeable(self):
        graph, sector, complete, cap, _, _, _, receiver = design()
        for recipe, matches in ((None, (sector, complete, cap)),
                                (SPHERICAL_POINT_RECIPE, (complete,)),
                                (SPHERICAL_SECTOR_POINT_RECIPE, (sector,)),
                                (SPHERICAL_POLAR_PATCH_POINT_RECIPE, (cap,))):
            found = point_projection_supports(graph, receiver.id, kinds=('SPHERE',), round_recipe=recipe)
            self.assertEqual(set(found), {item.id for item in matches})
            for item in matches:
                self.assertEqual(found[item.id][1], (support(graph, item)[2],))

    def test_russian_panel_reviews_sector_not_periodic_sphere_and_rejects_vector(self):
        graph, sector, _, _, _, datum, _, receiver = design()
        baseline = graph.to_data()
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, datum, DATUM_PICK_ITEM, sector, support(graph, sector)[2])
        self.assertIn('Грань сферического сектора', panel.face.currentText())
        self.assertIn('Ближайшая точка на сферическом секторе', panel.message.text())
        self.assert_point(panel.session.review[3], expected(240., 270.))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        link, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], SPHERICAL_SECTOR_DATUM_POINT_CLOSEST)
        self.assert_point_in_history(installed, receiver, expected(240., 270.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
