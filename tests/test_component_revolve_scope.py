"""Reviewed active-occurrence Revolve with native body lineage and angle history."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import json

from PySide6 import QtWidgets
from UI.main.extrude_dialog import RevolveDialog
from UI.main.model_browser import ModelBrowser
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_graph import component_projection,component_occurrence_projection
from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE,COMPONENT_REVOLVE_ARCHIVE,revolve_into_active_component
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import save_snapshot,load_snapshot
from test_component_contact import assembly
from test_sheet_base_flange import archive_version
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def fixture():
    graph,parts=assembly()
    component=parts[0]
    occurrence=graph.results[component.id].occurrence.identity
    plane=Feature.create('Owned revolve plane','datum_plane',{})
    sketch=Feature.create('Owned radial section','planar_sketch',{
        **sketch_scope_for(graph,occurrence),
        'points':{'a':[1.,4.],'b':['outer',4.],'c':['outer',7.],'d':[1.,7.]},
        'entities':[{'type':'line','points':['a','b','c','d','a']}]},plane.id)
    graph=graph.inserting(len(graph.features),[plane,sketch],parameters={'outer':2.,'angle':360.})
    index,scope=active_extrude_targets(graph,occurrence)[0]
    return graph,component,occurrence,sketch,index,scope,parts


def step_for(graph,sketch,scope,operation,angle='angle',**options):
    if operation=='new_body':
        scope={**scope,'body':None}
    return Feature.create(f'Local revolve {operation}','revolve',{
        COMPONENT_REVOLVE_SCOPE:scope,'profile_index':0,'sketch_axis':'vertical',
        'angle':angle,'base_id':graph.latest_solid_id,'operation':operation,**options},sketch.id)


class ComponentRevolveScopeModelTest(unittest.TestCase):
    def test_exact_native_booleans_leave_other_owned_bodies_and_history_intact(self):
        graph,component,occurrence,sketch,index,scope,parts=fixture()
        volume=graph.latest_solid.solids()[index].volume
        for op,expected in (('join',volume+6.*math.pi),('cut',volume-3.*math.pi),('intersect',3.*math.pi)):
            with self.subTest(op=op):
                step=step_for(graph,sketch,scope,op)
                candidate=revolve_into_active_component(graph,step,occurrence)
                self.assertEqual(candidate.features[-1],step)
                self.assertEqual(candidate.body_names[candidate.latest_solid_id],graph.body_names[graph.latest_solid_id])
                self.assertEqual(component_projection(candidate),component_projection(graph))
                self.assertAlmostEqual(candidate.latest_solid.solids()[index].volume,expected,places=6)
                self.assertEqual(candidate.reviewed_touched[step.id],(scope['body'],))
                self.assertEqual(feature_dependencies(step),{graph.latest_solid_id,sketch.id,component.id})
                for i,(before,after) in enumerate(zip(graph.latest_solid.solids(),candidate.latest_solid.solids(),strict=True)):
                    if i!=index:
                        self.assertTrue(before.is_same(after))

    def test_new_revolved_body_assigned_to_exact_active_occurrence(self):
        graph,component,occurrence,sketch,index,scope,parts=fixture()
        step=step_for(graph,sketch,scope,'new_body')
        candidate=revolve_into_active_component(graph,step,occurrence)
        self.assertEqual(candidate.features[-2],step)
        assignment=candidate.features[-1]
        self.assertEqual(assignment.kind,'component_assign')
        self.assertEqual(assignment.parameters['destination'],component.id)
        new,=assignment.parameters['body_ids']
        owners=component_occurrence_projection(candidate)[2]
        self.assertEqual(owners[new],occurrence)
        names=candidate.body_names[candidate.latest_solid_id]
        self.assertAlmostEqual(candidate.latest_solid.solids()[names.index(new)].volume,9.*math.pi,places=6)
        for before in graph.latest_solid.solids():
            self.assertTrue(any(before.is_same(after) for after in candidate.latest_solid.solids()))

    def test_archive_version_and_parameter_changes_replay_target_identity(self):
        graph,component,occurrence,sketch,index,scope,parts=fixture()
        step=step_for(graph,sketch,scope,'cut')
        candidate=revolve_into_active_component(graph,step,occurrence)
        with TemporaryDirectory() as loc:
            path=Path(loc,'owned-revolve.fcad')
            save_snapshot(path,candidate.latest_solid,[],[],feature_graph=candidate)
            self.assertEqual(archive_version(path),COMPONENT_REVOLVE_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            loaded.set_parameters({'outer':3.,'angle':180.})
            self.assertAlmostEqual(loaded.latest_solid.solids()[index].volume,1000.-4.*math.pi,places=6)
            self.assertEqual(loaded.body_names[step.id],candidate.body_names[step.id])
            with ZipFile(path) as old:
                entries={name:old.read(name) for name in old.namelist()}
            m=json.loads(entries['manifest.json'])
            m['version']=COMPONENT_REVOLVE_ARCHIVE-1
            entries['manifest.json']=json.dumps(m)
            with ZipFile(path,'w') as new:
                for name,data in entries.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'component Revolve archive'):
                load_snapshot(path,include_feature_graph=True)

    def test_rejects_wrong_owner_unowned_profile_and_external_limit(self):
        graph,component,occurrence,sketch,index,scope,parts=fixture()
        step=step_for(graph,sketch,scope,'cut')
        bad=[
            {COMPONENT_REVOLVE_SCOPE:{**scope,'component':parts[1].id}},
            {COMPONENT_REVOLVE_SCOPE:{**scope,'body':graph.body_names[graph.latest_solid_id][1]}},
            {'target':{'kind':'plane','feature_id':sketch.input_id}},
            {'project_axis':True},
        ]
        for change in bad:
            with self.subTest(change=change),self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**change})])
        root=Feature.create('Unowned','planar_sketch',{
            key:value for key,value in sketch.parameters.items() if key!='component_sketch_scope'},sketch.input_id)
        # use explicit removal of the scope rather than manufacturing a new owner
        from UI.model.component_sketch_scope import SKETCH_SCOPE
        root=replace(root,parameters={key:value for key,value in root.parameters.items() if key!=SKETCH_SCOPE})
        with_root=graph.inserting(len(graph.features),[root])
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            with_root.inserting(len(with_root.features),[replace(step,input_id=root.id)])


class ComponentRevolveScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_active_revolve_dialog_commit_and_history_edit(self):
        host=flow_fixture.FusionModifyFlowTest()
        host.setUpClass()
        host.setUp()
        self.addCleanup(host.doCleanups)
        owner,manager=host.owner,host.owner.action_manager
        graph,component,occurrence,sketch,index,scope,parts=fixture()
        manager.install_parametric_graph(graph,reset_history=True)
        owner.model_browser=ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        self.assertTrue(owner.activate_component_context(occurrence))
        manager.show_browser_sketch(sketch.id)
        picked=next(i for i,record in enumerate(manager.profiles) if record.get('sketch_id')==sketch.id)
        manager.selected_profile_indices=[picked]
        manager._refresh_profile_selection()
        dialog=RevolveDialog(manager,picked,owner.window,allow_active_component=True)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        owner.show_scene_operation(dialog,'Revolve')
        self.assertIs(owner.active_operation_dialog,dialog)
        self.assertEqual(dialog.component_target.currentData(),scope)
        self.assertEqual(dialog.direction.findData('to_surface'),-1)
        dialog.axis.setCurrentIndex(dialog.axis.findData('vertical'))
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.angle.setValue(360.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.solids()[index].volume,1000.-3.*math.pi,places=6)
        dialog.update_cut_visibility([scope['body']])
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        dialog.update_cut_visibility([])
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        with patch.object(QtWidgets.QMessageBox,'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result=manager.parametric_graph
        self.assertEqual(result.features[-1].parameters[COMPONENT_REVOLVE_SCOPE],scope)
        self.assertEqual(manager.active_component_occurrence,occurrence)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(owner.activate_component_context(None))
        owner.edit_profile_operation(result.features[-1])
        editor=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertEqual(editor.component_target.currentData(),scope)
        self.assertEqual(editor.operation.findData('new_body'),-1)
        editor.angle.setValue(180.)
        editor.flush_preview()
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertAlmostEqual(editor.result_shape.solids()[index].volume,1000.-1.5*math.pi,places=6)
        editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.assertEqual(manager.parametric_graph.features[-1].parameters[COMPONENT_REVOLVE_SCOPE],scope)
        self.assertEqual(len(manager.graph_undo),2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),result.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
