"""Reviewed local Extrude booleans preserve occurrence ownership and siblings."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.component_extrude_scope import (
    COMPONENT_EXTRUDE_ARCHIVE,COMPONENT_EXTRUDE_TARGET,active_extrude_targets,component_extrude_boolean,
)
from UI.model.component_graph import component_projection
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.extrude_component import extrude_into_active_component
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import load_snapshot,save_snapshot
from test_component_contact import assembly
from test_sheet_base_flange import archive_version
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def owned_graph():
    graph,parts=assembly()
    component=parts[0]
    occurrence=graph.results[component.id].occurrence.identity
    plane=Feature.create('Local profile plane','datum_plane',{'origin':[0.,0.,5.]})
    sketch=Feature.create('Owned cylinder section','planar_sketch',{
        **sketch_scope_for(graph,occurrence),'points':{'c':[0.,0.]},
        'entities':[{'type':'circle','center':'c','radius':'radius'}]},plane.id)
    graph=graph.inserting(len(graph.features),[plane,sketch],parameters={'radius':2.,'distance':3.})
    index,scope=active_extrude_targets(graph,occurrence)[0]
    return graph,component,occurrence,sketch,index,scope,parts


def feature_for(graph,sketch,scope,operation,distance):
    return Feature.create(f'Local {operation}','extrude',{'profile':0,'distance':distance,
                 'operation':operation,'extent':'distance','base_id':graph.latest_solid_id,
                 COMPONENT_EXTRUDE_TARGET:scope},sketch.id)


class ComponentExtrudeScopeModelTest(unittest.TestCase):
    def assert_rebuilt(self,graph,result,scope,index):
        original_names=graph.body_names[graph.latest_solid_id]
        self.assertEqual(result.body_names[result.latest_solid_id],original_names)
        self.assertEqual(component_projection(result),component_projection(graph))
        self.assertEqual(len(result.latest_solid.solids()),len(graph.latest_solid.solids()))
        for i,(before,after) in enumerate(zip(graph.latest_solid.solids(),result.latest_solid.solids(),strict=True)):
            if i!=index:
                self.assertTrue(before.is_same(after))
        self.assertEqual(original_names[index],scope['body'])

    def test_exact_join_cut_intersect_preserve_native_occurrence_and_body_ids(self):
        graph,component,occurrence,sketch,index,scope,_=owned_graph()
        volume=graph.latest_solid.solids()[index].volume
        for operation,distance,expected in (('join',3.,volume+12.*math.pi),
                                            ('cut',-3.,volume-12.*math.pi),('intersect',-3.,12.*math.pi)):
            with self.subTest(operation=operation):
                step=feature_for(graph,sketch,scope,operation,distance)
                result=extrude_into_active_component(graph,step,occurrence)
                self.assertEqual(result.features[-1],step)
                self.assert_rebuilt(graph,result,scope,index)
                self.assertAlmostEqual(result.latest_solid.solids()[index].volume,expected,places=6)
                self.assertEqual(feature_dependencies(step),{graph.latest_solid_id,sketch.id,component.id})
                self.assertEqual(result.reviewed_touched[step.id],(scope['body'],))

    def test_parameters_and_archive_repeat_the_exact_owned_target(self):
        graph,component,occurrence,sketch,index,scope,_=owned_graph()
        step=feature_for(graph,sketch,scope,'cut','-distance')
        result=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(result.latest_solid.solids()[index].volume,1000.-12.*math.pi)
        with TemporaryDirectory() as loc:
            path=Path(loc,'owned-cut.fcad')
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),COMPONENT_EXTRUDE_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),result.to_data())
            with ZipFile(path) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=COMPONENT_EXTRUDE_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(path,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'component Extrude archive'):
                load_snapshot(path,include_feature_graph=True)
        loaded.set_parameters({'radius':2.5,'distance':4.})
        self.assertAlmostEqual(loaded.latest_solid.solids()[index].volume,1000.-25.*math.pi,places=6)
        self.assertEqual(loaded.body_names[step.id],result.body_names[step.id])
        self.assertEqual(component_projection(loaded),component_projection(graph))

    def test_rejects_wrong_owner_unowned_sketch_and_unsupported_extent(self):
        graph,component,occurrence,sketch,index,scope,parts=owned_graph()
        other=graph.body_names[graph.latest_solid_id][1]
        cases=[(scope|{'body':other},'no longer belongs'),(scope|{'component':parts[1].id},'owner changed')]
        before=graph.to_data()
        for bad,clue in cases:
            step=feature_for(graph,sketch,bad,'cut',-3.)
            with self.subTest(clue=clue),self.assertRaisesRegex(ValueError,clue):
                graph.inserting(len(graph.features),[step])
        root=Feature.create('Root circle','planar_sketch',{'points':{'c':[0,0]},
                            'entities':[{'type':'circle','center':'c','radius':2.}]},sketch.input_id)
        with_root=graph.inserting(len(graph.features),[root])
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            with_root.inserting(len(with_root.features),[feature_for(with_root,root,scope,'cut',-3.)])
        step=feature_for(graph,sketch,scope,'cut',-3.)
        with self.assertRaisesRegex(ValueError,'Distance extents'):
            graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,'extent':'all'})])
        self.assertEqual(graph.to_data(),before)

    def test_reassignment_and_split_or_complete_removal_never_guess_a_body(self):
        graph,component,occurrence,sketch,index,scope,parts=owned_graph()
        assign=Feature.create('Transfer target','component_assign',{'body_ids':[scope['body']],
                              'destination':parts[1].id},graph.latest_solid_id)
        transferred=graph.inserting(len(graph.features),[assign])
        with self.assertRaisesRegex(ValueError,'no longer belongs'):
            transferred.inserting(len(transferred.features),[feature_for(transferred,sketch,scope,'cut',-3.)])
        target=cad.Box(10.,10.,10.)
        other=cad.Box(3.,3.,3.).moved(cad.Pos(20,0,0))
        part=cad.Part([target,other])
        # A slicing cut yields two disconnected pieces, so there is no
        # unique continuation of the selected component body.
        with self.assertRaisesRegex(ValueError,'one valid solid'):
            component_extrude_boolean(part,cad.Box(1.,12.,12.),0,'cut')
        with self.assertRaisesRegex(ValueError,'one valid solid'):
            component_extrude_boolean(part,cad.Box(12.,12.,12.),0,'cut')
        with self.assertRaisesRegex(ValueError,'unreviewed body'):
            component_extrude_boolean(part,cad.Box(26.,2.,2.).moved(cad.Pos(10,0,0)),0,'join')


class ComponentExtrudeScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_active_component_extrude_picker_preview_apply_history_and_undo(self):
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        graph,component,occurrence,sketch,index,scope,_=owned_graph()
        manager.install_parametric_graph(graph,reset_history=True)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        self.assertTrue(owner.activate_component_context(occurrence))
        manager.show_browser_sketch(sketch.id)
        picked=next(i for i,record in enumerate(manager.profiles) if record.get('sketch_id')==sketch.id)
        manager.selected_profile_indices=[picked]
        manager._refresh_profile_selection()
        owner.open_extrude_command()
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertIn('cut',[dialog.operation.itemData(i) for i in range(dialog.operation.count())])
        self.assertEqual(dialog.component_target.count(),2)
        self.assertEqual(dialog.component_target.currentData(),scope)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.distance.setValue(-3.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.solids()[index].volume,1000.-12.*math.pi)
        self.assertIs(manager.parametric_graph,graph)
        dialog.update_cut_visibility((scope['body'],))
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        dialog.update_cut_visibility(())
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.feature_options()[COMPONENT_EXTRUDE_TARGET],scope)
        with patch.object(QtWidgets.QMessageBox,'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result=manager.parametric_graph
        self.assertEqual(result.features[-1].kind,'extrude')
        self.assertEqual(result.features[-1].parameters[COMPONENT_EXTRUDE_TARGET],scope)
        self.assertEqual(manager.active_component_occurrence,occurrence)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(owner.activate_component_context(None))
        owner.edit_profile_operation(result.features[-1])
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertEqual(editor.component_target.currentData(),scope)
        self.assertEqual(editor.operation.currentData(),'cut')
        editor.distance.setValue(-4.)
        editor.flush_preview()
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertAlmostEqual(editor.result_shape.solids()[index].volume,1000.-16.*math.pi)
        editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        edited=manager.parametric_graph
        self.assertEqual(edited.features[-1].parameters[COMPONENT_EXTRUDE_TARGET],scope)
        self.assertEqual(len(manager.graph_undo),2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),result.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
