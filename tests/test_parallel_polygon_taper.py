"""Fixed-frame polygon offset taper with exact convex wall certificates."""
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
from UI.model.parallel_polygon_taper import POLYGON_PARALLEL_TAPER,POLYGON_PARALLEL_TAPER_ARCHIVE
from UI.model.parallel_sweep_native import EXACT_PARALLEL_SWEEP
from UI.model.sketch_sweep import build_sketch_sweep,sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from test_parallel_sweep_native import arc,volume


def polygon(frame=None, outer=((-5.,-4.),(5.,-4.),(5.,4.),(-5.,4.)),
            holes=(((-2.,-1.),(2.,-1.),(2.,1.),(-2.,1.)),)):
    frame=frame or cad.Plane.XY
    def wire(points):
        return cad.Wire.make_polygon([frame.from_local_coords((*p,0.)) for p in points],close=True)
    return cad.Face(wire(outer),[wire(row) for row in holes])


def rectangle(x,y,cx=0.,cy=0.):
    return ((cx-x,cy-y),(cx+x,cy-y),(cx+x,cy+y),(cx-x,cy+y))


def build(profile,path,angle,fraction=1.):
    return build_sketch_sweep(profile,[],{},model_edge=path,orientation='parallel',
                              exact_parallel=True,polygon_parallel_taper=True,taper=angle,fraction=fraction)


class PolygonTaperGeometryTest(unittest.TestCase):
    def assert_section(self,solid,profile,shift):
        for wire in (profile.outer_wire(),*profile.inner_wires()):
            for edge in wire.edges():
                for fraction in (0.,.17,.48,.86):
                    p=cad.Vertex(*(edge.position_at(fraction)+shift))
                    self.assertLess(min(skin.distance_to(p) for skin in solid.faces()),2.e-6)

    def test_exact_rectangular_outer_and_eccentric_hole_profile_along_tilted_arc(self):
        frame=cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        profile=polygon(frame,rectangle(5.,4.),(rectangle(2.,1.,.5,-.4),))
        path=arc(frame)
        result=build(profile,path,3.)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()),10)
        self.assertEqual(sum(bool(f.inner_wires()) for f in result.faces()),2)
        def area(height):
            d=height*math.tan(math.radians(3.))
            return 4.*((5.-d)*(4.-d)-(2.+d)*(1.+d))
        self.assertAlmostEqual(volume(result),10.*(area(0.)+4*area(5.)+area(10.))/6.,delta=2.e-5)
        for t in (0.,.12,.41,.8,1.):
            shift=path.position_at(t)-path.position_at(0.)
            h=shift.dot(frame.z_dir)
            d=h*math.tan(math.radians(3.))
            section=polygon(frame,rectangle(5.-d,4.-d),(rectangle(2.+d,1.+d,.5,-.4),))
            self.assert_section(result,section,shift)
            if 0.<t<1.:
                self.assertFalse(result.is_inside(frame.from_local_coords((.5,-.4,0.))+shift))
        partial=build(profile,path.reversed(),3.,.5)
        endpoint=path.position_at(path.length*.5,cad.PositionMode.LENGTH)
        h=(endpoint-path.position_at(0.)).dot(frame.z_dir)
        self.assertAlmostEqual(volume(partial),h*(area(0.)+4*area(h/2)+area(h))/6.,delta=2.e-5)

    def test_nonrectangular_triangle_and_negative_offsets_stay_exact(self):
        points=((0.,0.),(6.,0.),(0.,8.))
        profile=polygon(outer=points,holes=())
        path=arc()
        result=build(profile,path,-3.)
        def section(h):
            # Inward normals of x=0,y=0 and 4x+3y=24. Negative taper
            # moves outward d; intersection of shifted lines is analytic.
            d=h*math.tan(math.radians(-3.))
            return polygon(outer=((d,d),((24.-5.*d-3.*d)/4.,d),
                                  (d,(24.-5.*d-4.*d)/3.)),holes=())
        for t in (0.,.25,.74,1.):
            shift=path.position_at(t)-path.position_at(0.)
            self.assert_section(result,section(shift.Z),shift)
        area=lambda h: section(h).area
        expected=10.*(area(0.)+4*area(5.)+area(10.))/6.
        self.assertAlmostEqual(volume(result),expected,delta=2.e-5)

    def test_convexity_wall_contact_and_separation_proof(self):
        path=arc()
        with self.assertRaisesRegex(ValueError,'collapse or cross'):
            build(polygon(outer=((-3.,-3.),(3.,-3.),(-1.,0.),(-3.,3.)),holes=()),path,1.)
        with self.assertRaisesRegex(ValueError,'collapse or cross'):
            build(polygon(outer=rectangle(2.,1.),holes=()),path,12.)
        with self.assertRaisesRegex(ValueError,'outer wall'):
            build(polygon(outer=rectangle(5.,4.),holes=(rectangle(1.,1.,3.,0.),)),path,5.)
        with self.assertRaisesRegex(ValueError,'separation'):
            build(polygon(outer=rectangle(8.,6.),holes=(rectangle(.4,.6,-1.,0.),rectangle(.4,.6,1.,0.))),path,5.)
        safe=build(polygon(outer=rectangle(8.,6.),holes=(rectangle(.4,.6,-2.,0.),rectangle(.4,.6,2.,0.))),path,3.)
        self.assertTrue(safe.is_valid)
        self.assertEqual(sum(len(f.inner_wires()) for f in safe.faces()),4)
        with self.assertRaisesRegex(ValueError,'straight sides'):
            build(cad.Face(cad.Wire(cad.Edge.make_circle(3.,cad.Plane.XY))),path,3.)


