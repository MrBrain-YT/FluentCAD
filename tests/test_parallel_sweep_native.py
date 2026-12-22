"""Exact fixed-orientation Sweep through finite native curved paths."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.parallel_sweep_native import EXACT_PARALLEL_ARCHIVE,EXACT_PARALLEL_SWEEP,exact_parallel_sweep
from UI.model.sketch_sweep import build_sketch_sweep,sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot


def volume(solid):
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped,props,1.e-11)
    return props.Mass()


def annulus(frame=None):
    frame=frame or cad.Plane.XY
    return cad.Face(cad.Wire(cad.Edge.make_ellipse(4.,3.,frame)),
                    [cad.Wire(cad.Edge.make_circle(1.,frame))])


def arc(frame=None):
    frame=frame or cad.Plane.XY
    return cad.Edge.make_three_point_arc(*(frame.from_local_coords(point) for point in
                                          ((0.,0.,0.),(2.,0.,6.),(6.,0.,10.))))


class ExactParallelGeometryTest(unittest.TestCase):
    def assert_section(self,solid,profile,shift):
        for wire in (profile.outer_wire(),*profile.inner_wires()):
            for edge in wire.edges():
                for fraction in (0.,.17,.43,.81):
                    vertex=cad.Vertex(*(edge.position_at(fraction)+shift))
                    self.assertLess(min(skin.distance_to(vertex) for skin in solid.faces()),2.e-6)

    def test_curved_native_arc_ellipse_holed_profile_exact_fixed_frame_and_volume(self):
        frame=cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        profile=annulus(frame)
        path=arc(frame)
        start=path.position_at(0.)
        result=exact_parallel_sweep(profile,[path])
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),1)
        self.assertEqual(sum(bool(face.inner_wires()) for face in result.faces()),2)
        self.assertAlmostEqual(volume(result),math.pi*(12.-1.)*10.,delta=2.e-5)
        for t in (0.,.19,.53,.87,1.):
            shift=path.position_at(t)-start
            self.assert_section(result,profile,shift)
            if 0.<t<1.:
                self.assertFalse(result.is_inside(frame.origin+shift))
                self.assertTrue(result.is_inside(frame.origin+shift+frame.x_dir*2.))
        reversed_input=build_sketch_sweep(profile,[],{},model_edge=path.reversed(),
                                         orientation='parallel',exact_parallel=True)
        self.assertAlmostEqual(volume(reversed_input),volume(result),delta=2.e-5)
        partial=build_sketch_sweep(profile,[],{},model_edge=path,fraction=.5,
                                   orientation='parallel',exact_parallel=True)
        endpoint=path.position_at(path.length*.5,cad.PositionMode.LENGTH)
        height=abs((endpoint-start).dot(frame.z_dir))
        self.assertAlmostEqual(volume(partial),math.pi*11.*height,delta=2.e-5)
        self.assert_section(partial,profile,endpoint-start)

    def test_spatial_bezier_and_line_chain_preserve_native_polygon_sections(self):
        profile=cad.Face(cad.Wire.make_polygon([(-2.,-2.,0.),(2.,-2.,0.),(2.,2.,0.),(-2.,2.,0.)],close=True))
        first=cad.Edge.make_bezier((0.,0.,0.),(2.,0.,4.),(1.,3.,7.),(4.,5.,12.))
        last=cad.Edge.make_line((4.,5.,12.),(-2.,3.,16.))
        result=build_sketch_sweep(profile,[],{},model_path=[first,last],orientation='parallel',exact_parallel=True)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(volume(result),16.*16.,delta=2.e-5)
        for edge in (first,last):
            for t in (0.,.4,1.):
                self.assert_section(result,profile,edge.position_at(t))

    def test_rational_curve_and_positive_derivative_requires_subdivision_not_sampling(self):
        profile=cad.Face(cad.Wire(cad.Edge.make_circle(1.,cad.Plane.XY)))
        # Derivative height controls [4,-1,4] have a positive quadratic
        # minimum 1.5 although one coefficient is negative.
        good=cad.Edge.make_bezier((0.,0.,0.),(1.,0.,4./3.),(2.,1.,1.),(3.,1.,7./3.))
        result=exact_parallel_sweep(profile,[good])
        self.assertAlmostEqual(volume(result),math.pi*7./3.,delta=2.e-5)
        rational=cad.Edge.make_bezier((0.,0.,0.),(3.,1.,4.),(2.,-1.,7.),(4.,1.,12.),
                                      weights=[1.,.7,1.6,1.])
        solid=exact_parallel_sweep(profile,[rational])
        self.assertAlmostEqual(volume(solid),12.*math.pi,delta=2.e-5)
        self.assert_section(solid,profile,rational.position_at(.49))
        bad=cad.Edge.make_bezier((0.,0.,0.),(1.,0.,10.),(2.,1.,-10.),(3.,1.,5.))
        with self.assertRaisesRegex(ValueError,'strictly|monotone'):
            exact_parallel_sweep(profile,[bad])

    def test_rejects_reversing_parallel_disconnected_or_incompatible_paths(self):
        profile=annulus()
        a=cad.Edge.make_line((0.,0.,0.),(2.,0.,5.))
        b=cad.Edge.make_line((2.,0.,5.),(4.,0.,4.))
        with self.assertRaisesRegex(ValueError,'strictly|monotone'):
            exact_parallel_sweep(profile,[a,b])
        with self.assertRaisesRegex(ValueError,'connected'):
            exact_parallel_sweep(profile,[a,cad.Edge.make_line((10.,0.,5.),(12.,0.,10.))])
        with self.assertRaisesRegex(ValueError,'advance away'):
            exact_parallel_sweep(profile,[cad.Edge.make_line((0.,0.,0.),(6.,0.,0.))])
        with self.assertRaisesRegex(ValueError,'requires Parallel'):
            build_sketch_sweep(profile,[],{},model_edge=a,orientation='follow',exact_parallel=True)
        with self.assertRaisesRegex(ValueError,'without twist'):
            build_sketch_sweep(profile,[],{},model_edge=a,orientation='parallel',exact_parallel=True,twist=5.)


def graph_with_path():
    plane=Feature.create('Profile plane','datum_plane',{})
    profile=Feature.create('Profile','planar_sketch',{'points':{'o':[0.,0.]},'entities':[
            {'type':'ellipse','center':'o','radius_x':'width','radius_y':3.},
            {'type':'circle','center':'o','radius':1.}]},plane.id)
    vertical=Feature.create('Path plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path=Feature.create('Curved path','planar_sketch',{'points':{'a':[0.,0.],'b':[6.,'height'],'m':[2.,6.]},
                                              'entities':[{'type':'arc','points':['a','b','m']}]},vertical.id)
    graph=FeatureGraph([plane,profile,vertical,path],{'width':4.,'height':10.,'fraction':1.})
    index=next(i for i,face in enumerate(graph.results[profile.id].profiles) if face.inner_wires())
    path_ref=next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    sweep=Feature.create('Exact parallel sweep','sweep',
                         {'profile_index':index,'path':[list(path_ref)],'orientation':'parallel',
                          EXACT_PARALLEL_SWEEP:True,'fraction':'fraction','twist':0.},profile.id)
    return graph,sweep,path


class ExactParallelGraphTest(unittest.TestCase):
    def test_graph_parameter_replay_and_archive_compatibility(self):
        graph,sweep,path=graph_with_path()
        result=graph.inserting(len(graph.features),[sweep])
        self.assertAlmostEqual(volume(result.latest_solid),110.*math.pi,delta=2.e-5)
        self.assertIn(path.id,feature_dependencies(sweep))
        self.assertIn(sweep.id,result.with_suppression([path.id],True).blocked)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'parallel.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],EXACT_PARALLEL_ARCHIVE)
                manifest['version']=45
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'Exact Parallel Sweep archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'width':5.,'height':11.,'fraction':.5})
        self.assertEqual(result.features[-1],sweep)
        self.assertTrue(result.latest_solid.is_valid)
        self.assertLess(volume(result.latest_solid),math.pi*14.*11.)

    def test_cut_mode_updates_only_selected_stock_with_exact_native_path(self):
        profile=cad.Face(cad.Wire(cad.Edge.make_circle(1.,cad.Plane.XY)))
        base=cad.Compound([cad.Solid.make_box(20.,20.,12.,cad.Plane((-10.,-10.,0.))),
                           cad.Solid.make_box(2.,2.,2.,cad.Plane((60.,0.,0.)))])
        path=cad.Edge.make_bezier((0.,0.,0.),(1.,1.,4.),(2.,1.,8.),(3.,0.,12.))
        result=build_sketch_sweep(profile,[],{},base=base,model_edge=path,orientation='parallel',
                                   exact_parallel=True,operation='cut',scope_indices=[0])
        self.assertAlmostEqual(volume(base)-volume(result.shape),12.*math.pi,delta=2.e-5)
        self.assertTrue(base.solids()[1].is_same(result.shape.solids()[1]))


class ExactParallelDialogTest(unittest.TestCase):
    def test_actual_sweep_orientation_checkbox_and_preview_timeline_edit(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sweep_dialog import SweepDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sweep,path=graph_with_path()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selection=([(sweep.input_id,sweep.parameters['profile_index'])],list(map(tuple,sweep.parameters['path'])))
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=selection):
            dialog=SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.form.isRowVisible(dialog.exact_parallel))
        dialog.orientation.setCurrentIndex(dialog.orientation.findData('parallel'))
        self.assertTrue(dialog.form.isRowVisible(dialog.exact_parallel))
        dialog.exact_parallel.setChecked(True)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        before=volume(dialog.result_shape)
        dialog.fraction.setValue(.5)
        self.assertLess(volume(dialog.result_shape),before)
        revised=dialog.candidate
        self.assertTrue(revised.features[-1].parameters[EXACT_PARALLEL_SWEEP])
        self.assertIs(manager.parametric_graph,graph)
        self.assertFalse(dialog.preview.GetPickable())
        dialog.twist.setValue(5.)
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(dialog.preview)
        dialog.twist.setValue(0.)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        dialog.reject()
        manager.install_parametric_graph(revised,record=False)
        feature=revised.features[-1]
        edit=SweepDialog(manager,feature=feature)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.exact_parallel.isChecked())
        self.assertEqual(edit.orientation.currentData(),'parallel')
        self.assertIsNotNone(edit.candidate,edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,feature.id)
        edit.reject()
        app.sendPostedEvents()
