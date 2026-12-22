"""Circular plane-height taper for exact fixed-orientation curved Sweep."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.parallel_sweep_native import (
    EXACT_PARALLEL_SWEEP,EXACT_PARALLEL_TAPER,EXACT_PARALLEL_TAPER_ARCHIVE,
)
from UI.model.sketch_sweep import build_sketch_sweep,sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from test_parallel_sweep_native import arc,volume


def circles(frame=None, outer=5., holes=((-1.5,0.,1.),(2.,0.,.5))):
    frame=frame or cad.Plane.XY
    return cad.Face(cad.Wire(cad.Edge.make_circle(outer,frame)),[
        cad.Wire(cad.Edge.make_circle(r,cad.Plane(frame.from_local_coords((x,y,0.)),
                                                  x_dir=frame.x_dir,z_dir=frame.z_dir))) for x,y,r in holes])


def sweep(profile,path,angle,fraction=1.):
    return build_sketch_sweep(profile,[],{},model_edge=path,orientation='parallel',exact_parallel=True,
                              exact_parallel_taper=True,taper=angle,fraction=fraction)


def expected_volume(height,angle,outer,holes):
    delta=height*math.tan(math.radians(angle))
    def mean_square(start,end):
        return (start*start+start*end+end*end)/3.
    return math.pi*height*(mean_square(outer,outer-delta)-
                           sum(mean_square(radius,radius+delta) for radius in holes))


class ParallelTaperGeometryTest(unittest.TestCase):
    def assert_section(self,solid,profile,shift):
        for wire in (profile.outer_wire(),*profile.inner_wires()):
            edge,=wire.edges()
            for fraction in (0.,.16,.41,.76):
                p=cad.Vertex(*(edge.position_at(fraction)+shift))
                self.assertLess(min(face.distance_to(p) for face in solid.faces()),2.e-6)

    def test_tilted_curved_path_native_circular_taper_and_multiple_eccentric_holes(self):
        frame=cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        profile=circles(frame)
        path=arc(frame)
        result=sweep(profile,path,3.)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(volume(result),expected_volume(10.,3.,5.,(1.,.5)),delta=2.e-5)
        self.assertEqual(sum(bool(f.inner_wires()) for f in result.faces()),2)
        for t in (0.,.19,.51,.9,1.):
            shift=path.position_at(t)-path.position_at(0.)
            h=shift.dot(frame.z_dir)
            delta=h*math.tan(math.radians(3.))
            section=circles(frame,outer=5.-delta,holes=((-1.5,0.,1.+delta),(2.,0.,.5+delta)))
            self.assert_section(result,section,shift)
            if 0.<t<1.:
                self.assertFalse(result.is_inside(frame.from_local_coords((-1.5,0.,0.))+shift))
                self.assertFalse(result.is_inside(frame.from_local_coords((2.,0.,0.))+shift))
        partial=sweep(profile,path.reversed(),3.,.5)
        endpoint=path.position_at(path.length*.5,cad.PositionMode.LENGTH)
        height=(endpoint-path.position_at(0.)).dot(frame.z_dir)
        self.assertAlmostEqual(volume(partial),expected_volume(height,3.,5.,(1.,.5)),delta=2.e-5)
        self.assertLess(volume(partial),volume(result))

    def test_negative_taper_preserves_original_plane_orientation_and_shrinks_bore(self):
        holes=((0.,0.,1.5),)
        profile=circles(outer=4.,holes=holes)
        path=arc()
        result=sweep(profile,path,-4.)
        self.assertAlmostEqual(volume(result),expected_volume(10.,-4.,4.,(1.5,)),delta=2.e-5)
        delta=10.*math.tan(math.radians(-4.))
        self.assert_section(result,circles(outer=4.-delta,holes=((0.,0.,1.5+delta),)),path.position_at(1.))
        self.assertFalse(result.is_inside(path.position_at(.5)))
        reverse=cad.Edge.make_bezier((0.,0.,0.),(1.,1.,-3.),(2.,0.,-7.),(3.,1.,-10.))
        reverse_result=sweep(profile,reverse,-4.)
        self.assertAlmostEqual(volume(reverse_result),volume(result),delta=2.e-5)
        self.assert_section(reverse_result,circles(outer=4.-delta,holes=((0.,0.,1.5+delta),)),
                            reverse.position_at(1.))

    def test_collapse_or_contact_rejected_even_if_holes_are_initially_disjoint(self):
        path=arc()
        with self.assertRaisesRegex(ValueError,'outer wall'):
            sweep(circles(outer=5.,holes=((3.,0.,1.),)),path,4.)
        with self.assertRaisesRegex(ValueError,'holes touch or overlap'):
            sweep(circles(outer=6.,holes=((-1.,0.,.5),(1.,0.,.5))),path,4.)
        with self.assertRaisesRegex(ValueError,'collapses'):
            sweep(circles(outer=5.,holes=((0.,0.,.5),)),path,-4.)
        with self.assertRaisesRegex(ValueError,'circular profile'):
            sweep(cad.Face(cad.Wire(cad.Edge.make_ellipse(4.,2.,cad.Plane.XY))),path,3.)
        with self.assertRaisesRegex(ValueError,'without twist, taper'):
            build_sketch_sweep(circles(),[],{},model_edge=path,orientation='parallel',exact_parallel=True,taper=3.)
        with self.assertRaisesRegex(ValueError,'requires Exact Parallel'):
            build_sketch_sweep(circles(),[],{},model_edge=path,orientation='parallel',exact_parallel_taper=True,taper=3.)


def graph_with_taper():
    plane=Feature.create('Profile plane','datum_plane',{})
    profile=Feature.create('Circular ring','planar_sketch',{'points':{'o':[0.,0.],'i':[0.,0.]},'entities':[
            {'type':'circle','center':'o','radius':'radius'},{'type':'circle','center':'i','radius':1.5}]},plane.id)
    vertical=Feature.create('Path plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path=Feature.create('Circular path','planar_sketch',{'points':{'a':[0.,0.],'b':[6.,10.],'m':[2.,6.]},
                                              'entities':[{'type':'arc','points':['a','b','m']}]},vertical.id)
    graph=FeatureGraph([plane,profile,vertical,path],{'radius':5.,'taper':3.})
    index=next(i for i,face in enumerate(graph.results[profile.id].profiles) if face.inner_wires())
    ref=next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    feature=Feature.create('Exact parallel taper','sweep',{'profile_index':index,'path':[list(ref)],
        'orientation':'parallel',EXACT_PARALLEL_SWEEP:True,EXACT_PARALLEL_TAPER:True,'sweep_taper':'taper',
        'twist':0.},profile.id)
    return graph,feature


class ParallelTaperGraphTest(unittest.TestCase):
    def test_expression_rebuild_and_exact_archive_gate(self):
        graph,feature=graph_with_taper()
        result=graph.inserting(len(graph.features),[feature])
        self.assertAlmostEqual(volume(result.latest_solid),expected_volume(10.,3.,5.,(1.5,)),delta=2.e-5)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'taper.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],EXACT_PARALLEL_TAPER_ARCHIVE)
                manifest['version']=341
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'Exact Parallel Taper archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'radius':5.,'taper':-2.})
        self.assertAlmostEqual(volume(result.latest_solid),expected_volume(10.,-2.,5.,(1.5,)),delta=2.e-5)
        self.assertEqual(result.features[-1],feature)
        with self.assertRaisesRegex(ValueError,'without twist, taper'):
            result.replacing(replace(feature,parameters={**feature.parameters,EXACT_PARALLEL_TAPER:False}))


class ParallelTaperDialogTest(unittest.TestCase):
    def test_explicit_circular_taper_review_and_edit_restore(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sweep_dialog import SweepDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,feature=graph_with_taper()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selection=([(feature.input_id,feature.parameters['profile_index'])],list(map(tuple,feature.parameters['path'])))
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=selection):
            dialog=SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.form.isRowVisible(dialog.exact_parallel_taper))
        dialog.orientation.setCurrentIndex(dialog.orientation.findData('parallel'))
        dialog.exact_parallel.setChecked(True)
        self.assertTrue(dialog.form.isRowVisible(dialog.exact_parallel_taper))
        dialog.taper.setValue(3.)
        self.assertIsNone(dialog.candidate)
        dialog.exact_parallel_taper.setChecked(True)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        self.assertAlmostEqual(volume(dialog.result_shape),expected_volume(10.,3.,5.,(1.5,)),delta=2.e-5)
        saved=dialog.candidate
        self.assertTrue(saved.features[-1].parameters[EXACT_PARALLEL_TAPER])
        dialog.taper.setValue(30.)
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(dialog.preview)
        dialog.taper.setValue(3.)
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(saved,record=False)
        edit=SweepDialog(manager,feature=saved.features[-1])
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.exact_parallel.isChecked())
        self.assertTrue(edit.exact_parallel_taper.isChecked())
        self.assertEqual(edit.taper.value(),3.)
        self.assertIsNotNone(edit.candidate,edit.message.text())
        edit.reject()
        app.sendPostedEvents()
