"""Russian ray controls keep native conical window trim and explicit locked repair."""
import math
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CONICAL_OPENING_RAY_RECIPE
from test_conical_opening_point_links import design
from test_conical_opening_ray_links import sector_stock, shoot
from test_cylindrical_point_projection_links import face_index
from test_sketch_cylindrical_point_projection import polar
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen
import test_cylindrical_point_projection_panel as controls


class ConicalOpeningRayPanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def assert_hit(self, actual, expected):
        self.assertLess((cad.Vector(actual)-expected).length, 2.e-7)

    def test_literal_and_live_axis_review_far_root_then_reverse_without_closest_snap(self):
        graph, stock, named, datum, _, receiver = design()
        u, z = 1.3, 5.
        direction = -polar(1.,u,0.)
        p = polar(9.,u,z)
        graph.edit(named.input_id,parameters={'origin':[0.,0.,z]})
        graph.edit(named.id,parameters={'entities':[],'points':{'mark':[p.X,p.Y]}})
        graph.edit(datum.id,parameters=point_params(*p))
        axis = Feature.create('Direction across the opening','datum_axis',axis_definition(*direction))
        graph = graph.inserting(len(graph.features)-1,[axis])
        baseline = graph.to_data()
        owner, manager = self.shell(graph,receiver)
        face = face_index(graph,stock,cad.GeomType.CONE)
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        self.choose(panel,named.id,'mark',stock.id,face)
        mode = panel.direction.mode
        mode.setCurrentIndex(mode.findData('vector'))
        for field,value in zip(panel.direction.components.values(),direction,strict=True):
            field.setText(str(value))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertEqual(panel.session.review[1]['direction_mode'],
                         CONICAL_OPENING_RAY_RECIPE.mode(trimmed=False,named=True,axis=False))
        self.assert_hit(panel.session.review[3],polar(5.5,u+math.pi,z))
        self.assertIn('Точка вдоль луча на конусе с вырезом:',panel.message.text())
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)

        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        self.choose(panel,datum.id,DATUM_PICK_ITEM,stock.id,face)
        driver = panel.direction
        driver.mode.setCurrentIndex(driver.mode.findData('axis'))
        reference = make_projection_direction(axis.id,'axis')
        driver.axis_choice.setCurrentIndex(driver.axis_choice.findData(reference))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assert_hit(panel.session.review[3],polar(5.5,u+math.pi,z))
        driver.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает',panel.message.text())
        self.assertIsNone(panel.session.review)
        driver.axis_reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        link, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_reference'],reference)
        self.assertEqual(link['direction_mode'],
                         CONICAL_OPENING_RAY_RECIPE.mode(trimmed=False,named=False,axis=True))
        self.assert_hit(installed.results[receiver.id].linked_points[0],polar(5.5,u+math.pi,z))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)

    def test_lost_sector_support_repair_keeps_original_source_and_direction(self):
        graph, periodic, _, datum, _, receiver = design()
        stock = sector_stock('Original sector',.8,1.8)
        good = sector_stock('Retaining sector',1.55,2.2)
        plain = frozen('Uncut sector',cad.Solid.make_cone(4.,7.,10.,angle=math.degrees(2.6)))
        graph = graph.inserting(len(graph.features)-1,[stock,good,plain])
        u = 1.3
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,9.)))
        seed, proof = shoot(graph,stock,datum,sector=True,vector=tuple(-polar(1.,u,0.)))
        graph.edit(receiver.id,parameters={'entities':[],'links':[seed]})
        graph.edit(datum.id,parameters=point_params(*polar(9.,u,5.)))
        row, = lost_projections(graph,receiver.id)
        self.assertFalse(row.can_relink)
        graph.edit(stock.id,parameters=plain.parameters)
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        before = graph.to_data()
        owner, manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=seed['id']))
        panel, session = owner.sketch_modifier_panel,manager.sketch_modifier
        self.assertEqual(panel.target.findData(periodic.id),-1)
        self.assertEqual(panel.target.findData(plain.id),-1)
        self.assertEqual(panel.target.findData(stock.id),-1)
        self.assertFalse(panel.source.isEnabled())
        self.assertIsNone(panel.direction)
        self.assert_hit(session.last_point,proof.points[0])
        self.choose(panel,datum.id,DATUM_PICK_ITEM,good.id,face_index(graph,good,cad.GeomType.CONE))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assert_hit(session.review[3],polar(5.5,u,5.))
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        installed = manager.history_edit_graph
        self.assertFalse(lost_projections(installed,receiver.id))
        stored, = installed.feature_step(receiver.id).parameters['links']
        self.assertEqual({key:stored[key] for key in ('id','source_id','vector','direction_mode')},
                         {key:seed[key] for key in ('id','source_id','vector','direction_mode')})
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
