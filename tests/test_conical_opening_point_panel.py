"""Russian point review and native pointer selection for conical window supports."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.sketch_conical_opening_point import CONICAL_OPENING_DATUM_CLOSEST, CONICAL_OPENING_NAMED_CLOSEST
from UI.model.sketch_lost_projections import lost_projections
from test_conical_opening_point_links import COS, SLOPE, design, generator_foot, project
from test_cylindrical_point_projection_links import face_index
from test_sketch_conical_point_projection import offset_on_meridian
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen
import test_cylindrical_point_projection_panel as fixtures
import test_native_point_surface_face_pick as native


class ConicalOpeningPointPanelTest(TestCase):
    shell = fixtures.CylindricalPointPanelTest.shell
    choose = fixtures.CylindricalPointPanelTest.choose

    def test_russian_named_and_datum_closest_review_never_substitutes_for_a_missed_ray(self):
        graph, stock, named, datum, _, receiver = design()
        side = face_index(graph, stock, cad.GeomType.CONE)
        before = graph.to_data()
        owner, manager = self.shell(graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, datum.id, DATUM_PICK_ITEM, stock.id, side)
        self.assertEqual(session.review[1]['direction_mode'], CONICAL_OPENING_DATUM_CLOSEST)
        self.assertIn('Боковая грань конуса с прямоугольным вырезом', panel.face.currentText())
        self.assertIn('Ближайшая точка на конусе с вырезом:', panel.message.text())
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        mode = panel.direction.mode
        mode.setCurrentIndex(mode.findData('vector'))
        for field, value in zip(panel.direction.components.values(), (1., 2., 0.), strict=True):
            field.setText(str(value))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает', panel.message.text())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.choose(panel, named.id, 'mark', stock.id, side)
        self.assertEqual(session.review[1]['direction_mode'], CONICAL_OPENING_NAMED_CLOSEST)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (point,) = manager.history_edit_graph.results[receiver.id].linked_points
        self.assertLess((point - generator_foot(offset_on_meridian(.84,4./COS,SLOPE,1.3), .8)).length, 2.e-7)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_relink_filters_unholed_cone_and_planar_cap_and_refuses_tie_before_apply(self):
        graph, stock, named, datum, _, receiver = design()
        side = face_index(graph, stock, cad.GeomType.CONE)
        spare = Feature.create('Replacement datum','datum_point',point_params(
            *offset_on_meridian(1.3,2.1/COS,SLOPE,.25)))
        uncut = frozen('Unpierced cone', cad.Solid.make_cone(4.,7.,10.))
        cylinder = frozen('Cylinder', cad.Solid.make_cylinder(4.,10.))
        graph = graph.inserting(len(graph.features)-1,[spare,uncut,cylinder])
        link, proof = project(graph,stock,datum)
        graph.edit(receiver.id,parameters={'entities': [],'links':[link]})
        graph.edit(datum.id,parameters=point_params(*offset_on_meridian(1.3,5./COS,SLOPE,.25)))
        before = graph.to_data()
        owner, manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.assertEqual(panel.target.findData(uncut.id), -1)
        self.assertEqual(panel.target.findData(cylinder.id), -1)
        self.assertEqual(panel.source.findData(named.id), -1)
        self.assertIsNone(panel.direction)
        self.assertEqual(tuple(session.last_point), tuple(proof.points[0]))
        self.choose(panel,datum.id,DATUM_PICK_ITEM,stock.id,side)
        self.assertEqual(panel.face.count(), 2)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('равноудалены', panel.message.text())
        self.choose(panel,spare.id,DATUM_PICK_ITEM,stock.id,side)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed,receiver.id))
        (updated,) = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual((updated['id'],updated['source_id'],updated['direction_mode']),
                         (link['id'],spare.id,CONICAL_OPENING_DATUM_CLOSEST))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)


class NativeConicalOpeningSidePickTest(TestCase):
    setup_native_window = native.NativePointSurfaceFacePickTest.setup_native_window
    cleanup_sketch = native.NativePointSurfaceFacePickTest.cleanup_sketch
    arm = native.NativePointSurfaceFacePickTest.arm
    click_world = native.NativePointSurfaceFacePickTest.click_world

    def test_physical_click_hits_retained_cone_side_not_a_cap_then_undo(self):
        self.setup_native_window()
        graph, stock, named, _, _, receiver = design()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.view.edit_project_sketch(receiver)
        face = face_index(graph, stock, cad.GeomType.CONE)
        point = polar(5.5,-.65,5.)
        camera = polar(36.,-.65,5.)
        self.plotter.camera_position = [tuple(camera),(0.,0.,5.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        before = self.manager.history_edit_graph.to_data()
        with patch.object(self.view.panel_inputs,'getItem',
                          side_effect=lambda _parent,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.view.start_sketch_surface_projection())
        self.panel, self.session = self.view.sketch_modifier_panel,self.manager.sketch_modifier
        self.panel.source.setCurrentIndex(self.panel.source.findData(named.id))
        self.panel.point.setCurrentIndex(self.panel.point.findData('mark'))
        self.arm(stock)
        self.click_world(tuple(point))
        self.assertEqual(self.panel.face.currentData(), face)
        self.assertEqual(self.session.review[1]['direction_mode'], CONICAL_OPENING_NAMED_CLOSEST)
        self.assertIn((stock.id,face), self.session.face_outline.outlines)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(self.panel.apply_button, QtCore.Qt.LeftButton)
        actual, = self.manager.history_edit_graph.results[receiver.id].linked_points
        self.assertLess((actual-generator_foot(offset_on_meridian(.84,4./COS,SLOPE,1.3),.8)).length, 2.e-7)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
