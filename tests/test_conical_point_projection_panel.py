"""Conical point review in the existing Russian Project to Surface command."""
import math
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, planar_supports, point_projection_supports
from UI.model.sketch_rational_ray_recipes import CONICAL_RAY_RECIPE
from UI.model.feature_graph import Feature
from UI.model.sketch_conical_point_projection import CONICAL_DATUM_POINT_CLOSEST, CONICAL_NAMED_POINT_CLOSEST
from UI.model.sketch_lost_projections import lost_projections
from test_conical_point_projection_links import design, project
from test_cylindrical_point_projection_links import face_index
import test_cylindrical_point_projection_panel as panel_fixture
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen


class ConicalPointPanelTest(TestCase):
    def shell(self, graph, receiver):
        return panel_fixture.CylindricalPointPanelTest.shell(self, graph, receiver)

    def choose(self, panel, source, point, target, face):
        return panel_fixture.CylindricalPointPanelTest.choose(self, panel, source, point, target, face)

    def test_selects_certified_cone_and_russian_review_uses_true_named_point(self):
        graph, cone, face, cylinder, cyl_index, sketch, datum, _, receiver = design()
        apex = frozen('Untruncated cone', cad.Solid.make_cone(4., 0., 8.))
        graph = graph.inserting(len(graph.features) - 1, [apex])
        apex_face = face_index(graph, apex, cad.GeomType.CONE)
        self.assertIn(face, point_projection_supports(graph, receiver.id)[cone.id][1])
        self.assertNotIn(apex_face, point_projection_supports(graph, receiver.id)[apex.id][1])
        self.assertNotIn(face, planar_supports(graph, receiver.id)[cone.id][1])
        baseline = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, cone.id, face)
        self.assertIn('Боковая грань конуса', panel.face.currentText())
        self.assertEqual(session.review[1]['direction_mode'], CONICAL_DATUM_POINT_CLOSEST)
        self.assertIn('Ближайшая точка на конусе: X 4.000, Y 0.000, Z 0.000', panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает сохранённую часть боковой грани', panel.message.text())
        self.assertFalse(session.markers)
        # Aim through the retained azimuth interval at a point on the sloped side.
        radius = 4. + (5.4 - 4.) * 2. / 6.
        expected = cad.Vector(radius * math.cos(math.pi / 12.), radius * math.sin(math.pi / 12.), 2.)
        for field, value in zip(panel.direction.components.values(), expected - cad.Vector(8., -3., -2.), strict=True):
            field.setText(str(value))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], CONICAL_RAY_RECIPE.mode(trimmed=True, named=False, axis=False))
        self.assertLess((cad.Vector(session.review[3]) - expected).length, 2.e-7)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.choose(panel, datum.id, DATUM_PICK_ITEM, cylinder.id, cyl_index)
        self.assertIn('Ближайшая точка на цилиндре', panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)

        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, sketch.id, 'mark', cone.id, face)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1]['direction_mode'], CONICAL_NAMED_POINT_CLOSEST)
        xyz = session.review[-1]
        self.assertLess((cad.Vector(xyz) - polar(5.4, math.atan2(4., 7.), 6.)).length, 2.e-7)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertEqual(tuple(installed.results[receiver.id].linked_points[0]), xyz)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_conical_relink_excludes_cylinder_and_rolls_back_in_one_undo(self):
        graph, cone, face, cylinder, _, sketch, datum, spare, receiver = design()
        link, _ = project(graph, datum, cone, face)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(-8., -8., 4.))
        baseline = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.assertEqual(panel.target.findData(cylinder.id), -1)
        self.assertEqual(panel.source.findData(sketch.id), -1)
        self.assertEqual(panel.face.count(), 2)
        self.assertIsNone(panel.direction)
        self.assertFalse(panel.keep_link.isEnabled())
        self.assertIsNotNone(session.last_point)
        self.choose(panel, datum.id, DATUM_PICK_ITEM, cone.id, face)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('неоднозначна', panel.message.text())
        self.choose(panel, spare.id, DATUM_PICK_ITEM, cone.id, face)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(len(session.markers), 4)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed, receiver.id))
        replacement, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual((replacement['id'], replacement['source_id'], replacement['direction_mode']),
                         (link['id'], spare.id, CONICAL_DATUM_POINT_CLOSEST))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
