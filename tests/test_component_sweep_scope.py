"""Reviewed Sweep and atomic body ownership in an active hybrid component."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.sweep_dialog import SweepDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE,COMPONENT_SWEEP_ARCHIVE
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.pipe_component import install_component_result
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import save_snapshot,load_snapshot
from test_component_contact import assembly
from test_component_loft_scope import section
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def fixture(foreign=False):
    graph,parts=assembly()
    component=parts[0]
    occurrence=graph.results[component.id].occurrence.identity
    index,scope=active_extrude_targets(graph,occurrence)[0]
    a,profile=section(graph,occurrence,1.)
    b=Feature.create('Path plane','datum_plane',{'origin':[0.,0.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path=Feature.create('Path sketch','planar_sketch',{
        **({} if foreign else sketch_scope_for(graph,occurrence)),
        'points':{'s':[0.,1.],'e':[0.,8.]},'entities':[{'type':'line','points':['s','e']}]},b.id)
    graph=graph.inserting(len(graph.features),[a,profile,b,path])
    (key,_),=sweep_curves({path.id:graph.results[path.id]})
    return graph,component,occurrence,profile,path,key,index,scope


def sweep(graph,profile,key,scope,op):
    if op=='new_body':
        scope={**scope,'body':None}
    return Feature.create('Owned Sweep','sweep',{
        'profile_key':graph.results[profile.id].profile_keys[0],'path':[list(key)],
        'operation':op,'base_id':graph.latest_solid_id,COMPONENT_SWEEP_SCOPE:scope},profile.id)


class ComponentSweepScopeTest(unittest.TestCase):
    def test_exact_native_sweep_boolean_provenance(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        for op,volume in (('join',1048.),('cut',936.),('intersect',64.)):
            with self.subTest(op=op):
                step=sweep(graph,profile,key,scope,op)
                self.assertIn(component.id,feature_dependencies(step))
                built=graph.inserting(len(graph.features),[step])
                self.assertAlmostEqual(built.latest_solid.solids()[index].volume,volume,places=6)
                self.assertEqual(built.body_names[step.id],graph.body_names[graph.latest_solid_id])
                self.assertEqual(built.reviewed_touched[step.id],(scope['body'],))
                self.assertTrue(all(b.is_same(built.latest_solid.solids()[i])
                                    for i,b in enumerate(graph.latest_solid.solids()) if i!=index))

    def test_new_native_body_is_assigned_in_same_transaction_and_roundtrips(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        step=sweep(graph,profile,key,scope,'new_body')
        built=install_component_result(graph,step,occurrence=occurrence)
        name=f'body:{step.id}'
        self.assertEqual(component_occurrence_projection(built)[2][name],occurrence)
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume,112.,places=6)
        self.assertEqual(len(built.features),len(graph.features)+2)
        with TemporaryDirectory() as loc:
            file=Path(loc,'owned-sweep.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),COMPONENT_SWEEP_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertEqual(component_occurrence_projection(loaded)[2][name],occurrence)

    def test_external_path_and_incompatible_options_refused(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture(foreign=True)
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            graph.inserting(len(graph.features),[sweep(graph,profile,key,scope,'cut')])
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        step=sweep(graph,profile,key,scope,'cut')
        for change in ({'sweep_body_scope':None},{'face_profile':None},{'guide_surface':None},
                       {COMPONENT_SWEEP_SCOPE:{**scope,'body':None}}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**change})])


class ComponentSweepScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_sweep_panel_scope_preview_new_body_and_root_reopen(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.active_component_occurrence=occurrence
        dialog=SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.profile=(profile.id,0)
        dialog.path=[key]
        dialog.choosing_profile=False
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog._refresh_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.component_target.currentData(),scope)
        self.assertEqual(dialog.edited_feature.parameters[COMPONENT_SWEEP_SCOPE],scope)
        owned_cut=dialog.candidate
        created_cut=dialog.edited_feature
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog._refresh_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertIsNone(dialog.edited_feature.parameters[COMPONENT_SWEEP_SCOPE]['body'])
        self.assertEqual(dialog.candidate.features[-1].kind,'component_assign')
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        manager.install_parametric_graph(owned_cut,component_new_body=True)
        manager.active_component_occurrence=None
        editor=SweepDialog(manager,feature=created_cut)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertEqual(editor.component_target.currentData(),scope)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
