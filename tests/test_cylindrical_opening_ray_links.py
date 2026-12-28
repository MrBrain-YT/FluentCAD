"""Opening-aware directed point recipes round trip with strict topology and direction."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_cylindrical_opening_ray_projection
from UI.model.sketch_cylindrical_ray import CYLINDRICAL_OPENING_RAY_ARCHIVE
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection, reviewed_ray_support_replacement
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CYLINDRICAL_OPENING_RAY_RECIPE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_cylindrical_opening_point_links import design
from test_cylindrical_point_projection_links import face_index
import test_cylindrical_point_projection_panel as controls
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen


def project(graph, stock, source, **options):
    return make_cylindrical_opening_ray_projection(
        source.id, graph.results[source.id], stock.id, graph.results[stock.id],
        face_index(graph, stock, cad.GeomType.CYLINDER), graph.body_names[stock.id], **options)


def sector_stock(name, u0, u1):
    stock = cad.Solid.make_cylinder(5., 10., angle=math.degrees(2.5))
    cutter = cad.Solid.make_cylinder(8., 6., angle=math.degrees(u1 - u0))
    cutter = cutter.moved(cad.Pos(0., 0., 2.) * cad.Rot(0., 0., math.degrees(u0)))
    return frozen(name, stock.cut(cutter))


class CylindricalOpeningRayLinkTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-7)

    def test_fcad_named_vector_and_typed_live_axis_rebuild_across_entry_exit_and_miss(self):
        graph, stock, named, datum, _, receiver = design()
        yaw = 1.3
        vector = -polar(1., yaw, 0.)
        axis = Feature.create('Across opening', 'datum_axis', axis_definition(*vector))
        graph = graph.inserting(len(graph.features) - 1, [axis])
        p = polar(7., yaw, 4.)
        graph.edit(named.id, parameters={'points': {'mark': [p.X, p.Y]}, 'entities': []})
        axis_ref = make_projection_direction(axis.id, 'axis')
        named_link, named_foot = project(graph, stock, named, vector=tuple(vector), point_name='mark')
        axis_link, axis_foot = project(graph, stock, datum, vector=PlanarPointConstructionDirection(axis_ref, graph.results))
        self.assertEqual(named_link['direction_mode'],
                         CYLINDRICAL_OPENING_RAY_RECIPE.mode(trimmed=False, named=True, axis=False))
        self.assertEqual(axis_link['direction_mode'],
                         CYLINDRICAL_OPENING_RAY_RECIPE.mode(trimmed=False, named=False, axis=True))
        self.assert_point(named_foot.points[0], polar(5., yaw + math.pi, 4.))
        self.assert_point(axis_foot.points[0], polar(5., yaw + math.pi, 7.9))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [named_link, axis_link]})
        self.assertIn(axis.id, feature_dependencies(graph.feature_step(receiver.id)))
        graph.edit(datum.id, parameters=point_params(*polar(7., yaw, 8.)))
        self.assert_point(graph.results[receiver.id].linked_points[1], polar(5., yaw, 8.))
        graph.edit(axis.id, parameters=axis_definition(*(-vector)))
        (row,) = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, axis_link['id'])
        self.assert_point(graph.results[receiver.id].linked_points[1], polar(5., yaw, 8.))
        graph.edit(axis.id, parameters=axis_definition(*vector))
        self.assertFalse(lost_projections(graph, receiver.id))
        with TemporaryDirectory() as folder:
            path, old = (Path(folder) / name for name in ('Window rays.fcad', 'Wrong revision.fcad'))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assert_point(loaded.results[receiver.id].linked_points[1], polar(5., yaw, 8.))
            with ZipFile(path) as src, ZipFile(old, 'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], CYLINDRICAL_OPENING_RAY_ARCHIVE)
                        data = json.dumps({**manifest, 'version': CYLINDRICAL_OPENING_RAY_ARCHIVE - 1})
                    dst.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_lost_sector_ray_accepts_only_certified_sector_support_and_locks_source_and_vector(self):
        graph, full, _, datum, _, receiver = design()
        original = sector_stock('Original window sector', .8, 1.8)
        alternate = sector_stock('Alternate window sector', 1.5, 2.2)
        plain = frozen('Plain cylinder sector', cad.Solid.make_cylinder(5., 10., angle=math.degrees(2.5)))
        graph = graph.inserting(len(graph.features) - 1, [original, alternate, plain])
        yaw, vector = 1.3, -polar(1., 1.3, 0.)
        graph.edit(datum.id, parameters=point_params(*polar(7., yaw, 9.)))
        link, geometry = project(graph, original, datum, sector=True, vector=tuple(vector))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*polar(7., yaw, 5.)))
        (row,) = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertFalse(row.can_relink, 'A ray miss does not lose the original support.')
        self.assert_point(graph.results[receiver.id].linked_points[0], geometry.points[0])
        graph.edit(original.id, parameters=plain.parameters)
        (lost_support,) = lost_projections(graph, receiver.id)
        self.assertTrue(lost_support.can_relink, 'Removing the reviewed opening loses the original support.')
        for rejected, reason in ((full, 'sector trim'), (plain, 'rectangular UV opening')):
            with self.subTest(rejected=rejected.name), self.assertRaisesRegex(SurfaceProjectionReferenceLost, reason):
                reviewed_ray_support_replacement(graph, receiver.id, link['id'], rejected.id,
                                                  face_index(graph, rejected, cad.GeomType.CYLINDER))
        replacement, proof = reviewed_ray_support_replacement(
            graph, receiver.id, link['id'], alternate.id, face_index(graph, alternate, cad.GeomType.CYLINDER))
        self.assertEqual((replacement['source_id'], replacement['vector'], replacement['direction_mode']),
                         (link['source_id'], link['vector'], link['direction_mode']))
        self.assert_point(proof.points[0], polar(5., yaw, 5.))
        updated = relink_lost_projection(graph, receiver.id, link['id'], replacement, proof)
        self.assertFalse(lost_projections(updated, receiver.id))

    def test_russian_panel_axis_preview_hits_exit_apply_undo_and_reverse_refuses(self):
        graph, stock, _, datum, _, receiver = design()
        direction = -polar(1., 1.3, 0.)
        axis = Feature.create('Направление через вырез', 'datum_axis', axis_definition(*direction))
        graph = graph.inserting(len(graph.features) - 1, [axis])
        before = graph.to_data()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, stock.id,
                                                 face_index(graph, stock, cad.GeomType.CYLINDER))
        driver = panel.direction
        driver.mode.setCurrentIndex(driver.mode.findData('axis'))
        ref = make_projection_direction(axis.id, 'axis')
        driver.axis_choice.setCurrentIndex(driver.axis_choice.findData(ref))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Точка вдоль луча на цилиндре с вырезом', panel.message.text())
        self.assert_point(cad.Vector(panel.session.review[3]), polar(5., 1.3 + math.pi, 7.9))
        driver.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает', panel.message.text())
        driver.axis_reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (installed,) = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(installed['direction_reference'], ref)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
