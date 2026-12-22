"""Reviewed native Coil booleans with exact owned construction axes."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.coil_dialog import CoilDialog
from UI.model.ActionManager import ActionManager
from UI.model.coil import build_coil,coil_parameters
from UI.model.component_coil_scope import COMPONENT_COIL_TARGET,COMPONENT_COIL_ARCHIVE
from UI.model.component_datum_scope import datum_scope_for
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.snapshot import save_snapshot,load_snapshot
from test_coil import coil_args
from test_component_contact import assembly
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def fixture(owned=True):
    graph,parts=assembly()
    component=parts[0]
    occurrence=graph.results[component.id].occurrence.identity
    index,scope=active_extrude_targets(graph,occurrence)[0]
    plane=Feature.create('Owned Coil datum','datum_plane',
                         {'origin':[0.,0.,1.],**(datum_scope_for(graph,occurrence) if owned else {})})
    graph=graph.inserting(len(graph.features),[plane])
    return graph,component,occurrence,plane,index,scope


def coil(graph,plane,scope,op):
    return Feature.create('Owned Coil','coil',coil_args(
        coil_axis={'kind':'datum','feature_id':plane.id},
        diameter=6.,height=7.,turns=1.,section_size=.6,
        base_id=graph.latest_solid_id,operation=op,**{COMPONENT_COIL_TARGET:scope}),graph.latest_solid_id)


class ComponentCoilScopeTest(unittest.TestCase):
    def test_native_tool_volume_and_body_lineage_in_each_boolean_mode(self):
        graph,component,occurrence,plane,index,scope=fixture()
        original=graph.latest_solid
        sample=coil(graph,plane,scope,'cut')
        tool=build_coil(*coil_parameters(sample.parameters,graph.results,float,body_names=graph.body_names))
        a=original.solids()[index]
        shared=a.intersect(tool).volume
        for op,volume in (('cut',a.volume-shared),('join',a.volume+tool.volume-shared),('intersect',shared)):
            with self.subTest(op=op):
                step=coil(graph,plane,scope,op)
                built=graph.inserting(len(graph.features),[step])
                self.assertIn(component.id,feature_dependencies(step))
                self.assertAlmostEqual(built.latest_solid.solids()[index].volume,volume,delta=3.e-5)
                self.assertEqual(built.reviewed_touched[step.id],(scope['body'],))
                self.assertEqual(built.body_names[step.id],graph.body_names[graph.latest_solid_id])
                self.assertTrue(all(b.is_same(built.latest_solid.solids()[i])
                                    for i,b in enumerate(original.solids()) if i!=index))

    def test_world_root_or_unowned_axis_cannot_modify_component_stock(self):
        graph,component,occurrence,plane,index,scope=fixture(False)
        with self.assertRaisesRegex(ValueError,'owned by the active component'):
            graph.inserting(len(graph.features),[coil(graph,plane,scope,'cut')])
        graph,component,occurrence,plane,index,scope=fixture()
        base=coil(graph,plane,scope,'cut')
        for change in ({'coil_axis':{'kind':'world','plane':'XY'}},{'coil_targets':[scope['body']]}):
            with self.assertRaises(ValueError):
                graph.inserting(len(graph.features),[replace(base,parameters={**base.parameters,**change})])

    def test_exact_owner_and_associative_axis_roundtrip(self):
        graph,component,occurrence,plane,index,scope=fixture()
        feature=coil(graph,plane,scope,'cut')
        built=graph.inserting(len(graph.features),[feature])
        with TemporaryDirectory() as loc:
            file=Path(loc,'owned-coil.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),COMPONENT_COIL_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(feature.id),feature)
            before=loaded.latest_solid.volume
            loaded.edit(plane.id,parameters={**plane.parameters,'origin':[0.,0.,2.]})
            self.assertGreater(loaded.latest_solid.volume,before)
            self.assertEqual(loaded.reviewed_touched[feature.id],(scope['body'],))


class ComponentCoilScopeViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_coil_panel_preview_and_history_owned_body(self):
        graph,component,occurrence,plane,index,scope=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.active_component_occurrence=occurrence
        dialog=CoilDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.show_preview.setChecked(False)
        axis=dialog.controls['coil_axis']
        axis.setCurrentIndex(axis.findData({'kind':'datum','feature_id':plane.id}))
        for label,value in (('diameter',6.),('height',7.),('turns',1.),('section_size',.6)):
            dialog.controls[label].setValue(value)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.refresh()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertEqual(dialog.component_target.currentData(),scope)
        self.assertEqual(dialog.candidate.features[-1].parameters[COMPONENT_COIL_TARGET],scope)
        candidate,step=dialog.candidate,dialog.candidate.features[-1]
        dialog.reject()
        manager.install_parametric_graph(candidate,component_new_body=True)
        manager.active_component_occurrence=None
        editor=CoilDialog(manager,editing=step)
        self.addCleanup(dispose_viewport_test_widget,editor)
        editor.show_preview.setChecked(False)
        editor.refresh()
        self.assertIsNotNone(editor.result_shape,editor.message.text())
        self.assertEqual(editor.component_target.currentData(),scope)
        editor.reject()
        self.assertTrue(manager.undo_solid())