def graph_with_polygon():
    plane=Feature.create('Profile plane','datum_plane',{})
    profile=Feature.create('Polygon','planar_sketch',{'points':{'a':[-5.,-4.],'b':['width',-4.],
        'c':['width',4.],'d':[-5.,4.]},'entities':[{'type':'line','points':['a','b','c','d','a']}]},plane.id)
    vertical=Feature.create('Path plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    path=Feature.create('Curved path','planar_sketch',{'points':{'a':[0.,0.],'b':[6.,10.],'m':[2.,6.]},
        'entities':[{'type':'arc','points':['a','b','m']}]},vertical.id)
    graph=FeatureGraph([plane,profile,vertical,path],{'width':5.,'taper':3.})
    ref=next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    feature=Feature.create('Polygon taper','sweep',{'profile_index':0,'path':[list(ref)],'orientation':'parallel',
        EXACT_PARALLEL_SWEEP:True,POLYGON_PARALLEL_TAPER:True,'sweep_taper':'taper','twist':0.},profile.id)
    return graph,feature


class PolygonTaperGraphTest(unittest.TestCase):
    def test_rebuild_and_exact_archive_live_or_redo(self):
        graph,feature=graph_with_polygon()
        result=graph.inserting(len(graph.features),[feature])
        before=volume(result.latest_solid)
        with tempfile.TemporaryDirectory() as directory:
            file=Path(directory)/'polygon-taper.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],POLYGON_PARALLEL_TAPER_ARCHIVE)
                # Independent exact mode gate; 341 is the old parallel-only version.
                manifest['version']=341
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'Exact Polygon Taper archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'width':6.,'taper':-2.})
        self.assertGreater(volume(result.latest_solid),before)
        self.assertEqual(result.features[-1],feature)
        with self.assertRaisesRegex(ValueError,'without twist, taper'):
            result.replacing(replace(feature,parameters={**feature.parameters,POLYGON_PARALLEL_TAPER:False}))


class PolygonTaperDialogTest(unittest.TestCase):
    def test_mutually_exclusive_taper_options_and_actual_saved_preview(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.sweep_dialog import SweepDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,feature=graph_with_polygon()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selection=([(feature.input_id,0)],list(map(tuple,feature.parameters['path'])))
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=selection):
            dialog=SweepDialog(manager)
        self.addCleanup(dialog.deleteLater)
        dialog.orientation.setCurrentIndex(dialog.orientation.findData('parallel'))
        dialog.exact_parallel.setChecked(True)
        self.assertTrue(dialog.form.isRowVisible(dialog.polygon_parallel_taper))
        dialog.taper.setValue(3.)
        dialog.exact_parallel_taper.setChecked(True)
        self.assertIsNone(dialog.candidate)
        dialog.polygon_parallel_taper.setChecked(True)
        self.assertFalse(dialog.exact_parallel_taper.isChecked())
        self.assertIsNotNone(dialog.candidate,dialog.message.text())
        saved=dialog.candidate
        self.assertTrue(saved.features[-1].parameters[POLYGON_PARALLEL_TAPER])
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
        self.assertTrue(edit.polygon_parallel_taper.isChecked())
        self.assertFalse(edit.exact_parallel_taper.isChecked())
        self.assertIsNotNone(edit.candidate,edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,saved.features[-1].id)
        edit.reject()
        app.sendPostedEvents()
