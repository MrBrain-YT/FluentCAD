"""Russian authored, repaired and physically selected point projections on a two-window cone."""
import math
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_conical_opening_point import CONICAL_TWO_OPENING_DATUM_CLOSEST, CONICAL_TWO_OPENING_NAMED_CLOSEST
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CONICAL_TWO_OPENING_RAY_RECIPE
from test_conical_two_opening_links import FORWARD, U, design, shot, two_window_frustum
from test_cylindrical_point_projection_links import face_index
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_zz_sweep_native_guides import frozen
import test_cylindrical_point_projection_panel as controls
import test_native_point_surface_face_pick as native


class ConicalTwoOpeningPanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-expected).length,2.e-7)

    def test_two_window_axis_review_near_far_and_miss_without_changing_chosen_mode(self):
        for height, hit_on_far_side in ((3.5, True), (5., None), (6.5,False)):
            with self.subTest(height=height):
                graph, stock, _, datum, axis, _, receiver = design()
                u = math.radians(47.)
                graph.edit(datum.id, parameters=point_params(*polar(14.,u,height)))
                face = face_index(graph,stock,cad.GeomType.CONE)
                before = graph.to_data()
                owner, manager = self.shell(graph,receiver)
                self.assertTrue(owner.start_sketch_surface_projection())
                panel = owner.sketch_modifier_panel
                self.choose(panel,datum.id,DATUM_PICK_ITEM,stock.id,face)
                self.assertEqual(panel.session.review[1]['direction_mode'], CONICAL_TWO_OPENING_DATUM_CLOSEST)
                self.assertIn('с двумя прямоугольными вырезами', panel.face.currentText())
                self.assertIn('Ближайшая точка на конусе с двумя вырезами:',panel.message.text())
                driver = panel.direction
                driver.mode.setCurrentIndex(driver.mode.findData('axis'))
                ref = make_projection_direction(axis.id,'axis')
                driver.axis_choice.setCurrentIndex(driver.axis_choice.findData(ref))
                if hit_on_far_side is None:
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.assertIn('Луч не пересекает',panel.message.text())
                    self.assertIsNone(panel.session.review)
                    self.assertFalse(panel.session.markers)
                    self.assertEqual(manager.history_edit_graph.to_data(),before)
                    QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
                    continue
                self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
                self.assertIn('Точка вдоль луча на конусе с двумя вырезами:',panel.message.text())
                direction_mode = CONICAL_TWO_OPENING_RAY_RECIPE.mode(trimmed=False,named=False,axis=True)
                self.assertEqual(panel.session.review[1]['direction_mode'],direction_mode)
                origin = polar(14.,u,height)
                d = 14.*math.cos(u-U)+(1. if hit_on_far_side else -1.)*math.sqrt(
                    (8.+height/4.)**2 - (14.*math.sin(u-U))**2)
                expected = origin+FORWARD*d
                self.assert_point(panel.session.review[3],expected)
                QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
                installed = manager.history_edit_graph
                (link,) = installed.feature_step(receiver.id).parameters['links']
                self.assertEqual((link['direction_mode'],link['direction_reference']),(direction_mode,ref))
                self.assert_point(installed.results[receiver.id].linked_points[0],expected)
                self.assertTrue(manager._restore_constraint_change())
                self.assertEqual(manager.history_edit_graph.to_data(),before)
                QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)

    def test_sector_repair_excludes_one_window_and_full_and_keeps_source_locked(self):
        graph, stock, _, datum, _, _, receiver = design(sector=275.)
        one = frozen('One window sector',two_window_frustum(sector=275.,second=False))
        good = frozen('Another two window sector',two_window_frustum(sector=275.,opposite_start=235.))
        periodic = frozen('Periodic two window side',two_window_frustum())
        graph = graph.inserting(len(graph.features)-1,[one,good,periodic])
        record, proof = shot(graph,stock,datum,vector=tuple(FORWARD),sector=True)
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        graph.edit(datum.id,parameters=point_params(*polar(14.,U,5.)))
        self.assertFalse(lost_projections(graph,receiver.id)[0].can_relink)
        graph.edit(stock.id,parameters=one.parameters)
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        before = graph.to_data()
        owner, manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=record['id']))
        panel = owner.sketch_modifier_panel
        for rejected in (one,periodic,stock):
            self.assertEqual(panel.target.findData(rejected.id),-1)
        self.assertIsNone(panel.direction)
        self.assertFalse(panel.source.isEnabled())
        self.assert_point(panel.session.last_point,proof.points[0])
        self.choose(panel,datum.id,DATUM_PICK_ITEM,good.id,face_index(graph,good,cad.GeomType.CONE))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed,receiver.id))
        (saved,) = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual({key:saved[key] for key in ('id','source_id','direction_mode','vector')},
                         {key:record[key] for key in ('id','source_id','direction_mode','vector')})
        self.assert_point(installed.results[receiver.id].linked_points[0],polar(9.25,U+math.pi,5.))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)


class NativeConicalTwoOpeningPickTest(TestCase):
    setup_native_window = native.NativePointSurfaceFacePickTest.setup_native_window
    cleanup_sketch = native.NativePointSurfaceFacePickTest.cleanup_sketch
    arm = native.NativePointSurfaceFacePickTest.arm
    click_world = native.NativePointSurfaceFacePickTest.click_world

    def test_actual_side_pick_resolves_two_window_recipe_and_cancel_is_inert(self):
        self.setup_native_window()
        graph,stock,named,_,_,_,receiver = design()
        # Sit outside the aperture with the named source just inside its
        # nearest boundary. The clicked target is still the actual conical
        # face, not the source point or the inferred nearest point.
        p = polar(12.,math.radians(31.),4.5)
        graph.edit(named.input_id,parameters={'origin':[0.,0.,p.Z]})
        graph.edit(named.id,parameters={'points':{'mark':[p.X,p.Y]},'entities':[]})
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.view.edit_project_sketch(receiver)
        face=face_index(graph,stock,cad.GeomType.CONE)
        view_angle=-.72
        self.plotter.camera_position=[tuple(polar(42.,view_angle,5.)),(0.,0.,5.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=12.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        before=self.manager.history_edit_graph.to_data()
        with patch.object(self.view.panel_inputs,'getItem',
                          side_effect=lambda _parent,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.view.start_sketch_surface_projection())
        self.panel,self.session=self.view.sketch_modifier_panel,self.manager.sketch_modifier
        self.panel.source.setCurrentIndex(self.panel.source.findData(named.id))
        self.panel.point.setCurrentIndex(self.panel.point.findData('mark'))
        self.arm(stock)
        self.click_world(tuple(polar(9.25,view_angle,5.)))
        self.assertEqual(self.panel.face.currentData(),face)
        self.assertEqual(self.session.review[1]['direction_mode'],CONICAL_TWO_OPENING_NAMED_CLOSEST)
        self.assertIn((stock.id,face),self.session.face_outline.outlines)
        self.assertTrue(self.panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(self.panel.done_button,QtCore.Qt.LeftButton)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertFalse(self.session.markers)
