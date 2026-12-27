"""Hosted Russian review for exact spherical point projection."""
import math
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, point_projection_supports
from UI.model.sketch_rational_ray_recipes import SPHERICAL_RAY_RECIPE
from UI.model.sketch_round_point_recipe import SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POINT_RECIPE
from UI.model.sketch_spherical_point_projection import SPHERICAL_DATUM_POINT_CLOSEST, SPHERICAL_NAMED_POINT_CLOSEST
from test_cylindrical_point_projection_links import face_index
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen
import test_cylindrical_point_projection_panel as panel_fixture
from test_spherical_point_projection_links import design


class SphericalPointPanelTest(TestCase):
    shell = panel_fixture.CylindricalPointPanelTest.shell
    choose = panel_fixture.CylindricalPointPanelTest.choose

    def test_periodic_recipe_excludes_native_patch_and_reviews_directed_and_closest_points(self):
        graph, sphere, band, sector, _, _, sketch, datum, _, receiver = design()
        index = face_index(graph, band, cad.GeomType.SPHERE)
        full = face_index(graph, sphere, cad.GeomType.SPHERE)
        supports = point_projection_supports(graph, receiver.id)
        self.assertIn(index, supports[band.id][1])
        self.assertIn(full, supports[sphere.id][1])
        patch_index = face_index(graph, sector, cad.GeomType.SPHERE)
        self.assertIn(patch_index, supports[sector.id][1])
        periodic = point_projection_supports(graph, receiver.id, kinds=('SPHERE',), round_recipe=SPHERICAL_POINT_RECIPE)
        patch_only = point_projection_supports(graph, receiver.id, kinds=('SPHERE',), round_recipe=SPHERICAL_PATCH_POINT_RECIPE)
        self.assertNotIn(sector.id, periodic)
        self.assertEqual(patch_only[sector.id][1], (patch_index,))
        baseline = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, band.id, index)
        self.assertIn('Сферическая грань', panel.face.currentText())
        self.assertEqual(session.review[1]['direction_mode'], SPHERICAL_DATUM_POINT_CLOSEST)
        self.assertIn('Ближайшая точка на сфере', panel.message.text())
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает сохранённую часть сферической грани', panel.message.text())
        self.assertFalse(session.markers)
        for field, value in zip(panel.direction.components.values(), ('2', '3', '2'), strict=True):
            field.setText(value)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], SPHERICAL_RAY_RECIPE.mode(trimmed=False, named=False, axis=False))
        self.assertLess((cad.Vector(session.review[3]) - cad.Vector(10., 0., 0.)).length, 2.e-8)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.choose(panel, sketch.id, 'mark', sphere.id, full)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1]['direction_mode'], SPHERICAL_NAMED_POINT_CLOSEST)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        point = session.review[-1]
        self.assertLess((cad.Vector(point) - cad.Vector(7., 4., 7.).normalized()*9.).length, 2.e-8)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(tuple(manager.history_edit_graph.results[receiver.id].linked_points[0]), point)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)


    def test_native_cap_review_distinguishes_analytic_skin_from_its_planar_cut(self):
        graph, _, _, _, _, _, _, datum, _, receiver = design()
        north = frozen('North cap', cad.Solid.make_sphere(13., cad.Plane.XY, 20., 90.))
        graph = graph.inserting(len(graph.features) - 1, [north])
        graph.edit(datum.id, parameters=point_params(0., 0., 3.))
        skin = face_index(graph, north, cad.GeomType.SPHERE)
        plane = face_index(graph, north, cad.GeomType.PLANE)
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, north.id, plane)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1]['planar_round_region'], 'disk')
        self.assertIn('Плоский диск', panel.face.currentText())
        self.assertIn('Ближайшая точка на диске', panel.message.text())
        self.assertAlmostEqual(session.review[-1][2], 13.*math.sin(math.radians(20.)))
        self.choose(panel, datum.id, DATUM_PICK_ITEM, north.id, skin)
        self.assertEqual(session.review[1]['direction_mode'], SPHERICAL_DATUM_POINT_CLOSEST)
        self.assertIn('Ближайшая точка на сфере: X 0.000, Y 0.000, Z 13.000', panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertFalse(manager.history_edit_graph.feature_step(receiver.id).parameters.get('links'))
