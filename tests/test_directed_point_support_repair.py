"""Repair an unavailable directed support without changing its point, vector or family."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_lost_projections import (
    lost_projections,reviewed_ray_support_replacement,relink_lost_projection,
)
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
import test_cylindrical_point_projection_panel as controls
from test_axial_ray_links import design,face_index,project
from test_zz_sweep_native_guides import frozen


def fixture():
    graph,datum,receiver,full,cylinder,_,axis=design()
    alternate=frozen('Другой нативный сектор',cad.Solid.make_cylinder(6.,8.,angle=90.))
    graph=graph.inserting(len(graph.features)-1,[alternate])
    ref=make_projection_direction(axis.id,'axis')
    link,old=project(graph,datum,cylinder,vector=PlanarPointConstructionDirection(ref,graph.results))
    graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
    payload=graph.to_data()
    payload['features']=[row for row in payload['features'] if row['id']!=cylinder.id]
    pending=FeatureGraph.from_data(payload)
    return pending,datum,receiver,full,alternate,axis,link,old


class DirectedPointSupportRepairTest(TestCase):
    def test_replacement_preserves_source_axis_and_sector_family_then_replays_live(self):
        pending,datum,receiver,full,alternate,_,link,old=fixture()
        issue,=lost_projections(pending,receiver.id)
        self.assertTrue(issue.can_relink)
        self.assertFalse(issue.can_group_relink)
        self.assertLess((pending.results[receiver.id].linked_points[0]-old.points[0]).length,2.e-8)
        with self.assertRaisesRegex(ValueError,'reviewed periodic or sector trim'):
            reviewed_ray_support_replacement(pending,receiver.id,link['id'],full.id,face_index(pending,full,cad.GeomType.CYLINDER))
        replacement,witness=reviewed_ray_support_replacement(
            pending,receiver.id,link['id'],alternate.id,face_index(pending,alternate,cad.GeomType.CYLINDER))
        self.assertEqual(replacement['source_id'],datum.id)
        ref=link['direction_reference']
        self.assertEqual(replacement['direction_reference'],ref)
        before=pending.to_data()
        with self.assertRaisesRegex(ValueError,'original construction direction'):
            relink_lost_projection(pending,receiver.id,link['id'],
                                   {**replacement,'direction_reference':{**ref,'sense':-1}},witness)
        other=next(step for step in pending.features if step.kind=='datum_point' and step.id!=datum.id)
        with self.assertRaisesRegex(ValueError,'original ray source'):
            relink_lost_projection(pending,receiver.id,link['id'],{**replacement,'source_id':other.id},witness)
        final=relink_lost_projection(pending,receiver.id,link['id'],replacement,witness)
        self.assertFalse(lost_projections(final,receiver.id))
        self.assertAlmostEqual(final.results[receiver.id].linked_points[0].X,32.**.5,places=8)
        self.assertEqual(pending.to_data(),before)

    def test_russian_repair_locks_original_input_and_excludes_periodic_replacement(self):
        graph,datum,receiver,full,alternate,_,link,_=fixture()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel=owner.sketch_modifier_panel
        self.assertEqual(panel.source.currentData(),datum.id)
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertFalse(panel.pick_point.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertEqual(panel.target.findData(full.id),-1)
        panel.target.setCurrentIndex(panel.target.findData(alternate.id))
        panel.face.setCurrentIndex(panel.face.findData(face_index(graph,alternate,cad.GeomType.CYLINDER)))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertAlmostEqual(panel.session.review[3][0],32.**.5,places=8)
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'],link['id'])
        self.assertEqual(saved['source_id'],datum.id)
        self.assertEqual(saved['direction_reference'],link['direction_reference'])
        self.assertFalse(lost_projections(manager.history_edit_graph,receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
