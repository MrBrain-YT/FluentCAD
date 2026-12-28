"""Closest Point UI for the native cylindrical rectangular opening family."""
from unittest import TestCase

from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.sketch_cylindrical_opening_point import CYLINDRICAL_OPENING_DATUM_CLOSEST, CYLINDRICAL_OPENING_NAMED_CLOSEST
from UI.model.sketch_lost_projections import lost_projections
from test_cylindrical_opening_point_links import design, project
from test_cylindrical_point_projection_links import face_index
from test_cylindrical_point_projection_panel import CylindricalPointPanelTest
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen
import build123d as cad


class CylindricalOpeningPanelTest(TestCase):
    shell = CylindricalPointPanelTest.shell
    choose = CylindricalPointPanelTest.choose

    def test_russian_preview_cancel_and_apply_keep_exact_window_rim(self):
        graph, stock, named, datum, _, receiver = design()
        index = face_index(graph, stock, cad.GeomType.CYLINDER)
        before = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertIn('с прямоугольным вырезом', panel.face.currentText())
        self.assertIn('Ближайшая точка на цилиндре с вырезом:', panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], CYLINDRICAL_OPENING_DATUM_CLOSEST)
        self.assertTrue(session.markers)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        mode = panel.direction.mode
        mode.setCurrentIndex(mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч вдоль оси цилиндра', panel.message.text())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(session.markers)

        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, named.id, 'mark', stock.id, index)
        self.assertEqual(session.review[1]['direction_mode'], CYLINDRICAL_OPENING_NAMED_CLOSEST)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (point,) = manager.history_edit_graph.results[receiver.id].linked_points
        self.assertLess((point - polar(5., .8, 4.)).length, 2.e-7)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_repair_picker_filters_unpierced_target_and_keeps_original_link_id(self):
        graph, stock, _, datum, _, receiver = design()
        index = face_index(graph, stock, cad.GeomType.CYLINDER)
        unpierced = frozen('Unpierced alternative', cad.Solid.make_cylinder(5., 10.))
        spare = Feature.create('Replacement point', 'datum_point', point_params(*polar(7., 1.3, 2.08)))
        graph = graph.inserting(len(graph.features) - 1, [unpierced, spare])
        link, _ = project(graph, stock, datum)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(*polar(7., 1.3, 5.)))
        before = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.assertEqual(panel.target.findData(unpierced.id), -1)
        self.assertIsNotNone(session.last_point)
        self.choose(panel, datum.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('равноудалены', panel.message.text())
        self.choose(panel, spare.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed, receiver.id))
        (new,) = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual((new['id'], new['source_id']), (link['id'], spare.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
