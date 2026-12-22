"""Common-knot native Form Plane rails preserve their exact cubic spline curves."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.feature_graph import Feature,RebuildError,feature_dependencies
from UI.model.multi_rail_patch import MULTI_RAILS,NATIVE_RAILS,RAIL_POINTS,NATIVE_RAIL_PATCH_ARCHIVE
from UI.model.native_rail_patch import native_spline_rail
from UI.model.rail_patch import RAIL_PATCH_KIND
from UI.model.form_plane import insert_global_form_edge
from UI.model.snapshot import load_snapshot,save_snapshot
from test_point_patch_surface import model,point_args
from test_multi_rail_patch import rail_feature
from test_planar_patch_surface import _brep


def native_feature(station,knots,heights):
    args={'origin':[-5.,-4.+8.*station,0.],'span':[10.,1.],
          'spans':[len(knots)+1,1],'heights':list(heights)+[0.]*(3*(len(knots)+4)),
          'global_knots':{'u':list(knots),'v':[]}}
    return Feature.create(f'Native {station}','form_plane',args),'V min'


def authored():
    graph,boundary,_=model()
    refs=[native_feature(.25,(.3,.7),(0.,.1,.8,.5,.1,0.)),
          native_feature(.75,(.4,),(0.,.2,.6,.4,0.))]
    graph=graph.inserting(len(graph.features),[feature for feature,_ in refs])
    step=Feature.create('Native rail patch',RAIL_PATCH_KIND,
                        {MULTI_RAILS:[[feature.id,side] for feature,side in refs],NATIVE_RAILS:True},boundary.id)
    return graph,boundary,refs,step


class NativeRailPatchTest(unittest.TestCase):
    def assert_exact(self,built,boundary,refs,step):
        face=built.results[step.id].face
        self.assertTrue(face.is_valid)
        self.assertEqual(face.geom_type,cad.GeomType.BSPLINE)
        self.assertEqual(sorted(round(edge.length,7) for edge in face.edges()),[8.,8.,10.,10.])
        self.assertEqual(feature_dependencies(step),{boundary.id,*[f.id for f,_ in refs],
                                                      *step.parameters.get(RAIL_POINTS,[])})
        support=BRep_Tool.Surface_s(face.wrapped)
        # Compare actual OCC positions and first/second derivatives of
        # each exact source rail against one native iso of the new surface.
        candidates=[]
        for i in (0,1):
            for t in (.25,.75):
                candidates.append(support.UIso(t) if i==0 else support.VIso(t))
        for rail,side in refs:
            curve,_,_=native_spline_rail(built.results[rail.id],side)
            match=[]
            for other in candidates:
                for forward in (True,False):
                    if all(other.Value(t if forward else 1.-t).Distance(curve.Value(t))<1.e-7
                           for t in (0.,.13,.37,.51,.73,1.)):
                        match.append((other,forward))
            self.assertEqual(len(match),1)
            other,forward=match[0]
            for t in (.02,.17,.35,.53,.76,.98):
                a=[gp_Pnt(),gp_Vec(),gp_Vec()]
                b=[gp_Pnt(),gp_Vec(),gp_Vec()]
                curve.D2(t,*a);other.D2(t if forward else 1.-t,*b)
                self.assertLess(a[0].Distance(b[0]),1.e-7)
                for i in (1,2):
                    vector=cad.Vector(b[i].Coord())*(1. if forward or i==2 else -1.)
                    self.assertLess((cad.Vector(a[i].Coord())-vector).length,2.e-6)
        return support

    def test_exact_native_different_knots_unified_and_edited_rail_replays(self):
        graph,boundary,refs,step=authored()
        before=_brep(graph.results[boundary.id].face)
        built=graph.inserting(len(graph.features),[step])
        support=self.assert_exact(built,boundary,refs,step)
        self.assertEqual(_brep(built.results[boundary.id].face),before)
        self.assertEqual((support.UDegree(),support.VDegree()),(3,3))
        knot_sets=[{round(getter(i),8) for i in range(1,count+1)}
                   for getter,count in ((support.UKnot,support.NbUKnots()),(support.VKnot,support.NbVKnots()))]
        self.assertTrue(any({.3,.4,.7}<=knots or {.3,.6,.7}<=knots for knots in knot_sets))
        rail,side=refs[0]
        updated=replace(rail,parameters=rail.parameters|{'heights':[h*.5 for h in rail.parameters['heights']]})
        amended=built.replacing(updated)
        updated_refs=[(updated,side),refs[1]]
        self.assert_exact(amended,boundary,updated_refs,step)
        self.assertIn(step.id,amended.replacing(replace(updated,suppressed=True)).blocked)
        with TemporaryDirectory() as loc:
            path=Path(loc,'native-rail.fcad')
            save_snapshot(path,None,[],[],feature_graph=amended)
            with ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
                manifest=json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'],NATIVE_RAIL_PATCH_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),amended.to_data())
            self.assert_exact(loaded,boundary,updated_refs,step)
            manifest['version']=352
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as archive:
                for name,data in files.items():archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Form.*archive'):
                load_snapshot(path,include_feature_graph=True)

    def test_mixed_Bezier_Form_Plane_and_native_datum_constraint(self):
        graph,boundary,_=model()
        first=native_feature(.25,(.3,.7),(0.,.1,.8,.5,.1,0.))
        second=rail_feature('u',.75)
        point=Feature.create('Native shape point','datum_point',point_args((0.,0.,.45)))
        refs=(first,second)
        graph=graph.inserting(len(graph.features),[first[0],second[0],point])
        step=Feature.create('Mixed native rail',RAIL_PATCH_KIND,{MULTI_RAILS:[[f.id,side] for f,side in refs],
                             NATIVE_RAILS:True,RAIL_POINTS:[point.id]},boundary.id)
        built=graph.inserting(len(graph.features),[step])
        self.assert_exact(built,boundary,refs,step)
        self.assertLess(built.results[step.id].face.distance_to(cad.Vertex(*built.results[point.id])),1.e-7)

    def test_affine_projection_and_endpoint_validation_fail_closed(self):
        graph,boundary,refs,step=authored()
        rail,side=refs[0]
        values=rail.parameters.copy()
        values['heights']=values['heights'].copy()
        values['heights'][0]=.1
        changed=graph.replacing(replace(rail,parameters=values))
        before=changed.to_data()
        with self.assertRaisesRegex(RebuildError,'endpoints on the rim'):
            changed.inserting(len(changed.features),[step])
        self.assertEqual(changed.to_data(),before)

    def test_native_rail_can_be_selected_alone_and_source_Knot_refinement_preserves_output(self):
        graph,boundary,refs,step=authored()
        native,side=refs[0]
        step=replace(step,parameters={MULTI_RAILS:[[native.id,side]],NATIVE_RAILS:True})
        result=graph.inserting(len(graph.features),[step])
        original,_edge,_knots=native_spline_rail(result.results[native.id],side)
        # Exact upstream refinement changes parameter topology but not the
        # referenced complete native boundary or patch's required curve.
        updated_args=insert_global_form_edge(native.parameters,'u',.52)
        # API may return a tuple (args, selected index); retain only params.
        if isinstance(updated_args,tuple):updated_args=updated_args[0]
        updated=result.replacing(replace(native,parameters=updated_args))
        curve,_,knots=native_spline_rail(updated.results[native.id],side)
        self.assertIn(.52,knots)
        for t in (0.,.17,.29,.51,.73,.89,1.):
            self.assertLess(curve.Value(t).Distance(original.Value(t)),1.e-7)
            self.assertLess(updated.results[step.id].face.distance_to(cad.Vertex(*curve.Value(t).Coord())),1.e-7)


class NativeRailDialogTest(unittest.TestCase):
    def test_form_plane_source_ribbon_compatible_selection_commit(self):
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
        graph,boundary,refs,_=authored()
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        def drive(_,dialog):
            a=dialog.selectors[0]
            reference=(refs[0][0].id,refs[0][1])
            a.setCurrentIndex(next(i for i in range(a.count()) if a.itemData(i)==reference))
            button=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(button.isEnabled(),dialog.message.text())
            self.assertIn('bezier-interior-rail-patch-preview',plotter.actors)
            button.click()
            return dialog.result()
        with patch('UI.main.bezier_surface_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_rail_patch(owner,surface_id=boundary.id))
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[NATIVE_RAILS])
        self.assertEqual(step.parameters[MULTI_RAILS],[[refs[0][0].id,refs[0][1]]])
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
