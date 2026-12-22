"""Warped Form Bridge exact 3D seam and C2 jet matching and safe projection."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Pnt,gp_Vec

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.form_bridge import FORM_BRIDGE_KIND,form_bridge_arguments
from UI.model.form_plane import FORM_PLANE_KIND,build_form_plane,form_chart,insert_local_knot
from UI.model.form_warped_bridge import WARPED_BRIDGE,WARPED_BRIDGE_ARCHIVE,CURVATURE_BRIDGE,CURVATURE_BRIDGE_ARCHIVE
from UI.model.snapshot import load_snapshot,save_snapshot
from test_form_bridge import fixture


def warped_fixture(axis='u',curvature=False):
    _,a,b,c=fixture()
    first=deepcopy(a.parameters)
    last=deepcopy(b.parameters)
    if axis=='v':
        first['origin']=[0.,0.,1.]
        first['span']=[10.,14.]
        first['spans']=[3,2]
        last['origin']=[0.,24.,3.]
        last['span']=[10.,11.]
        last['spans']=[3,3]
    for args,sense in ((first,1.),(last,-1.)):
        nu,nv=(n+3 for n in args['spans'])
        # Use a nonuniform three-dimensional authored cage, including the
        # actual edge control points and not just their heights.
        args['offsets_uv']=[[sense*.026*(i/nu),sense*.022*((j+i)%3)]
                            for j in range(nv) for i in range(nu)]
    first=insert_local_knot(first,0,.24)
    a=replace(a,parameters=first)
    b=replace(b,parameters=last)
    params={'end':b.id,WARPED_BRIDGE:True}
    if axis=='v':
        params['axis']='v'
    if curvature:
        params[CURVATURE_BRIDGE]=True
    c=replace(c,parameters=params)
    return FeatureGraph([a,b]),a,b,c


def native_from_args(args):
    return BRep_Tool.Surface_s(build_form_plane(args).face.wrapped)


def derivative_vectors(surface,u,v,span):
    point,du,dv,duu,dvv,duv=gp_Pnt(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec(),gp_Vec()
    surface.D2(u,v,point,du,dv,duu,dvv,duv)
    x,y=span
    return (cad.Vector(point.Coord()),cad.Vector(du.Coord())/x,cad.Vector(dv.Coord())/y,
            cad.Vector(duu.Coord())/(x*x),cad.Vector(dvv.Coord())/(y*y),cad.Vector(duv.Coord())/(x*y))


class WarpedBridgeGeometryTest(unittest.TestCase):
    def assert_seams(self,first,last,result,axis,curvature):
        a,b,c=map(native_from_args,(first,last,result))
        for t in (0.,.11,.24,.333333,.47,.666667,.87,1.):
            for source,src_args,s0,s1 in ((a,first,1.,0.),(b,last,0.,1.)):
                uv=(s0,t) if axis=='u' else (t,s0)
                pq=(s1,t) if axis=='u' else (t,s1)
                one=derivative_vectors(source,*uv,src_args['span'])
                two=derivative_vectors(c,*pq,result['span'])
                for p,q in zip(one[:6 if curvature else 3],two[:6 if curvature else 3],strict=True):
                    self.assertLess((p-q).length,2.e-8)

    def test_exact_warped_v_and_u_bridge_with_local_native_knots_and_second_jets(self):
        for axis in ('u','v'):
            for curvature in (False,True):
                with self.subTest(axis=axis,curvature=curvature):
                    graph,a,b,bridge=warped_fixture(axis,curvature)
                    before=graph.to_data()
                    output=form_bridge_arguments(a.parameters,b.parameters,axis=axis,warped=True,curvature=curvature)
                    self.assertIn('offsets_uv',output)
                    self.assertIn('global_knots',output)
                    self.assertEqual(output['spans'][0 if axis=='u' else 1],3 if curvature else 1)
                    self.assert_seams(a.parameters,b.parameters,output,axis,curvature)
                    installed=graph.inserting(len(graph.features),[bridge])
                    self.assertIs(installed.results[a.id],graph.results[a.id])
                    self.assertIs(installed.results[b.id],graph.results[b.id])
                    self.assertTrue(installed.results[bridge.id].face.is_valid)
                    self.assertEqual(graph.to_data(),before)

    def test_reviewed_nonuniform_transverse_union_and_combined_projection_limit(self):
        graph,a,b,_=warped_fixture('u')
        last=deepcopy(b.parameters)
        last['spans']=[3,4]
        last['heights']=[.2*((i*3)%11) for i in range(42)]
        last['offsets_uv']=[[.03,.02] for _ in last['heights']]
        last['global_knots']={'u':[.23,.67],'v':[.13,.42,.81]}
        result=form_bridge_arguments(a.parameters,last,warped=True,curvature=True)
        self.assertEqual(result['global_knots']['v'],[.13,1/3,.42,2/3,.81])
        self.assert_seams(a.parameters,last,result,'u',True)
        source=deepcopy(a.parameters)
        source.pop('local_row')
        nu,nv=(n+3 for n in source['spans'])
        # Individually regular but too much transverse shift for the global
        # normalized 3-chart support map: reject combined ambiguity.
        from UI.model.form_plane import _greville,_knots
        u=_greville(_knots(source['spans'][0]))
        source['offsets_uv']=[[0.,4.*u[i]] for j in range(nv) for i in range(nu)]
        form_chart(source)
        with self.assertRaisesRegex(ValueError,'overlap|folding'):
            form_bridge_arguments(source,b.parameters,warped=True)
        with self.assertRaisesRegex(ValueError,'one Form Bridge'):
            form_bridge_arguments(a.parameters,b.parameters,warped=True,union=True)
        with self.assertRaisesRegex(ValueError,'one Form Bridge'):
            form_bridge_arguments(a.parameters,b.parameters,curvature=True)
        with self.assertRaisesRegex(ValueError,'positive bridge gap'):
            form_bridge_arguments(a.parameters,{**b.parameters,'origin':[10.,0.,3.]},warped=True)


class WarpedBridgeGraphTest(unittest.TestCase):
    def test_both_version_gates_replay_dependency_and_exact_edit(self):
        for curvature,required in ((False,WARPED_BRIDGE_ARCHIVE),(True,CURVATURE_BRIDGE_ARCHIVE)):
            graph,a,b,c=warped_fixture(curvature=curvature)
            result=graph.inserting(len(graph.features),[c])
            self.assertEqual(feature_dependencies(c),{a.id,b.id})
            self.assertIn(c.id,result.with_suppression([a.id],True).blocked)
            before=BRep_Tool.Surface_s(result.results[c.id].face.wrapped)
            heights=list(b.parameters['heights']);heights[0]+=.5
            changed=result.replacing(replace(b,parameters={**b.parameters,'heights':heights}))
            self.assertIs(changed.results[a.id],result.results[a.id])
            after=BRep_Tool.Surface_s(changed.results[c.id].face.wrapped)
            self.assertAlmostEqual(after.Value(1.,0.).Z()-before.Value(1.,0.).Z(),.5,places=8)
            with tempfile.TemporaryDirectory() as root:
                file=Path(root)/'warped-bridge.fcad'
                for live,history in ((changed,None),(graph,{'undo':[],'redo':[changed.to_data()]})):
                    kwargs={} if history is None else {'graph_history':history}
                    save_snapshot(file,None,[],[],feature_graph=live,**kwargs)
                    restored=load_snapshot(file,include_feature_graph=True)[-1]
                    self.assertEqual(restored.to_data(),live.to_data())
                    with ZipFile(file) as archive:
                        contents={key:archive.read(key) for key in archive.namelist()}
                        manifest=json.loads(contents['manifest.json'])
                        self.assertEqual(manifest['version'],required)
                    manifest['version']=194
                    contents['manifest.json']=json.dumps(manifest)
                    with ZipFile(file,'w') as archive:
                        for key,data in contents.items():
                            archive.writestr(key,data)
                    with self.assertRaisesRegex(ValueError,'Form.*archive'):
                        load_snapshot(file,include_feature_graph=True)


class WarpedBridgeDialogTest(unittest.TestCase):
    def test_real_bridge_panel_explicit_modes_cancel_accept_and_timeline_edit(self):
        import pyvista as pv
        from PySide6 import QtCore,QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.form_bridge_dialog import open_form_bridge
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        owner.action_manager=manager=ActionManager(plotter)
        graph,_,_,_=warped_fixture()
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        def drive(dialog,accept,editing=False):
            warped=dialog.findChild(QtWidgets.QCheckBox,'formBridgeWarped')
            curvature=dialog.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
            union=dialog.findChild(QtWidgets.QCheckBox,'formBridgeUnionStations')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            if editing:
                self.assertTrue(warped.isChecked())
                self.assertTrue(curvature.isChecked())
            else:
                self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                warped.setChecked(True)
                self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                curvature.setChecked(True)
                self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                union.setChecked(True)
                self.assertFalse(warped.isChecked())
                self.assertFalse(curvature.isEnabled())
                self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                warped.setChecked(True)
            self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertIn('form-bridge-preview',plotter.actors)
            self.assertFalse(plotter.actors['form-bridge-preview'].GetPickable())
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.form_bridge_dialog.run_viewport_tool',side_effect=lambda o,d:drive(d,accept)):
                self.assertEqual(open_form_bridge(owner),accept)
            self.assertNotIn('form-bridge-preview',plotter.actors)
            app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
            if not accept:
                self.assertIs(manager.parametric_graph,graph)
                self.assertFalse(manager.graph_undo)
        saved=manager.parametric_graph.features[-1]
        self.assertTrue(saved.parameters[WARPED_BRIDGE])
        self.assertTrue(saved.parameters[CURVATURE_BRIDGE])
        self.assertEqual(len(manager.graph_undo),1)
        with patch('UI.main.form_bridge_dialog.run_viewport_tool',side_effect=lambda o,d:drive(d,False,True)):
            self.assertFalse(open_form_bridge(owner,edit_id=saved.id))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],saved)
