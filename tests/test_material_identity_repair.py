"""Repair never guesses which changed fragment inherits a saved material."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.material_identity_repair_dialog import MaterialIdentityRepairDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.material_body_identity import (
    material_repair_visible, plan_material_identity_repair, prepare_reviewed_material_targets,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_material_identity_review import BRASS,STEEL
import test_physical_material as material_fixture


def fixture(*,both_changed=False,downstream=False):
    a=Feature.create('Stock','primitive',{'type':'box','dimensions':[20,10,8]})
    b=Feature.create('Original named body','primitive',{'type':'box','dimensions':[3,4,5],
                            'position':[40,0,0]},a.id)
    c=Feature.create('Stock cut','primitive',{'type':'box','dimensions':['kerf',14,14],
                            'position':['offset',0,0],'operation':'cut'},b.id)
    g=FeatureGraph([a,b,c],{'kerf':2.,'offset':0.})
    bodies=g.latest_solid.solids()
    selected,other,named=sorted(range(len(bodies)),key=lambda i:bodies[i].center().X)
    g=g.edit_body_material([named],{'name':'Copper','density_kg_m3':8930.})
    plan=prepare_reviewed_material_targets(g,(selected,other))
    reviewed=plan.graph.edit_body_material((selected,),STEEL).edit_body_material((other,),BRASS)
    step=reviewed.features[-1]
    names=reviewed.body_names[step.id]
    moving=None
    if downstream:
        moving=Feature.create('Later Move','move',{'body_targets':[names[other]],'translation':[0.,0.,10.]},step.id)
        reviewed=reviewed.inserting(len(reviewed.features),(moving,))
    reviewed.set_parameters({'kerf':4.,'offset':0. if both_changed else 1.})
    return reviewed,step,c,selected,other,named,moving


class MaterialIdentityRepairModelTest(unittest.TestCase):
    def test_exact_slot_is_locked_and_only_changed_slot_can_recover_material_and_dependency(self):
        graph,step,cut,left,right,named,move=fixture(downstream=True)
        self.assertIn(step.id,graph.blocked)
        self.assertIn(move.id,graph.blocked)
        self.assertTrue(material_repair_visible(graph,step.id))
        plan=plan_material_identity_repair(graph,step.id)
        self.assertEqual([(row.slot,row.retained_index,row.material) for row in plan.rows],
                         [(1,left,'Steel'),(2,None,'Brass')])
        self.assertEqual([body.index for body in plan.candidates],[right])
        for choices in ({},{2:left},{2:named},{1:left,2:right},{2:True}):
            with self.subTest(choices=choices),self.assertRaisesRegex(ValueError,'Choose an unnamed replacement'):
                plan.candidate_graph(choices)
        repaired=plan.candidate_graph({2:right})
        kept=repaired.feature_step(step.id)
        self.assertEqual((kept.id,kept.input_id,kept.name),(step.id,step.input_id,step.name))
        self.assertEqual(kept.parameters['witnesses'][0],step.parameters['witnesses'][0])
        self.assertNotEqual(kept.parameters['witnesses'][1],step.parameters['witnesses'][1])
        self.assertIs(repaired.results[step.id],graph.latest_solid)
        self.assertNotIn(move.id,repaired.blocked)
        self.assertIn(move.id,repaired.results)
        self.assertEqual(repaired.body_material(left),STEEL)
        self.assertEqual(repaired.body_material(right),BRASS)
        self.assertEqual(repaired.body_material(named)['name'],'Copper')
        self.assertAlmostEqual(repaired.latest_solid.solids()[right].center().Z,10.,places=7)
        self.assertIsNone(graph.body_material(right))
        self.assertIn(step.id,graph.blocked)
        with TemporaryDirectory() as loc:
            file=Path(loc,'material-repaired.fcad')
            save_snapshot(file,repaired.latest_solid,[],[],feature_graph=repaired)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.body_material(right),BRASS)
            self.assertEqual(loaded.feature_step(step.id),kept)
            self.assertNotIn(move.id,loaded.blocked)

    def test_stale_plan_and_double_assignment_cannot_silently_change_receiving_body(self):
        graph,step,_cut,left,right,_named,_=fixture(both_changed=True)
        plan=plan_material_identity_repair(graph,step.id)
        self.assertTrue(all(row.retained_index is None for row in plan.rows))
        with self.assertRaisesRegex(ValueError,'different body'):
            plan.candidate_graph({1:left,2:left})
        # Deliberately swap the two materials; the explicit slots, not the
        # nearest original centroid or ordinal position, decide the IDs.
        swapped=plan.candidate_graph({1:right,2:left})
        self.assertEqual(swapped.body_material(left),BRASS)
        self.assertEqual(swapped.body_material(right),STEEL)
        graph.set_parameters({'kerf':6.,'offset':0.})
        with self.assertRaisesRegex(ValueError,'model changed'):
            plan.candidate_graph({1:left,2:right})
        self.assertIn(step.id,graph.blocked)

    def test_an_unrelated_later_solid_state_cannot_repair_the_protected_recipe(self):
        graph,step,cut,left,right,named,_=fixture()
        later=Feature.create('Unrelated later stock','primitive',{'type':'box','dimensions':[1.,2.,3.],
                              'position':[80.,0.,0.]},cut.id)
        graph=graph.inserting(len(graph.features),[later])
        self.assertIn(step.id,graph.blocked)
        self.assertFalse(material_repair_visible(graph,step.id))
        with self.assertRaisesRegex(ValueError,'original solid state'):
            plan_material_identity_repair(graph,step.id)


class MaterialIdentityRepairViewportTest(unittest.TestCase):
    setUpClass=classmethod(material_fixture.PhysicalMaterialWorkflowTest.setUpClass.__func__)

    def owner(self,graph):
        plotter=pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(material_fixture.PhysicalMaterialWorkflowTest.release_widget,owner.window)
        owner.action_manager=manager
        owner.report_status=Mock()
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        manager.timeline_callback=lambda:owner.model_browser.refresh(manager)
        return owner,manager

    def test_timeline_editor_reviews_only_changed_slot_previews_and_cancels_then_one_undo(self):
        graph,step,_cut,left,right,named,_=fixture()
        owner,manager=self.owner(graph)
        self.assertTrue(owner.can_edit_feature(step))
        self.assertNotIn('material-identity-repair-preview',manager.plotter.actors)
        self.assertEqual(manager.graph_undo,[])
        before=graph.to_data()

        def run(dialog,apply):
            self.assertEqual(set(dialog.pickers),{2})
            combo=dialog.pickers[2]
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIsNone(combo.currentData())
            self.assertEqual(combo.findData(left),-1)
            self.assertEqual(combo.findData(named),-1)
            combo.setCurrentIndex(combo.findData(right))
            self.assertTrue(dialog.ok.isEnabled())
            actor=manager.plotter.actors['material-identity-repair-preview']
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertEqual(manager.parametric_graph.to_data(),before)
            if apply:
                dialog.ok.click()
            else:
                dialog.reject()
            return dialog.result()

        with patch.object(MaterialIdentityRepairDialog,'exec',lambda dialog:run(dialog,False)):
            self.assertFalse(owner.edit_feature_settings(step))
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertNotIn('material-identity-repair-preview',manager.plotter.actors)
        with patch.object(MaterialIdentityRepairDialog,'exec',lambda dialog:run(dialog,True)):
            self.assertTrue(owner.edit_feature_settings(step),owner.report_status.call_args_list)
        result=manager.parametric_graph
        self.assertEqual(result.body_material(left),STEEL)
        self.assertEqual(result.body_material(right),BRASS)
        self.assertFalse(owner.can_edit_feature(result.feature_step(step.id)))
        self.assertNotIn('material-identity-repair-preview',manager.plotter.actors)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertIn(step.id,manager.parametric_graph.blocked)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),result.to_data())

    def test_timeline_editor_prevents_apply_after_in_place_parameter_change(self):
        graph,step,_cut,left,right,_named,_=fixture()
        owner,manager=self.owner(graph)

        def stale(dialog):
            row=dialog.pickers[2]
            row.setCurrentIndex(row.findData(right))
            self.assertTrue(dialog.ok.isEnabled())
            graph.set_parameters({'kerf':8.,'offset':3.})
            dialog.ok.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('model changed',dialog.error.text())
            dialog.reject()
            return QtWidgets.QDialog.Rejected

        with patch.object(MaterialIdentityRepairDialog,'exec',stale):
            self.assertFalse(owner.edit_feature_settings(step))
        self.assertFalse(manager.graph_undo)
        self.assertIsNone(manager.parametric_graph.body_material(right))
        self.assertNotIn('material-identity-repair-preview',manager.plotter.actors)
