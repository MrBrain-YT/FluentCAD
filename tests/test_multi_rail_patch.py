"""One exact tensor patch through compatible crossing and parallel native rail families."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature,RebuildError,feature_dependencies
from UI.model.multi_rail_patch import MULTI_RAILS,MULTI_RAIL_PATCH_ARCHIVE,multi_rail_arguments
from UI.model.rail_patch import RAIL_PATCH_KIND,native_bezier_rail
from UI.model.snapshot import load_snapshot,save_snapshot
from test_point_patch_surface import model
from test_planar_patch_surface import _brep


def rail_feature(axis,station,amplitude=8.,suffix=''):
    # h(u,v)=A*u(1-u)*v(1-v)*(1+.2u-.1v), represented exactly by
    # cubic Bernstein heights along each constant-coordinate rail.
    if axis=='u':
        factor=amplitude*station*(1.-station)
        a,b=factor*(1.-.1*station)/3.,factor*(1.2-.1*station)/3.
        origin=[-5.,-4.+8.*station,0.]
        span=[10.,1.]
        heights=[0.,a,b,0.]+[0.]*12
        side='V min'
    else:
        factor=amplitude*station*(1.-station)
        a,b=factor*(1.+.2*station)/3.,factor*(.9+.2*station)/3.
        origin=[-5.+10.*station,-4.,0.]
        span=[1.,8.]
        heights=[0.]*16
        heights[4],heights[8]=a,b
        side='U min'
    return Feature.create(f'{axis} {station} {suffix}','bezier_surface',
                          {'origin':origin,'span':span,'heights':heights}),side


def fixture(horizontal,vertical):
    graph,boundary,_=model()
    refs=[rail_feature(axis,station) for axis,values in (('u',horizontal),('v',vertical)) for station in values]
    graph=graph.inserting(len(graph.features),[step for step,_ in refs])
    step=Feature.create('Gordon exact rail patch',RAIL_PATCH_KIND,
                        {MULTI_RAILS:[[feature.id,side] for feature,side in refs]},boundary.id)
    return graph,boundary,refs,step


class MultiRailPatchTest(unittest.TestCase):
    def assert_patch(self,graph,boundary,refs,step):
        original=_brep(graph.results[boundary.id].face)
        result=graph.inserting(len(graph.features),[step])
        face=result.results[step.id].face
        self.assertTrue(face.is_valid)
        self.assertEqual(len(face.edges()),4)
        self.assertEqual(sorted(round(edge.length,7) for edge in face.edges()),[8.,8.,10.,10.])
        self.assertGreater(face.area,80.)
        self.assertEqual(_brep(result.results[boundary.id].face),original)
        self.assertEqual(feature_dependencies(step),{boundary.id,*[f.id for f,_ in refs]})
        for rail,side in refs:
            curve,_=native_bezier_rail(result.results[rail.id],side)
            for t in (0.,.11,.3,.5,.75,.9,1.):
                self.assertLessEqual(face.distance_to(cad.Vertex(*curve.Value(t).Coord())),1.e-7)
        self.assertIsNone(result.latest_solid)
        return result

    def test_exact_crossed_2_by_2_and_4_by_4_native_control_nets(self):
        for stations in ((.25,.75),(.2,.4,.6,.8)):
            with self.subTest(stations=stations):
                graph,boundary,refs,step=fixture(stations,stations)
                built=self.assert_patch(graph,boundary,refs,step)
                face=built.results[step.id].face
                support=BRep_Tool.Surface_s(face.wrapped)
                expected=max(3,len(stations)+1)
                self.assertEqual((support.UDegree(),support.VDegree()),(expected,expected))
                # Degree 3 on both axes with two independent rails fully
                # determines the two interior Bernstein coefficients.
                for xy in ((-3.,-2.),(0.,0.),(1.,2.),(4.,3.)):
                    u,v=(xy[0]+5.)/10.,(xy[1]+4.)/8.
                    h=8.*u*(1-u)*v*(1-v)*(1.+.2*u-.1*v)
                    self.assertLess(face.distance_to(cad.Vertex(*xy,h)),1.e-7)

    def test_parallel_rails_in_either_direction_distinct_dependencies_and_archive(self):
        for horizontal,vertical in (((.2,.4,.6,.8),()),((),(.2,.5,.8))):
            graph,boundary,refs,step=fixture(horizontal,vertical)
            built=self.assert_patch(graph,boundary,refs,step)
            first,side=refs[0]
            args=first.parameters|{'heights':[h*.7 for h in first.parameters['heights']]}
            edited=built.replacing(replace(first,parameters=args))
            new_rail,_=native_bezier_rail(edited.results[first.id],side)
            self.assertLess(edited.results[step.id].face.distance_to(cad.Vertex(*new_rail.Value(.5).Coord())),1.e-7)
            blocked=edited.replacing(replace(first,suppressed=True))
            self.assertIn(step.id,blocked.blocked)
            restored=blocked.replacing(replace(first,parameters=args,suppressed=False))
            self.assertIn(step.id,restored.results)
            with TemporaryDirectory() as loc:
                path=Path(loc,'multi.fcad')
                save_snapshot(path,None,[],[],feature_graph=restored)
                with ZipFile(path) as archive:
                    contents={name:archive.read(name) for name in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],MULTI_RAIL_PATCH_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(),restored.to_data())
                manifest['version']=150
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(path,'w') as archive:
                    for name,data in contents.items():archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'Form.*archive'):
                    load_snapshot(path,include_feature_graph=True)

    def test_incompatible_crossing_near_parallel_duplicate_or_future_rails_fail_closed(self):
        graph,boundary,refs,step=fixture((.25,.75),(.25,.75))
        broken=graph.replacing(replace(refs[0][0],parameters=refs[0][0].parameters|{
            'heights':[h*1.1 for h in refs[0][0].parameters['heights']]}))
        original=broken.to_data()
        with self.assertRaisesRegex(RebuildError,'Crossing rails disagree'):
            broken.inserting(len(broken.features),[step])
        self.assertEqual(broken.to_data(),original)
        close,boundary,refs,step=fixture((.2,.25),())
        with self.assertRaisesRegex(RebuildError,'separated'):
            close.inserting(len(close.features),[step])
        pair=step.parameters[MULTI_RAILS][0]
        with self.assertRaisesRegex(ValueError,'distinct'):
            multi_rail_arguments({MULTI_RAILS:[pair,pair]})
        with self.assertRaisesRegex(ValueError,'cannot refer to a later step'):
            graph.inserting(len(graph.features),[replace(step,input_id=graph.features[-1].id,
                parameters={MULTI_RAILS:[[refs[0][0].id,refs[0][1]],['missing','U min']]})])


class MultiRailPatchDialogTest(unittest.TestCase):
    def test_actual_panel_select_crossing_preview_reject_commit_reopen_as_single_and_undo(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.bezier_surface_dialog import open_rail_patch
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,boundary,refs,step=fixture((.25,),(.75,))
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        preview='bezier-interior-rail-patch-preview'
        def drive(_,dialog,accept,editing=False):
            button=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            def choose(index,reference):
                selector=dialog.selectors[index]
                wanted=(reference[0].id,reference[1])
                index=next((i for i in range(selector.count()) if selector.itemData(i)==wanted),-1)
                self.assertGreaterEqual(index,0, [selector.itemData(i) for i in range(selector.count())])
                selector.setCurrentIndex(index)
            if editing:
                self.assertEqual(dialog.count.value(),2)
                self.assertEqual(dialog.selectors[0].currentData(),(refs[0][0].id,refs[0][1]))
                self.assertEqual(dialog.selectors[1].currentData(),(refs[1][0].id,refs[1][1]))
                dialog.count.setValue(1)
            else:
                self.assertFalse(button.isEnabled())
                dialog.count.setValue(2)
                choose(0,refs[0]);choose(1,refs[0])
                self.assertFalse(button.isEnabled())
                self.assertNotIn(preview,plotter.actors)
                choose(1,refs[1])
            self.assertTrue(button.isEnabled(),dialog.message.text())
            self.assertIn(preview,plotter.actors)
            self.assertFalse(plotter.actors[preview].GetPickable())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,accept)):
                self.assertEqual(open_rail_patch(owner,surface_id=boundary.id),accept)
            self.assertNotIn(preview,plotter.actors)
            if not accept:self.assertIs(manager.parametric_graph,graph)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
        saved=manager.parametric_graph.features[-1]
        self.assertIn(MULTI_RAILS,saved.parameters)
        self.assertEqual(len(manager.graph_undo),1)
        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,True,True)):
            self.assertTrue(open_rail_patch(owner,edit_id=saved.id))
        self.assertEqual(manager.parametric_graph.features[-1].id,saved.id)
        self.assertIn('rail_source',manager.parametric_graph.features[-1].parameters)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],saved)
