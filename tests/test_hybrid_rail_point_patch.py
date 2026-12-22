"""Simultaneous exact interior datum and rail constraints on a native rectangular patch."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.feature_graph import Feature,RebuildError,feature_dependencies
from UI.model.multi_rail_patch import MULTI_RAILS,RAIL_POINTS,RAIL_POINT_PATCH_ARCHIVE
from UI.model.rail_patch import native_bezier_rail
from UI.model.snapshot import load_snapshot,save_snapshot
from test_multi_rail_patch import fixture
from test_point_patch_surface import point_args
from test_planar_patch_surface import _brep


def datum(u,v,offset=0.,name='Shape point'):
    height=8.*u*(1-u)*v*(1-v)*(1.+.2*u-.1*v)+offset
    return Feature.create(name,'datum_point',point_args((-5.+10.*u,-4.+8.*v,height)))


def hybrid(horizontal,vertical,coordinates):
    graph,boundary,refs,step=fixture(horizontal,vertical)
    points=[datum(*value,name=f'Point {i+1}') for i,value in enumerate(coordinates)]
    graph=graph.inserting(len(graph.features),points)
    step=replace(step,parameters={**step.parameters,RAIL_POINTS:[p.id for p in points]})
    return graph,boundary,refs,points,step


class HybridRailPointTest(unittest.TestCase):
    def assert_exact(self,graph,boundary,refs,points,step):
        built=graph.inserting(len(graph.features),[step])
        result=built.results[step.id].face
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.edges()),4)
        self.assertEqual(sorted(round(e.length,7) for e in result.edges()),[8.,8.,10.,10.])
        self.assertEqual(_brep(graph.results[boundary.id].face),_brep(built.results[boundary.id].face))
        self.assertEqual(feature_dependencies(step),{boundary.id,*[f.id for f,_ in refs],*[p.id for p in points]})
        for rail,side in refs:
            native,_=native_bezier_rail(built.results[rail.id],side)
            for t in (0.,.11,.22,.33,.41,.5,.7,.88,1.):
                self.assertLess(result.distance_to(cad.Vertex(*native.Value(t).Coord())),1.e-7)
        for point in points:
            location=built.results[point.id]
            self.assertLess(result.distance_to(cad.Vertex(*location)),1.e-7)
        return built

    def test_one_rail_and_four_points_preserve_exact_curve_and_rim(self):
        graph,boundary,refs,points,step=hybrid((.25,),(),(
            (.25,.4,.01),(.65,.45,-.03),(.4,.7,.02),(.7,.75,-.02)))
        built=self.assert_exact(graph,boundary,refs,points,step)
        face=built.results[step.id].face
        support=BRep_Tool.Surface_s(face.wrapped)
        self.assertEqual(sorted((support.UDegree(),support.VDegree())),[5,6])

    def test_crossed_rails_plus_two_points_change_interior_only_and_replay(self):
        graph,boundary,refs,points,step=hybrid((.25,.75),(.25,.75),(
            (.4,.45,.01),(.6,.55,-.02)))
        built=self.assert_exact(graph,boundary,refs,points,step)
        first=points[0]
        changed=datum(.4,.45,.04)
        updated=built.replacing(replace(first,parameters=changed.parameters))
        after=updated.results[step.id].face
        self.assertLess(after.distance_to(cad.Vertex(*updated.results[first.id])),1.e-7)
        self.assertGreater(after.distance_to(cad.Vertex(*built.results[first.id])),.001)
        for rail,side in refs:
            curve,_=native_bezier_rail(updated.results[rail.id],side)
            self.assertLess(after.distance_to(cad.Vertex(*curve.Value(.5).Coord())),1.e-7)
        blocked=updated.replacing(replace(first,suppressed=True))
        self.assertIn(step.id,blocked.blocked)
        self.assertIn(step.id,blocked.replacing(replace(first,parameters=changed.parameters,suppressed=False)).results)
        with TemporaryDirectory() as loc:
            path=Path(loc,'hybrid.fcad')
            # Version gate must include history graphs too, not just live state.
            for live,history in ((updated,None),(graph,{'undo':[],'redo':[updated.to_data()]})):
                extras={} if history is None else {'graph_history':history}
                save_snapshot(path,None,[],[],feature_graph=live,**extras)
                with ZipFile(path) as archive:
                    contents={name:archive.read(name) for name in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],RAIL_POINT_PATCH_ARCHIVE)
                self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),live.to_data())
                manifest['version']=351
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(path,'w') as archive:
                    for name,data in contents.items():archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'Form.*archive'):
                    load_snapshot(path,include_feature_graph=True)

    def test_point_on_rail_must_agree_and_coincident_projections_rejected(self):
        graph,boundary,refs,points,step=hybrid((.25,),(),((.5,.25,0.),(.5,.6,.01)))
        self.assert_exact(graph,boundary,refs,points,step)
        inconsistent=datum(.5,.25,.1)
        broken=graph.replacing(replace(points[0],parameters=inconsistent.parameters))
        with self.assertRaisesRegex(RebuildError,'disagrees with a rail'):
            broken.inserting(len(broken.features),[step])
        close,boundary,refs,points,step=hybrid((.25,),(),((.5,.6,0.),(.52,.61,.01)))
        with self.assertRaisesRegex(RebuildError,'separated'):
            close.inserting(len(close.features),[step])
        outside,boundary,refs,points,step=hybrid((.25,),(),((.01,.5,0.),))
        with self.assertRaisesRegex(RebuildError,'middle 80%'):
            outside.inserting(len(outside.features),[step])


class HybridRailPointDialogTest(unittest.TestCase):
    def test_actual_datum_selector_transaction_and_edit_preserves_rail(self):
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
        graph,boundary,refs,points,_=hybrid((.25,),(),((.4,.65,.01),(.65,.7,-.02)))
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        preview='bezier-interior-rail-patch-preview'
        def drive(_,dialog,accept,editing=False):
            button=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            rail_id=(refs[0][0].id,refs[0][1])
            rail=dialog.selectors[0]
            if editing:
                self.assertEqual(rail.currentData(),rail_id)
                self.assertEqual(dialog.point_count.value(),2)
                self.assertEqual(dialog.point_selectors[0].currentData(),points[0].id)
                self.assertEqual(dialog.point_selectors[1].currentData(),points[1].id)
                dialog.point_count.setValue(1)
            else:
                rail.setCurrentIndex(next(i for i in range(rail.count()) if rail.itemData(i)==rail_id))
                dialog.point_count.setValue(2)
                self.assertFalse(button.isEnabled())
                a,b=dialog.point_selectors[:2]
                a.setCurrentIndex(a.findData(points[0].id));b.setCurrentIndex(b.findData(points[0].id))
                self.assertFalse(button.isEnabled())
                b.setCurrentIndex(b.findData(points[1].id))
            self.assertTrue(button.isEnabled(),dialog.message.text())
            self.assertIn(preview,plotter.actors)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,accept)):
                self.assertEqual(open_rail_patch(owner,surface_id=boundary.id),accept)
            self.assertNotIn(preview,plotter.actors)
            if not accept:self.assertIs(manager.parametric_graph,graph)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
        step=manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters[RAIL_POINTS],[p.id for p in points])
        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,True,True)):
            self.assertTrue(open_rail_patch(owner,edit_id=step.id))
        self.assertEqual(manager.parametric_graph.features[-1].id,step.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters[RAIL_POINTS],[points[0].id])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],step)
