"""One Boundary Fill partitions stock and drives checked independent actions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtCore,QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep,_frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.boundary_fill import boundary_cells
from UI.model.boundary_fill_groups import (
    BOUNDARY_FILL_GROUPS,BOUNDARY_FILL_GROUPS_VERSION,BoundaryAction,apply_boundary_groups,pack_boundary_groups,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot


def stock():
    one = cad.Solid.make_box(10.,10.,10.,cad.Plane(origin=(-16.,-5.,-5.)))
    two = cad.Solid.make_box(12.,8.,8.,cad.Plane(origin=(6.,-4.,-4.)))
    three = cad.Solid.make_sphere(2.).translate((40.,0.,0.))
    return one,two,three


def cell_ids(cells):
    return {(cell.members,cell.sides):i for i,cell in enumerate(cells)}


def default_groups(cells):
    index = cell_ids(cells)
    return (BoundaryAction((index[((0,),(1,))],),'cut',(0,)),
            BoundaryAction((index[((1,),(-1,))],),'new_body',()))


class BoundaryGroupsTest(unittest.TestCase):
    def test_exact_cut_and_new_body_in_one_part_preserve_input_geometry(self):
        shape=cad.Part(stock())
        before=_brep(shape)
        cells=boundary_cells(shape.solids()[:2],planes=(cad.Plane.XY,))
        result=apply_boundary_groups(shape,cells,default_groups(cells),solid_tools=(0,1))
        self.assertEqual(result.origins,(0,1,2,None))
        self.assertEqual(result.created_indices,(3,))
        self.assertEqual(result.affected_indices,(0,))
        self.assertTrue(result.shape.solids()[2].is_same(shape.solids()[2]))
        self.assertAlmostEqual(result.shape.solids()[0].volume,500.)
        self.assertAlmostEqual(result.shape.solids()[3].volume,384.)
        removed=apply_boundary_groups(shape,cells,default_groups(cells),solid_tools=(0,1),keep_tools=False)
        self.assertEqual(removed.origins,(0,2,None))
        self.assertEqual(_brep(shape),before)

    def test_overlapping_groups_rejected_and_target_choice_does_not_transfer(self):
        shape=cad.Part(stock())
        cells=boundary_cells(shape.solids()[:2],planes=(cad.Plane.XY,))
        a,b=default_groups(cells)
        with self.assertRaisesRegex(ValueError,'only one action group'):
            apply_boundary_groups(shape,cells,[a,BoundaryAction(a.cells,'new_body',())])
        with self.assertRaisesRegex(ValueError,'stock body'):
            apply_boundary_groups(shape,cells,[a,BoundaryAction(b.cells,'join',(0,))])
        with self.assertRaisesRegex(ValueError,'every reviewed target'):
            apply_boundary_groups(shape,cells,[a,BoundaryAction(b.cells,'cut',(2,))])
        with self.assertRaisesRegex(ValueError,'exactly one'):
            apply_boundary_groups(shape,cells,[a,BoundaryAction(
                (cell_ids(cells)[((0,),(-1,))],*b.cells),'new_body',())])

    def test_parameter_partition_and_snapshot_round_trip(self):
        root=_frozen(*stock())
        prefix=FeatureGraph([root],{'planeheight':'0 mm'})
        names=prefix.body_names[root.id]
        source=prefix.latest_solid
        cells=boundary_cells(source.solids()[:2],planes=(cad.Plane.XY,))
        rows=pack_boundary_groups(source,names,cells,default_groups(cells))
        from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS

        args={'base_id':root.id,'boundary_tools':[{'kind':'body','reference':names[i]} for i in (0,1)]+[
              {'kind':'plane','origin':'XY',BOUNDARY_TOOL_OPTIONS:{'extend':False,'offset':'planeheight'}}],
              BOUNDARY_FILL_GROUPS:rows,'keep_tools':True}
        feature=Feature.create('Reviewed cells','boundary_fill',args,root.id)
        graph=prefix.inserting(1,[feature])
        result_names=graph.body_names[feature.id]
        self.assertEqual(result_names[:3],names)
        graph.set_parameters({'planeheight':'1 mm'})
        self.assertEqual(graph.body_names[feature.id],result_names)
        self.assertAlmostEqual(graph.latest_solid.solids()[0].volume,600.)
        self.assertAlmostEqual(graph.latest_solid.solids()[-1].volume,480.)
        with TemporaryDirectory() as work:
            path=Path(work)/'Boundary actions.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],BOUNDARY_FILL_GROUPS_VERSION)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.body_names[feature.id],result_names)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'grouped Boundary Fill archive'):
                load_snapshot(path,include_feature_graph=True)


class BoundaryGroupsViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self,dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        if dialog is not None:
            dispose_viewport_test_widget(dialog)

    def test_native_boundaries_stage_different_actions_reopen_and_undo(self):
        root=_frozen(*stock())
        graph=FeatureGraph([root])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        names=graph.body_names[root.id]
        panel=owner.open_boundary_fill()
        self.addCleanup(self.close_owned,panel)
        for i in range(panel.tools.topLevelItemCount()):
            row=panel.tools.topLevelItem(i)
            data=row.data(0,QtCore.Qt.UserRole)
            if data.get('origin')=='XY' or data.get('reference') in names[:2]:
                row.setCheckState(0,QtCore.Qt.Checked)
        panel.find_button.click()
        self.assertEqual(len(panel.cells),4,panel.message.text())
        a,b=default_groups(panel.cells)
        panel.operation.setCurrentIndex(panel.operation.findData('cut'))
        panel.target_scope.setCurrentIndex(panel.target_scope.findData('reviewed'))
        panel.targets.topLevelItem(0).setCheckState(0,QtCore.Qt.Checked)
        panel.cell_list.topLevelItem(a.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        self.assertTrue(panel.pin_action.isEnabled(),panel.message.text())
        panel.pin_action.click()
        self.assertFalse(panel.ok.isEnabled())
        self.assertFalse(panel.tools.isEnabled())
        panel.operation.setCurrentIndex(panel.operation.findData('new_body'))
        panel.cell_list.topLevelItem(b.cells[0]).setCheckState(0,QtCore.Qt.Checked)
        self.assertFalse(panel.ok.isEnabled())
        self.assertTrue(panel.pin_action.isEnabled(),panel.message.text())
        panel.pin_action.click()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        self.assertIn(BOUNDARY_FILL_GROUPS,step.parameters)
        editor=owner.open_boundary_fill(editing=step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.action_list.setCurrentRow(0)
        editor.edit_action.click()
        self.assertFalse(editor.ok.isEnabled())
        self.assertEqual(editor.operation.currentData(),'cut')
        editor.discard_action.click()
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
