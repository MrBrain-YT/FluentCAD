"""Reviewed native Pipe booleans and valid owned curve/edge references."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.pipe_dialog import PipeDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_pipe_scope import COMPONENT_PIPE_TARGET,COMPONENT_PIPE_ARCHIVE
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.plane_along_path import path_plane_references
from UI.model.snapshot import save_snapshot,load_snapshot
from test_component_sweep_scope import fixture
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def pipe(graph,key,scope,op='cut'):
    return Feature.create('Owned Pipe','pipe',{
        'path':[list(key)],'base_id':graph.latest_solid_id,'operation':op,'size':2.,
        COMPONENT_PIPE_TARGET:scope},key[0])


def model_edge(graph,body_index):
    source=graph.latest_solid
    body=source.solids()[body_index]
    edge=next(e for e in body.edges() if abs(e.tangent_at(0.).Z)>.999)
    i=next(i for i,e in enumerate(source.edges()) if e.is_same(edge))
    return path_plane_references(source,graph.latest_solid_id,graph.body_names[graph.latest_solid_id],i)


class ComponentPipeScopeTest(unittest.TestCase):
    def test_exact_native_sketch_pipe_join_cut_intersect(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        for op,volume in (('join',1000.+3.*math.pi),('cut',1000.-4.*math.pi),('intersect',4.*math.pi)):
            with self.subTest(op=op):
                step=pipe(graph,key,scope,op)
                built=graph.inserting(len(graph.features),[step])
                self.assertIn(component.id,feature_dependencies(step))
                self.assertEqual(built.body_names[step.id],graph.body_names[graph.latest_solid_id])
                self.assertEqual(built.reviewed_touched[step.id],(scope['body'],))
                self.assertAlmostEqual(built.latest_solid.solids()[index].volume,volume,places=6)
                self.assertTrue(all(b.is_same(built.latest_solid.solids()[i])
                                    for i,b in enumerate(graph.latest_solid.solids()) if i!=index))

    def test_owned_body_edge_and_endpoint_are_required_for_native_path(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        base=graph.latest_solid_id
        for idx in (index,next(i for i in range(len(graph.latest_solid.solids())) if i!=index)):
            step=Feature.create('Reviewed edge Pipe','pipe',{'solid_path':model_edge(graph,idx),
                    'base_id':base,'operation':'cut','size':2.,COMPONENT_PIPE_TARGET:scope},base)
            if idx!=index:
                with self.assertRaisesRegex(ValueError,'edge and start vertex'):
                    graph.inserting(len(graph.features),[step])
            else:
                result=graph.inserting(len(graph.features),[step])
                self.assertAlmostEqual(result.latest_solid.solids()[index].volume,1000.-2.5*math.pi,places=6)

    def test_unowned_sketch_and_root_scope_refuse_and_archive_replays(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture(foreign=True)
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            graph.inserting(len(graph.features),[pipe(graph,key,scope)])
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        step=pipe(graph,key,scope)
        with self.assertRaisesRegex(ValueError,'reviewed owned body'):
            graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,'body_ids':[scope['body']]})])
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'owned-pipe.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),COMPONENT_PIPE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.solids()[index].volume,1000.-4.*math.pi,places=6)


class ComponentPipeScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_live_pipe_dialog_reviews_owned_target_and_history_reopens(self):
        graph,component,occurrence,profile,path,key,index,scope=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.active_component_occurrence=occurrence
        dialog=PipeDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.sketch.setCurrentIndex(dialog.sketch.findData(path.id))
        dialog.path=[key]
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.size.setValue(2.)
        dialog.refresh()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.component_target.currentData(),scope)
        self.assertEqual(dialog.feature.parameters[COMPONENT_PIPE_TARGET],scope)
        self.assertIs(manager.parametric_graph,graph)
        candidate,step=dialog.candidate,dialog.feature
        dialog.reject()
        manager.install_parametric_graph(candidate,component_new_body=True)
        manager.active_component_occurrence=None
        editor=PipeDialog(manager,editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.feature.parameters[COMPONENT_PIPE_TARGET],scope)
        editor.reject()
        self.assertTrue(manager.undo_solid())
