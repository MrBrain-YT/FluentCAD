"""Use the actual reviewed Point to Surface panel for a finite cylinder."""
from math import cos, pi, sin
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM, planar_supports, point_projection_supports
from UI.main.sketch_vertex_surface_session import VertexSurfaceSession
from UI.model.sketch_rational_ray_recipes import CYLINDRICAL_RAY_RECIPE
from UI.model.feature_graph import Feature
from UI.model.sketch_cylindrical_point_projection import (
    CYLINDRICAL_DATUM_POINT_CLOSEST, CYLINDRICAL_NAMED_POINT_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections
from test_cylindrical_point_projection_links import design, project
from test_sketch_planar_datum_projection import point_params
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


class CylindricalPointPanelTest(TestCase):
    def shell(self, graph, receiver):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        self.addCleanup(manager.stop_sketch_modifier)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail

        def choose(_parent, _title, _label, entries, *_):
            self.assertEqual(entries[1], 'Точка эскиза или конструкционная точка')
            return entries[1], True

        owner.panel_inputs = SimpleNamespace(getItem=choose)
        return owner, manager

    def choose(self, panel, source, point, target, face):
        for combo, value in ((panel.source, source), (panel.point, point), (panel.target, target), (panel.face, face)):
            index = combo.findData(value)
            self.assertGreater(index, 0)
            combo.setCurrentIndex(index)

    def test_russian_point_menu_checks_mode_preview_cancel_apply_and_one_undo(self):
        graph, stock, sketch, datum, receiver, index = design()
        baseline = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        tr = owner.shell_language.text
        self.assertIn(index, point_projection_supports(graph, receiver.id)[stock.id][1])
        self.assertNotIn(index, planar_supports(graph, receiver.id)[stock.id][1])
        # Curved closest-point projection is also supported for solid vertices.
        vertex_session = VertexSurfaceSession(manager, tr)
        self.assertIn(index, vertex_session.targets[stock.id][1])

        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertIn('Боковая грань цилиндра', panel.face.currentText())
        self.assertIn('Ближайшая точка на цилиндре: X 5.000, Y 0.000, Z 0.000', panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], CYLINDRICAL_DATUM_POINT_CLOSEST)
        self.assertEqual(len(session.markers), 3)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        direction = panel.direction
        for mode, message in (('vector', 'Луч вдоль оси цилиндра'),
                              ('axis', 'Выберите ранее созданное конструкционное направление')):
            with self.subTest(mode=mode):
                direction.mode.setCurrentIndex(direction.mode.findData(mode))
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)
                self.assertIn(message, panel.message.text())
                self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        direction.mode.setCurrentIndex(direction.mode.findData('vector'))
        expected = cad.Vector(5. * cos(pi / 12.), 5. * sin(pi / 12.), 2.)
        for field, value in zip(direction.components.values(), expected - cad.Vector(8., -3., -2.), strict=True):
            field.setText(str(value))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'], CYLINDRICAL_RAY_RECIPE.mode(trimmed=True, named=False, axis=False))
        self.assertLess((cad.Vector(session.review[3]) - expected).length, 2.e-8)
        direction.mode.setCurrentIndex(direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, sketch.id, 'mark', stock.id, index)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1]['direction_mode'], CYLINDRICAL_NAMED_POINT_CLOSEST)
        pos = session.review[-1]
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        linked = manager.history_edit_graph.results[receiver.id]
        point, = linked.linked_points
        self.assertEqual(tuple(point), pos)
        self.assertFalse(linked.linked_edges)
        self.assertFalse(session.markers)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_actual_lost_projection_route_filters_type_and_recovers_same_id(self):
        graph, stock, sketch, datum, receiver, index = design()
        spare = Feature.create('Replacement datum', 'datum_point', point_params(0., 9., 1.))
        tied = Feature.create('Ambiguous datum', 'datum_point', point_params(-8., -8., 4.))
        graph = graph.inserting(len(graph.features) - 1, [spare, tied])
        link, _ = project(graph, datum, stock, index)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(-8., -8., 7.))
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.assertIsNone(panel.direction)
        self.assertFalse(panel.keep_link.isEnabled())
        self.assertEqual(panel.source.findData(sketch.id), -1)
        self.assertEqual(panel.face.count(), 2)
        self.assertIsNotNone(session.last_point)
        self.choose(panel, tied.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('неоднозначна', panel.message.text())
        self.assertFalse(session.markers)
        self.choose(panel, spare.id, DATUM_PICK_ITEM, stock.id, index)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(len(session.markers), 4)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed, receiver.id))
        replacement, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual((replacement['id'], replacement['source_id'], replacement['direction_mode']),
                         (link['id'], spare.id, CYLINDRICAL_DATUM_POINT_CLOSEST))
        point, = installed.results[receiver.id].linked_points
        self.assertAlmostEqual(point.X, 0.)
        self.assertAlmostEqual(point.Y, 5.)
        self.assertAlmostEqual(point.Z, 1.)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
